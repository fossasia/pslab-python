"""Tests for the HMC5883L magnetometer's I2C communication."""

from unittest.mock import Mock

import pytest

from pslab.external.HMC5883L import HMC5883L


def test_configure():
    bus = Mock()
    sensor = HMC5883L(bus, address=0x1F)

    assert [call.args for call in bus.writeto.call_args_list] == [
        (0x1F, b"\x00\x18"),
        (0x1F, b"\x01\xe0"),
        (0x1F, b"\x02\x00"),
    ]

    sensor.setSamplesToAverage(8)
    bus.writeto.assert_called_with(0x1F, b"\x00\x78")
    sensor.setDataOutputRate(15)
    bus.writeto.assert_called_with(0x1F, b"\x00\x70")
    sensor.setGain(8)
    bus.writeto.assert_called_with(0x1F, b"\x01\x00")


@pytest.mark.parametrize(
    "data, expected",
    [
        (b"\x00\x00\x00\x01\xff\xff", [0, 1, -1]),
        (b"\x7f\xff\x80\x00\x00\x00", [32767, -32768, 0]),
    ],
)
def test_read_signed_measurements(data, expected):
    bus = Mock()
    sensor = HMC5883L(bus)

    def read(address, register, buffer):
        assert address == 0x1E
        assert register == b"\x03"
        assert len(buffer) == 6
        buffer[:] = data

    bus.writeto_then_readfrom.side_effect = read

    assert sensor.getRaw() == pytest.approx([value / 230 for value in expected])


def test_read_failure_propagates():
    bus = Mock()
    sensor = HMC5883L(bus)
    bus.writeto_then_readfrom.side_effect = OSError("I2C failure")

    with pytest.raises(OSError, match="I2C failure"):
        sensor.getRaw()


@pytest.mark.parametrize(
    "method, invalid",
    [("setSamplesToAverage", 3), ("setDataOutputRate", 100), ("setGain", 0)],
)
def test_invalid_configuration_does_not_write(method, invalid):
    bus = Mock()
    sensor = HMC5883L(bus)
    bus.reset_mock()

    with pytest.raises(ValueError):
        getattr(sensor, method)(invalid)

    bus.writeto.assert_not_called()
