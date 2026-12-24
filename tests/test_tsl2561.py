"""TSL2561 register access through the PSLab I2C bus."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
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


@pytest.mark.parametrize("phase", [0, 1, 2], ids=["address", "command", "restart"])
def test_nack_aborts_read(bus, phase):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    device.get_ack.side_effect = [1] * phase + [0x11, 1]

    with pytest.raises(OSError):
        sensor.getRaw()

    device.get_byte.assert_not_called()
    device.get_ack.side_effect = None
    assert sensor.getRaw() == [0, 0, 0]


def test_read_recovers_after_reconnect(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.get_ack.side_effect = [1, 1, 1, TimeoutError("read")]

    with pytest.raises(TimeoutError, match="read"):
        sensor.getID()

    device.disconnect.assert_called_once_with()
    assert device.mock_calls[-1] == call.disconnect()
    device.connect()
    device.get_ack.side_effect = None
    device.get_byte.return_value = 0x50
    assert sensor.getID() == 0x50


def test_two_sensors_share_a_bus(bus):
    i2c, device = bus
    first = connect(i2c)
    second = connect(i2c, address=0x49)
    reading = Event()
    resume = Event()

    def read_byte():
        reading.set()
        assert resume.wait(5)
        return 0x50

    device.get_byte.side_effect = read_byte
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(first.getID)
        assert reading.wait(5)
        b = pool.submit(second.getID)
        resume.set()
        assert a.result() == b.result() == 0x50


def test_direct_read_recovers_after_nack(bus):
    i2c, device = bus
    data = bytearray(1)
    device.get_ack.side_effect = [0x11, 1]
    with pytest.raises(OSError):
        i2c.readfrom_into(0x39, data)

    device.disconnect.assert_not_called()
    device.get_ack.side_effect = None
    device.get_byte.return_value = 0x50
    i2c.readfrom_into(0x39, data)
    assert data == b"\x50"


def test_no_stop_write_recovers_after_nack(bus):
    i2c, device = bus
    device.get_ack.side_effect = [0x11, 1]
    with pytest.raises(OSError):
        i2c.writeto(0x39, b"\x8a", stop=False)

    device.get_ack.side_effect = None
    i2c.readfrom_into(0x39, bytearray(1))


def test_no_stop_write_recovers_after_send_error(bus):
    i2c, device = bus
    device.send_byte.side_effect = [None] * 3 + [TimeoutError("send"), None, None]
    with pytest.raises(TimeoutError, match="send"):
        i2c.writeto(0x39, b"\x8a", stop=False)

    device.disconnect.assert_called_once_with()
    device.connect()
    device.send_byte.side_effect = None
    i2c.readfrom_into(0x39, bytearray(1))


def test_no_stop_write_leaves_transfer_open(bus):
    i2c, device = bus
    device.reset_mock()
    i2c.writeto(0x39, b"\x8a", stop=False)
    device.get_ack.assert_called_once_with()
    assert device.send_byte.call_args == call(0x8A)


def test_failed_stop_preserves_transfer_error(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.get_ack.side_effect = [1, 1, 1, TimeoutError("stop")]
    device.get_byte.side_effect = OSError("read failed")
    with pytest.raises(OSError, match="read failed"):
        sensor.getID()
    device.disconnect.assert_called_once_with()
