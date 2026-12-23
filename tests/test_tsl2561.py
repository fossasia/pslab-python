"""Verify TSL2561 register access without hardware."""

from unittest.mock import call, create_autospec, patch

from pslab.bus.busio import I2C
from pslab.external.TSL2561 import TSL2561
from pslab.peripherals import RadioLink


def test_current_i2c_reads_and_writes():
    bus = create_autospec(I2C, instance=True)
    registers = {0xAE: b"\x04\x00", 0xAC: b"\x34\x12", 0x8A: b"\x50"}

    def read(address, command, buffer):
        buffer[:] = registers[command[0]]

    bus.writeto_then_readfrom.side_effect = read

    with patch("pslab.external.TSL2561.time.sleep"):
        sensor = TSL2561(bus, address=0x49)

    assert sensor.getRaw() == [0x1234, 4, 0x1230]
    assert sensor.getID() == 0x50
    sensor.disable()
    assert bus.writeto.call_args_list == [
        call(0x49, b"\x80\x03"),
        call(0x49, b"\x81\x11"),
        call(0x49, b"\x80\x00"),
    ]
    bus.writeto_then_readfrom.assert_called_with(0x49, b"\x8a", b"\x50")


def test_legacy_radiolink_retains_bulk_calls():
    radio = create_autospec(RadioLink, instance=True)
    radio.readBulk.side_effect = [[4, 0], [12, 0], [4, 0], [12, 0]]

    with patch("pslab.external.TSL2561.time.sleep"):
        sensor = TSL2561(radio)

    assert sensor.getRaw() == [12, 4, 8]
    assert radio.writeBulk.call_args_list == [
        call(0x39, [0x80, 0x03]),
        call(0x39, [0x81, 0x11]),
    ]
    assert radio.readBulk.call_args_list == [
        call(0x39, 0xAE, 2),
        call(0x39, 0xAC, 2),
        call(0x39, 0xAE, 2),
        call(0x39, 0xAC, 2),
    ]
