"""SHT21 bus transactions without a physical sensor."""

from unittest.mock import Mock, call

import pytest

import pslab.protocol as CP
from pslab.bus import busio
from pslab.connection import ConnectionHandler
from pslab.external.SHT21 import connect


@pytest.fixture
def bus(monkeypatch):
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    i2c = busio.I2C(device)
    device.reset_mock()
    sleep = Mock()
    monkeypatch.setattr("pslab.external.SHT21.time.sleep", sleep)
    return i2c, device, sleep


def write_calls(address, command):
    return [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_WRITE_BULK),
        call.send_byte(address),
        call.send_byte(1),
        call.send_byte(command),
        call.get_ack(),
    ]


@pytest.mark.parametrize("address", [0x40, 0x41])
def test_reset(bus, address):
    i2c, device, sleep = bus
    sensor = connect(i2c, address=address)
    sensor.init()

    assert device.mock_calls == write_calls(address, 0xFE) * 2
    assert sleep.call_args_list == [call(0.1), call(0.1)]


@pytest.mark.parametrize("address", [0x40, 0x41])
@pytest.mark.parametrize(
    "low,checksum", [(0x00, 0x23), (0x01, 0x12), (0x02, 0x41), (0x03, 0x70)]
)
@pytest.mark.parametrize(
    "parameter,command,delay,expected",
    [("temperature", 0xF3, 0.1, 41.01), ("humidity", 0xF5, 0.05, 56.5)],
)
def test_measurement(bus, address, low, checksum, parameter, command, delay, expected):
    i2c, device, sleep = bus
    sensor = connect(i2c, address=address)
    sensor.selectParameter(parameter)
    device.reset_mock()
    sleep.reset_mock()
    # CRC literals come from polynomial division of (0x8000 | low) << 8
    # by 0x131. Status bits participate in CRC but not in conversion.
    device.get_byte.side_effect = [0x80, low, checksum] * 2

    for _ in range(2):
        assert sensor.getRaw() == pytest.approx([expected])

    read_calls = [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_START),
        call.send_byte((address << 1) | 1),
        call.get_ack(),
    ]
    for operation in [CP.I2C_READ_MORE, CP.I2C_READ_MORE, CP.I2C_READ_END]:
        read_calls += [
            call.send_byte(CP.I2C_HEADER),
            call.send_byte(operation),
            call.get_byte(),
            call.get_ack(),
        ]
    read_calls += [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_STOP),
        call.get_ack(),
    ]
    assert device.mock_calls == (write_calls(address, command) + read_calls) * 2
    assert sleep.call_args_list == [call(delay), call(delay)]


def test_default_temperature_waits_between_command_and_read(bus):
    i2c, device, sleep = bus
    sensor = connect(i2c)
    device.reset_mock()
    device.get_byte.side_effect = [0x80, 0x00, 0x23]

    def check_delay(seconds):
        assert seconds == 0.1
        assert device.mock_calls == write_calls(0x40, 0xF3)

    sleep.side_effect = check_delay
    assert sensor.getRaw() == pytest.approx([41.01])


@pytest.mark.parametrize("parameter", ["temperature", "humidity"])
def test_bad_checksum_does_not_prevent_next_measurement(bus, parameter):
    i2c, device, _ = bus
    sensor = connect(i2c)
    sensor.selectParameter(parameter)
    device.get_byte.side_effect = [0x80, 0x00, 0x00, 0x80, 0x00, 0x23]

    assert sensor.getRaw() is False
    expected = 41.01 if parameter == "temperature" else 56.5
    assert sensor.getRaw() == pytest.approx([expected])


@pytest.mark.parametrize(
    "failure",
    [
        "read",
        "read_ack",
        "stop",
        "read_and_stop",
        "nack",
        "start_ack",
        "start_and_stop",
    ],
)
def test_failed_transfer_releases_bus(bus, failure):
    i2c, device, _ = bus
    sensor = connect(i2c)
    device.reset_mock()
    read_error = TimeoutError("read timed out")
    if failure in ("read_and_stop", "start_and_stop"):
        read_error = OSError("transfer failed")
    stop_error = TimeoutError("STOP timed out")
    device.get_byte.side_effect = (
        [read_error] if failure in ("read", "read_and_stop") else [0x80, 0x00, 0x23]
    )
    device.get_ack.side_effect = {
        "read": [1, 1, 1],
        "read_ack": [1, 1, read_error, 1],
        "stop": [1, 1, 1, 1, 1, stop_error],
        "read_and_stop": [1, 1, stop_error],
        "nack": [1, 0x11, 1],
        "start_ack": [1, read_error, 1],
        "start_and_stop": [1, read_error, stop_error],
    }[failure]

    with pytest.raises(OSError) as caught:
        sensor.getRaw()

    if failure in ("read", "read_ack", "read_and_stop", "start_ack", "start_and_stop"):
        assert caught.value is read_error
    elif failure == "stop":
        assert caught.value is stop_error
    else:
        assert "acknowledge" in str(caught.value)
        device.get_byte.assert_not_called()

    if failure == "nack":
        assert device.mock_calls[-3:] == [
            call.send_byte(CP.I2C_HEADER),
            call.send_byte(CP.I2C_STOP),
            call.get_ack(),
        ]
        device.disconnect.assert_not_called()
    else:
        device.disconnect.assert_called_once_with()
        assert device.mock_calls[-1] == call.disconnect()
        device.connect()

    assert i2c._i2c_mode is None
    assert not i2c._running
    device.get_ack.side_effect = None
    device.get_byte.side_effect = [0x80, 0x00, 0x23]
    assert sensor.getRaw() == pytest.approx([41.01])


@pytest.mark.parametrize("mode", [0, 1])
def test_read_preserves_active_transaction(bus, mode):
    i2c, device, _ = bus
    i2c._start(0x40, mode)
    device.reset_mock()

    with pytest.raises(RuntimeError, match="already active"):
        i2c.readfrom_into(0x40, bytearray(3))

    assert device.mock_calls == []
    assert i2c._running
    assert i2c._i2c_mode == mode
