"""Verify TSL2561 register access without hardware."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import call, create_autospec, patch

import pytest

import pslab.protocol as CP
from pslab.bus.busio import I2C
from pslab.connection import ConnectionHandler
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


def test_gain_change_preserves_configured_integration_time():
    bus = create_autospec(I2C, instance=True)
    with patch("pslab.external.TSL2561.time.sleep") as sleep:
        sensor = TSL2561(bus)
        sensor.setGain("1x")
        sensor.wait()

    bus.writeto.assert_called_with(0x39, b"\x81\x01")
    sleep.assert_called_with(0.102)


def test_legacy_id_returns_failed_read_signal():
    radio = create_autospec(RadioLink, instance=True)
    radio.readBulk.side_effect = [[4, 0], [12, 0], False]
    with patch("pslab.external.TSL2561.time.sleep"):
        sensor = TSL2561(radio)

    assert sensor.getID() is False


@pytest.mark.parametrize("stop_fails", [False, True])
def test_combined_read_releases_transaction_after_timeout(stop_fails):
    device = create_autospec(ConnectionHandler, instance=True)
    device.get_ack.return_value = 1
    bus = I2C(device=device)
    device.get_byte.side_effect = [TimeoutError("read timed out"), 0x12]
    stop_error_pending = stop_fails

    def acknowledge():
        nonlocal stop_error_pending
        if stop_error_pending and device.send_byte.call_args == call(CP.I2C_STOP):
            stop_error_pending = False
            raise TimeoutError("stop timed out")
        return 1

    device.get_ack.side_effect = acknowledge
    buffer = bytearray(1)
    with pytest.raises(TimeoutError, match="read timed out"):
        bus.writeto_then_readfrom(0x39, b"\x8a", buffer)

    assert call(CP.I2C_STOP) in device.send_byte.call_args_list
    bus.writeto_then_readfrom(0x39, b"\x8a", buffer)
    assert buffer == b"\x12"


def test_combined_read_serializes_other_writes_to_the_same_bus():
    device = create_autospec(ConnectionHandler, instance=True)
    device.get_ack.return_value = 1
    bus = I2C(device=device)
    reading = Event()
    release_read = Event()
    write_entered = Event()
    write_sent = Event()
    buffer = bytearray(1)

    def read_byte():
        reading.set()
        assert release_read.wait(3)
        return 0x50

    original_write_bulk = bus._write_bulk

    def observe_write(*args):
        write_sent.set()
        return original_write_bulk(*args)

    def write():
        write_entered.set()
        bus.writeto(0x39, b"\x80\x03")

    device.get_byte.side_effect = read_byte
    with (
        patch.object(bus, "_write_bulk", side_effect=observe_write),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        read = pool.submit(bus.writeto_then_readfrom, 0x39, b"\x8a", buffer)
        assert reading.wait(3)
        written = pool.submit(write)
        try:
            assert write_entered.wait(3)
            assert not write_sent.wait(0.1)
        finally:
            release_read.set()
        read.result(timeout=3)
        written.result(timeout=3)

    assert write_sent.is_set()
    assert buffer == b"\x50"
