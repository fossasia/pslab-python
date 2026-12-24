"""MPU925x register transactions using the PSLab bus without hardware."""

from concurrent.futures import ThreadPoolExecutor
from struct import pack
from unittest.mock import Mock, call

import pytest

import pslab.protocol as CP
from pslab.bus import busio
from pslab.bus.i2c import I2CMaster, I2CSlave
from pslab.connection import ConnectionHandler
from pslab.external.MPU925x import connect


@pytest.fixture
def bus():
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    return Mock(spec=busio.I2C, wraps=busio.I2C(device)), device


@pytest.mark.parametrize("address", [0x68, 0x69])
def test_motion_channels(bus, address):
    i2c, device = bus
    sensor = connect(i2c, address=address)
    sensor.setAccelRange(4)
    sensor.setGyroRange(250)
    assert i2c.writeto.call_args_list == [
        call(address, b"\x1b\x18"),
        call(address, b"\x1c\x18"),
        call(address, b"\x6b\x00"),
        call(address, b"\x1c\x08"),
        call(address, b"\x1b\x00"),
    ]

    data = pack(">7h", -8192, 0, 4096, -340, 131, -262, 0)
    device.get_byte.side_effect = data
    assert sensor.getRaw() == pytest.approx([-1, 0, 0.5, 35.53, 1, -2, 0])
    i2c.writeto_then_readfrom.assert_called_once_with(address, b"\x3b", data)


def test_individual_readings(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.get_byte.side_effect = pack(">7h", -1, 0, 256, -2, 1, -256, 0)
    assert sensor.getAccel() == [-1 / 65535, 0, 256 / 65535]
    assert sensor.getTemp() == -2 / 65535
    assert sensor.getGyro() == [1 / 65535, -256 / 65535, 0]
    assert [c.args[1] for c in i2c.writeto_then_readfrom.call_args_list] == [
        b"\x3b",
        b"\x41",
        b"\x43",
    ]


@pytest.mark.parametrize(
    "code, expected", [(0x71, "MPU9250 0x71"), (0x73, "MPU9255 0x73"), (0, "Error 0x0")]
)
def test_identity(bus, code, expected):
    i2c, device = bus
    device.get_byte.return_value = code
    assert connect(i2c).WhoAmI() == expected
    i2c.writeto_then_readfrom.assert_called_once_with(0x68, b"\x75", bytes([code]))


def test_magnetometer(bus):
    i2c, device = bus
    sensor = connect(i2c, address=0x69)
    device.get_byte.side_effect = (
        b"\x48" + pack("<3hB", 1, -256, 0, 0x10) + bytes(6) + b"\x18"
    )
    assert sensor.WhoAmI_AK8963() == "AK8963 at 0x48"
    assert i2c.writeto.call_args_list[-3:] == [
        call(0x69, b"\x37\x22"),
        call(0x0C, b"\x0a\x00"),
        call(0x0C, b"\x0a\x16"),
    ]
    assert sensor.getMag() == [1 / 65535, -256 / 65535, 0]
    assert sensor.getMag() is None
    assert [c.args[:2] for c in i2c.writeto_then_readfrom.call_args_list] == [
        (0x0C, b"\x00"),
        (0x0C, b"\x03"),
        (0x0C, b"\x03"),
    ]


def test_filter_calibrates_each_channel_separately(bus):
    i2c, _ = bus
    sensor = connect(i2c)
    low = pack(">7h", -2048, -4096, 0, 0, 0, 0, 0)
    high = pack(">7h", 2048, 4096, 0, 0, 0, 0, 0)
    sample = pack(">7h", 2048, 2048, 0, 0, 0, 0, 0)
    sensor.getVals = Mock(side_effect=([low, high] * 250 + [sample]) * 2)

    # Variances of 1 and 4 give different gains for the same input.
    for _ in range(2):
        sensor.KalmanFilter(1)
        assert sensor.getRaw()[:2] == pytest.approx([2 / 3, 1 / 3])

    sensor.KalmanFilter("OFF")
    assert sensor.K is None


def test_short_motion_sample(bus):
    i2c, _ = bus
    sensor = connect(i2c)
    sensor.getVals = Mock(return_value=bytes(13))
    assert sensor.getRaw() is False


@pytest.mark.parametrize("phase", [0, 3, 4], ids=["start", "read_ack", "stop"])
def test_timeout_invalidates_connection(bus, phase):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    device.get_byte.return_value = 0x71
    device.get_ack.side_effect = [1] * phase + [TimeoutError("timeout"), 1]

    with pytest.raises(TimeoutError, match="timeout"):
        sensor.WhoAmI()

    # A late ACK must not be consumed by a cleanup command.
    assert device.get_ack.call_count == phase + 1
    device.disconnect.assert_called_once_with()
    device.get_ack.side_effect = None
    device.connect()
    assert sensor.WhoAmI() == "MPU9250 0x71"


def test_no_stop_write_reserves_connection(bus):
    i2c, device = bus
    other = busio.I2C(device)
    device.get_byte.return_value = 0x71
    i2c.writeto(0x68, b"\x75", stop=False)
    device.reset_mock()
    data = bytearray(1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError):
            pool.submit(i2c.readfrom_into, 0x68, data).result(timeout=2)
    with pytest.raises(RuntimeError):
        other.writeto(0x68, b"\x75")
    assert not device.mock_calls

    i2c.readfrom_into(0x68, data)
    assert data == b"\x71"
    assert device.send_byte.call_args_list[1] == call(CP.I2C_RESTART)
    other.writeto(0x68, b"\x75")


@pytest.mark.parametrize(
    "setter, value, attr", [("setAccelRange", 4, "AR"), ("setGyroRange", 250, "GR")]
)
def test_failed_write_keeps_range(bus, setter, value, attr):
    i2c, device = bus
    sensor = connect(i2c)
    device.get_ack.return_value = 0x11
    with pytest.raises(OSError):
        getattr(sensor, setter)(value)
    assert getattr(sensor, attr) == 3


@pytest.mark.parametrize("failure", [TimeoutError, OSError])
def test_failed_calibration_keeps_filters(bus, failure):
    i2c, _ = bus
    sensor = connect(i2c)
    sensor.getVals = Mock(return_value=bytes(14))
    sensor.KalmanFilter(1)
    previous = sensor.K
    if failure is TimeoutError:
        sensor.getVals.side_effect = TimeoutError()
    else:
        sensor.getVals.return_value = bytes(13)
    with pytest.raises(failure):
        sensor.KalmanFilter(1)
    assert sensor.K is previous


@pytest.mark.parametrize("size", [1, 2])
def test_short_data_read_does_not_consume_late_byte(bus, size):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    device.get_byte.side_effect = lambda: ConnectionHandler.get_byte(device)
    device.read.side_effect = [b"", bytes([0x71])]

    with pytest.raises(TimeoutError):
        sensor.getVals(0x75, size)

    device.read.assert_called_once_with(1)
    assert device.get_ack.call_count == 3
    device.disconnect.assert_called_once_with()


def test_slave_respects_open_write(bus):
    i2c, device = bus
    slave = I2CSlave(0x68, device)
    i2c.writeto(0x68, bytes([0x75]), stop=False)
    device.reset_mock()
    for operation in (
        slave.ping,
        slave.read_byte,
        lambda: slave.write_byte(1),
        lambda: I2CMaster(device),
    ):
        with pytest.raises(RuntimeError):
            operation()
    assert not device.mock_calls

    device.get_byte.return_value = 0x71
    i2c.readfrom_into(0x68, bytearray(1))
    assert slave.ping()


@pytest.mark.parametrize("setter, value", [("setAccelRange", 4), ("setGyroRange", 250)])
@pytest.mark.parametrize("failure", [TimeoutError, ConnectionError, RuntimeError])
def test_ambiguous_write_requires_reconfiguration(bus, setter, value, failure):
    i2c, device = bus
    sensor = connect(i2c)
    set_range = getattr(sensor, setter)
    device.get_ack.side_effect = failure()
    with pytest.raises(failure):
        set_range(value)

    device.get_ack.side_effect = None
    device.connect()
    device.get_byte.return_value = 0
    with pytest.raises(RuntimeError, match="range"):
        sensor.getRaw()

    set_range(value)
    device.get_byte.side_effect = pack(">7h", 8192, 0, 0, 0, 131, 0, 0)
    sample = sensor.getRaw()
    assert sample[0 if setter == "setAccelRange" else 4] == 1


@pytest.mark.parametrize("failure", [TimeoutError, RuntimeError])
def test_ping_recovers_after_failed_start(bus, failure):
    _, device = bus
    slave = I2CSlave(0x68, device)
    device.reset_mock()
    device.get_ack.side_effect = [failure("start"), 1]
    with pytest.raises(failure, match="start"):
        slave.ping()

    if failure is TimeoutError:
        device.disconnect.assert_called_once_with()
        assert device.get_ack.call_count == 1
        device.connect()
    else:
        assert device.send_byte.call_args == call(CP.I2C_STOP)
    device.get_ack.side_effect = None
    assert slave.ping()


def test_slave_write_allows_missing_device_for_waveform_capture(bus):
    _, device = bus
    slave = I2CSlave(0x52, device)
    device.reset_mock()
    device.get_ack.return_value = 0x11
    slave.write_byte(0)
    device.get_ack.assert_called_once_with()


def test_ping_preserves_start_error_when_stop_times_out(bus):
    _, device = bus
    slave = I2CSlave(0x68, device)
    device.get_ack.side_effect = [RuntimeError("start"), TimeoutError("stop")]
    with pytest.raises(RuntimeError, match="start"):
        slave.ping()
    device.disconnect.assert_called_once_with()
