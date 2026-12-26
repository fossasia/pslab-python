"""Shared I2C transfers without a PSLab board."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, call, patch

import pytest

import pslab.protocol as CP
from pslab.bus import busio
from pslab.bus.i2c import I2CSlave
from pslab.connection import ConnectionHandler
from pslab.connection.wlan import WLANHandler
from pslab.external.bmp180 import BMP180


@pytest.fixture
def device():
    connection = Mock(spec=ConnectionHandler)
    connection.get_ack.return_value = 1
    return connection


@pytest.mark.parametrize("continuation", [False, True])
def test_payload_nack_stops_write(device, continuation):
    bus = busio.I2C(device)
    if continuation:
        bus.writeto(0x39, b"\x80", stop=False)

    device.reset_mock()
    device.get_ack.side_effect = [1, 1, 0x11, 1]
    with pytest.raises(busio.I2CNackError):
        bus.writeto(0x39, b"\xaa\xbb\xcc", stop=continuation)

    assert call(0xCC) not in device.send_byte.call_args_list
    assert device.send_byte.call_args == call(CP.I2C_STOP)
    device.get_ack.side_effect = None
    bus.writeto(0x39, b"\x80")


def test_context_exit_releases_only_its_own_transfer(device):
    other = busio.I2C(device)
    with busio.I2C(device) as bus:
        bus.writeto(0x39, b"\x80", stop=False)
        device.reset_mock()
        other.deinit()
        device.send_byte.assert_not_called()

    bus.deinit()
    assert device.send_byte.call_args_list == [call(CP.I2C_HEADER), call(CP.I2C_STOP)]
    other.writeto(0x39, b"\x80")


def test_deinit_releases_bus_after_stop_timeout(device):
    bus = busio.I2C(device)
    bus.writeto(0x39, b"\x80", stop=False)
    device.get_ack.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        bus.deinit()

    device.disconnect.assert_called_once_with()
    device.connect()
    device.get_ack.side_effect = None
    bus.writeto(0x39, b"\x80")


@pytest.mark.parametrize("failure", [TimeoutError, RuntimeError])
def test_ping_recovers_after_failed_start(device, failure):
    slave = I2CSlave(0x68, device)
    device.reset_mock()
    device.get_ack.side_effect = [failure("start"), 1]
    with pytest.raises(failure, match="start"):
        slave.ping()

    if failure is TimeoutError:
        device.disconnect.assert_called_once_with()
        assert device.get_ack.call_count == 1
        device.connect()
    else:
        assert device.send_byte.call_args == call(CP.I2C_STOP)
    device.get_ack.side_effect = None
    assert slave.ping()


def test_ping_preserves_start_error_when_stop_times_out(device):
    slave = I2CSlave(0x68, device)
    device.get_ack.side_effect = [RuntimeError("start"), TimeoutError("stop")]
    with pytest.raises(RuntimeError, match="start"):
        slave.ping()
    device.disconnect.assert_called_once_with()


def test_timeout_preserves_bmp180_oversampling(device):
    device.read.return_value = bytes(2)
    with patch("pslab.bus.i2c.autoconnect", return_value=device):
        sensor = BMP180(mode=2)

    device.get_ack.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        sensor.read(2)

    assert sensor.oversampling == 2


def test_slave_write_reports_bus_collision(device):
    slave = I2CSlave(0x52, device)
    device.get_ack.return_value = 0x21
    with pytest.raises(OSError, match="status 2"):
        slave.write_byte(0)


def test_deinit_from_another_thread_leaves_transfer_open(device):
    bus = busio.I2C(device)
    bus.writeto(0x39, b"\x80", stop=False)
    device.reset_mock()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(bus.deinit).result()
    device.send_byte.assert_not_called()
    bus.deinit()
    assert device.send_byte.call_args == call(CP.I2C_STOP)


def test_context_preserves_body_error_when_stop_fails(device):
    with pytest.raises(ValueError, match="body") as error:
        with busio.I2C(device) as bus:
            bus.writeto(0x39, b"\x80", stop=False)
            device.get_ack.side_effect = TimeoutError
            raise ValueError("body")

    assert isinstance(error.value.__cause__, TimeoutError)
    device.disconnect.assert_called_once_with()


def test_wlan_eof_during_slave_read_releases_bus():
    with patch("pslab.connection.wlan.socket.socket") as socket:
        device = WLANHandler()
    socket.return_value.recv.side_effect = [b"\x01", b""]
    slave = I2CSlave(0x39, device)
    with pytest.raises(ConnectionError):
        slave.read(2)
    socket.return_value.close.assert_called_once_with()
    assert not slave._state.lock.locked()


@pytest.mark.parametrize("explicit_cleanup", [False, True])
def test_recover_write_after_owner_thread_exits(device, explicit_cleanup):
    bus = busio.I2C(device)
    other = busio.I2C(device)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(bus.writeto, 0x39, b"\x80", stop=False).result()
        with pytest.raises(RuntimeError, match="active"):
            other.writeto(0x39, b"\x81")

    device.reset_mock()
    if explicit_cleanup:
        bus.deinit()
        assert device.send_byte.call_args == call(CP.I2C_STOP)
    other.writeto(0x39, b"\x81")
    assert device.send_byte.call_args_list[:2] == [
        call(CP.I2C_HEADER),
        call(CP.I2C_STOP),
    ]
    bus.writeto(0x39, b"\x80", stop=False)
    bus.deinit()


def test_abandoned_write_stop_timeout_requires_reconnect(device):
    bus = busio.I2C(device)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(bus.writeto, 0x39, b"\x80", stop=False).result()

    device.get_ack.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        bus.writeto(0x39, b"\x81")
    device.disconnect.assert_called_once_with()

    device.connect()
    device.get_ack.side_effect = None
    bus.writeto(0x39, b"\x81")
