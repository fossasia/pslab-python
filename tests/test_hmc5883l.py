"""Hardware-independent tests for the HMC5883L sensor driver."""

from unittest.mock import Mock, call

import pytest

import pslab.protocol as CP
from pslab.bus import busio
from pslab.connection import ConnectionHandler
from pslab.external.HMC5883L import connect


@pytest.fixture
def bus():
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    i2c = busio.I2C(device)
    device.reset_mock()
    return i2c, device


def write_calls(address, register, value):
    return [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_WRITE_BULK),
        call.send_byte(address),
        call.send_byte(2),
        call.send_byte(register),
        call.send_byte(value),
        call.get_ack(),
    ]


def test_initialization_writes_configuration_registers(bus):
    i2c, device = bus

    sensor = connect(i2c)

    assert sensor.ADDRESS == 0x1E
    assert device.mock_calls == (
        write_calls(0x1E, 0x00, 0x18)
        + write_calls(0x1E, 0x01, 0xE0)
        + write_calls(0x1E, 0x02, 0x00)
    )


def test_custom_address_is_used_for_register_writes(bus):
    i2c, device = bus

    sensor = connect(i2c, address=0x1D)

    assert sensor.ADDRESS == 0x1D
    assert device.mock_calls == (
        write_calls(0x1D, 0x00, 0x18)
        + write_calls(0x1D, 0x01, 0xE0)
        + write_calls(0x1D, 0x02, 0x00)
    )


@pytest.mark.parametrize(
    ("setter", "value", "register", "expected"),
    [
        ("setSamplesToAverage", 4, 0x00, 0x58),
        ("setDataOutputRate", 15, 0x00, 0x10),
        ("setGain", 2, 0x01, 0xC0),
    ],
)
def test_configuration_setters(bus, setter, value, register, expected):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()

    getattr(sensor, setter)(value)

    assert device.mock_calls == write_calls(0x1E, register, expected)


@pytest.mark.parametrize(
    ("raw_values", "expected"),
    [
        (
            bytes([0x03, 0xE8, 0xFC, 0x18, 0x00, 0x00]),
            [1000 / 230.0, -1000 / 230.0, 0.0],
        ),
        (
            bytes([0x00, 0x00, 0x00, 0x01, 0xFF, 0xFF]),
            [0.0, 1 / 230.0, -1 / 230.0],
        ),
    ],
)
def test_get_raw_reads_and_scales_signed_axis_values(bus, raw_values, expected):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    device.get_byte.side_effect = raw_values

    assert sensor.getRaw() == pytest.approx(expected)

    assert call.send_byte(CP.I2C_RESTART) in device.mock_calls
    assert call.send_byte(CP.I2C_READ_MORE) in device.mock_calls
    assert call.send_byte(CP.I2C_READ_END) in device.mock_calls


@pytest.mark.parametrize("values", [bytearray(), bytearray([1, 2, 3])])
def test_get_raw_returns_false_for_incomplete_data(bus, monkeypatch, values):
    i2c, _ = bus
    sensor = connect(i2c)
    monkeypatch.setattr(sensor, "getVals", lambda address, count: values)

    assert sensor.getRaw() is False
