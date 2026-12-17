"""Test ADS1115 transactions without a physical device."""

from unittest.mock import call, create_autospec, patch

import pytest

import pslab.protocol as CP
from pslab.bus.busio import I2C
from pslab.connection import ConnectionHandler
from pslab.external.ADS1115 import ADS1115
from pslab.peripherals import RadioLink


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


def test_get_raw_preserves_radiolink_bulk_calls():
    radio = create_autospec(RadioLink, instance=True)
    radio.readBulk.return_value = [0xFF, 0x00]
    adc = ADS1115(radio, address=0x49)
    adc.setChannel("DIFF_23")

    with patch("pslab.external.ADS1115.time.sleep"):
        assert adc.getRaw() == [-32]

    assert radio.mock_calls == [
        call.writeBulk(0x49, [0x01, 0xB3, 0x83]),
        call.readBulk(0x49, 0x00, 2),
    ]


def test_register_read_can_retry_after_an_i2c_read_error():
    device = create_autospec(ConnectionHandler, instance=True)
    device.get_ack.return_value = 1
    device.get_byte.side_effect = [TimeoutError("read timed out"), 0x12, 0x34]
    adc = ADS1115(I2C(device=device))

    with pytest.raises(TimeoutError, match="read timed out"):
        adc.readRegister(0x00)

    assert call(CP.I2C_STOP) in device.send_byte.call_args_list
    assert adc.readRegister(0x00) == 0x1234


@pytest.mark.parametrize("address_replies", [(0x11,), (0x01, 0x11)])
def test_register_read_fails_when_address_is_not_acknowledged(address_replies):
    device = create_autospec(ConnectionHandler, instance=True)
    device.get_ack.return_value = 0x01
    adc = ADS1115(I2C(device=device))
    device.send_byte.reset_mock()
    device.get_ack.side_effect = [*address_replies, 0x01]

    with pytest.raises(OSError, match="0x48 did not acknowledge"):
        adc.readRegister(0x00)

    device.get_byte.assert_not_called()
    assert device.send_byte.call_args_list[-1] == call(CP.I2C_STOP)

    device.get_ack.side_effect = None
    device.get_byte.side_effect = [0x12, 0x34]
    assert adc.readRegister(0x00) == 0x1234
