"""Hardware-independent tests for the HMC5883L sensor driver."""

from threading import Event, Thread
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
            bytes([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]),
            [1000 / 230.0, -1000 / 230.0, 300 / 230.0],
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
    get_vals = Mock(return_value=values)
    monkeypatch.setattr(sensor, "getVals", get_vals)

    assert sensor.getRaw() is False
    get_vals.assert_called_once_with(0x03, 6)


def test_set_gain_waits_for_an_in_progress_read():
    i2c = Mock()
    read_started = Event()
    release_read = Event()
    gain_write_started = Event()
    readings = []

    def read_transaction(address, register, buffer):
        read_started.set()
        assert release_read.wait(timeout=2)
        buffer[:] = bytes([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C])

    i2c.writeto_then_readfrom.side_effect = read_transaction
    sensor = connect(i2c)

    def record_write(address, buffer):
        if buffer[0] == sensor.CONFB:
            gain_write_started.set()

    i2c.writeto.side_effect = record_write

    reader = Thread(target=lambda: readings.append(sensor.getRaw()))
    reader.start()
    assert read_started.wait(timeout=1)

    def change_gain():
        sensor.setGain(2)

    changer = Thread(target=change_gain)
    changer.start()

    assert not gain_write_started.wait(timeout=0.05)

    release_read.set()
    reader.join(timeout=1)
    changer.join(timeout=1)

    assert not reader.is_alive()
    assert not changer.is_alive()
    assert readings == [
        pytest.approx([1000 / 230.0, -1000 / 230.0, 300 / 230.0])
    ]
    assert gain_write_started.is_set()
    assert sensor.gainValue == sensor.gain_choices.index(2)
