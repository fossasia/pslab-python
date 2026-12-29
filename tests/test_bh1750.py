"""BH1750 command tests without a physical PSLab board."""

from unittest.mock import Mock, call

import pytest

import pslab.protocol as CP
from pslab.bus import busio
from pslab.connection import ConnectionHandler
from pslab.external.BH1750 import connect


@pytest.fixture
def bus():
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    i2c = busio.I2C(device)
    device.reset_mock()
    return i2c, device


def write_calls(address, command):
    return [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_WRITE_BULK),
        call.send_byte(address),
        call.send_byte(1),
        call.send_byte(command),
        call.get_ack(),
    ]


@pytest.mark.parametrize("address", [0x23, 0x5C])
def test_initialization(bus, address):
    i2c, device = bus
    sensor = connect(i2c, address=address)

    assert sensor.ADDRESS == address
    assert device.mock_calls == write_calls(address, 0x11)


@pytest.mark.parametrize(
    "mode,command", [("500mLx", 0x11), ("1000mLx", 0x10), ("4000mLx", 0x13)]
)
def test_range_command(bus, mode, command):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()

    sensor.setRange(mode)

    assert device.mock_calls == write_calls(0x23, command)


@pytest.mark.parametrize("address", [0x23, 0x5C])
@pytest.mark.parametrize(
    "data,lux", [(b"\x00\x00", 0), (b"\x01\x20", 240), (b"\xff\xff", 54612.5)]
)
def test_read_measurement(bus, address, data, lux):
    i2c, device = bus
    sensor = connect(i2c, address=address)
    sensor.setRange("1000mLx")
    device.reset_mock()
    device.read.side_effect = [bytes([byte]) for byte in data * 2]

    for _ in range(2):
        assert sensor.getRaw() == [lux]

    assert (
        device.mock_calls
        == [
            call.send_byte(CP.I2C_HEADER),
            call.send_byte(CP.I2C_START),
            call.send_byte((address << 1) | 1),
            call.get_ack(),
            call.send_byte(CP.I2C_HEADER),
            call.send_byte(CP.I2C_READ_MORE),
            call.read(1),
            call.get_ack(),
            call.send_byte(CP.I2C_HEADER),
            call.send_byte(CP.I2C_READ_END),
            call.read(1),
            call.get_ack(),
            call.send_byte(CP.I2C_HEADER),
            call.send_byte(CP.I2C_STOP),
            call.get_ack(),
        ]
        * 2
    )


@pytest.mark.parametrize("failure", ["data", "data_ack", "stop", "data_and_stop"])
def test_read_recovers_after_communication_error(bus, failure):
    i2c, device = bus
    sensor = connect(i2c)
    sensor.setRange("1000mLx")
    device.reset_mock()
    error = TimeoutError("communication timed out")
    if failure == "data_and_stop":
        error = OSError("read failed")
    device.read.side_effect = (
        [error] if failure in ("data", "data_and_stop") else [b"\x01", b"\x20"]
    )
    device.get_ack.side_effect = {
        "data": [1, 1],
        "data_ack": [1, error, 1],
        "stop": [1, 1, 1, error],
        "data_and_stop": [1, TimeoutError("stop")],
    }[failure]

    with pytest.raises(type(error), match=str(error)):
        sensor.getRaw()

    device.disconnect.assert_called_once_with()
    assert device.mock_calls[-1] == call.disconnect()
    device.connect()
    assert i2c._i2c_mode is None
    assert not i2c._running
    device.reset_mock()
    device.get_ack.side_effect = None
    device.read.side_effect = [b"\x01", b"\x20"]
    assert sensor.getRaw() == [240]
    assert device.mock_calls == [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_START),
        call.send_byte(0x47),
        call.get_ack(),
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_READ_MORE),
        call.read(1),
        call.get_ack(),
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_READ_END),
        call.read(1),
        call.get_ack(),
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_STOP),
        call.get_ack(),
    ]
