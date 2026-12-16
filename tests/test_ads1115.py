"""Test ADS1115 transactions without a physical device."""

from unittest.mock import call, create_autospec, patch

import pytest

from pslab.bus.busio import I2C
from pslab.external.ADS1115 import ADS1115


@pytest.mark.parametrize(
    ("channel", "configuration", "reply", "expected"),
    [
        ("UNI_0", b"\xc3\x83", b"\x01\x00", 32),
        ("DIFF_23", b"\xb3\x83", b"\xff\x00", -32),
    ],
)
def test_get_raw_uses_i2c_transactions(channel, configuration, reply, expected):
    bus = create_autospec(I2C, instance=True)
    adc = ADS1115(bus, address=0x49)
    adc.setChannel(channel)

    def read_register(address, register, buffer):
        buffer[:] = reply

    bus.writeto_then_readfrom.side_effect = read_register

    with patch("pslab.external.ADS1115.time.sleep"):
        assert adc.getRaw() == [expected]

    assert bus.mock_calls == [
        call.writeto(0x49, b"\x01" + configuration),
        call.writeto_then_readfrom(0x49, b"\x00", bytearray(reply)),
    ]


def test_get_last_results_decodes_negative_full_scale():
    bus = create_autospec(I2C, instance=True)
    adc = ADS1115(bus)

    def read_register(address, register, buffer):
        buffer[:] = b"\x80\x00"

    bus.writeto_then_readfrom.side_effect = read_register

    assert adc.getLastResults() == -4096
    bus.writeto_then_readfrom.assert_called_once_with(0x48, b"\x00", b"\x80\x00")
