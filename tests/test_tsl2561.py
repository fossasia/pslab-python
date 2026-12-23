"""TSL2561 register access through the PSLab I2C bus."""

from unittest.mock import Mock, call

import pytest

from pslab.bus import busio
from pslab.connection import ConnectionHandler
from pslab.external.TSL2561 import connect


@pytest.fixture
def bus(monkeypatch):
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    device.get_byte.return_value = 0
    monkeypatch.setattr("pslab.external.TSL2561.time.sleep", Mock())
    return Mock(spec=busio.I2C, wraps=busio.I2C(device)), device


def test_read_channels_and_id(bus):
    i2c, device = bus
    sensor = connect(i2c)
    i2c.reset_mock()
    device.get_byte.side_effect = [0x02, 0x01, 0x34, 0x12, 0x50]

    assert sensor.getRaw() == [0x1234, 0x0102, 0x1132]
    assert sensor.getID() == 0x50
    assert i2c.writeto_then_readfrom.call_args_list == [
        call(0x39, b"\xae", b"\x02\x01"),
        call(0x39, b"\xac", b"\x34\x12"),
        call(0x39, b"\x8a", b"\x50"),
    ]


def test_configure_alternate_address(bus):
    i2c, _ = bus
    sensor = connect(i2c, address=0x49)
    sensor.setGain("1x")
    sensor.setTiming(sensor.INTEGRATIONTIME_402MS)
    sensor.setGain("16x")
    sensor.disable()

    assert i2c.writeto.call_args_list == [
        call(0x49, b"\x80\x03"),
        call(0x49, b"\x81\x11"),
        call(0x49, b"\x81\x01"),
        call(0x49, b"\x81\x02"),
        call(0x49, b"\x81\x12"),
        call(0x49, b"\x80\x00"),
    ]
