"""Tests for WLAN reads without a physical PSLab."""

from unittest.mock import Mock

import pytest

from pslab.connection.wlan import WLANHandler


@pytest.fixture
def wlan(monkeypatch):
    socket = Mock()
    monkeypatch.setattr("pslab.connection.wlan.socket.socket", Mock(return_value=socket))
    return WLANHandler(), socket


def test_read_handles_short_chunks(wlan):
    handler, socket = wlan
    socket.recv.side_effect = [b"a", b"bc"]

    assert handler.read(3) == b"abc"
    assert [call.args for call in socket.recv.call_args_list] == [(3,), (2,)]
    socket.close.assert_not_called()


@pytest.mark.parametrize("chunks", [[b""], [b"a", b""]])
def test_read_raises_when_peer_closes(wlan, chunks):
    handler, socket = wlan
    socket.recv.side_effect = chunks

    with pytest.raises(ConnectionError, match="closed the WLAN connection"):
        handler.read(3)

    assert socket.recv.call_count == len(chunks)
    socket.close.assert_called_once_with()


@pytest.mark.parametrize("timeout", [0, 0.25, 5.0, None])
def test_connect_creates_new_socket_after_peer_closes(wlan, monkeypatch, timeout):
    handler, socket = wlan
    handler.timeout = timeout
    assert handler.timeout == timeout
    socket.settimeout.assert_called_with(timeout)
    socket.recv.return_value = b""
    socket.fileno.return_value = 3

    def close_socket():
        socket.fileno.return_value = -1

    socket.close.side_effect = close_socket
    replacement = Mock()
    monkeypatch.setattr(
        "pslab.connection.wlan.socket.socket", Mock(return_value=replacement)
    )
    monkeypatch.setattr(handler, "get_version", Mock())

    with pytest.raises(ConnectionError):
        handler.read(1)

    handler.connect()
    replacement.settimeout.assert_called_once_with(timeout)
    replacement.connect.assert_called_once_with((handler.host, handler.port))
    handler.get_version.assert_called_once_with()


def test_rejected_timeout_preserves_previous_value(wlan):
    handler, socket = wlan
    handler.timeout = 2.5
    socket.settimeout.side_effect = ValueError("invalid timeout")

    with pytest.raises(ValueError, match="invalid timeout"):
        handler.timeout = -1

    assert handler.timeout == 2.5


@pytest.mark.parametrize("failure", ["connect", "handshake"])
def test_failed_connect_closes_socket(wlan, monkeypatch, failure):
    handler, socket = wlan
    socket.fileno.return_value = 3
    handshake = Mock()
    monkeypatch.setattr(handler, "get_version", handshake)
    failing_call = socket.connect if failure == "connect" else handshake
    failing_call.side_effect = OSError("connection failed")

    with pytest.raises(OSError, match="connection failed"):
        handler.connect()

    socket.close.assert_called_once_with()


@pytest.mark.parametrize("operation", ["read", "write"])
@pytest.mark.parametrize(
    "error, closes", [(ConnectionResetError, True), (TimeoutError, False)]
)
def test_transport_errors(wlan, operation, error, closes):
    handler, socket = wlan
    socket.recv.side_effect = error("failed receive")
    socket.send.side_effect = error("failed send")

    with pytest.raises(error):
        if operation == "read":
            handler.read(1)
        else:
            handler.write(b"a")

    assert socket.close.call_count == int(closes)


def test_write_handles_partial_sends(wlan):
    handler, socket = wlan
    socket.send.side_effect = [1, 2]

    assert handler.write(b"abc") == 3
    assert [call.args for call in socket.send.call_args_list] == [(b"abc",), (b"bc",)]
    socket.close.assert_not_called()


def test_write_zero_progress_raises_connection_error(wlan):
    handler, socket = wlan
    socket.send.side_effect = [1, 0]

    with pytest.raises(ConnectionError):
        handler.write(b"abc")

    assert socket.send.call_count == 2
    socket.close.assert_called_once_with()


def test_write_empty_buffer_does_not_access_socket(wlan):
    handler, socket = wlan
    assert handler.write(b"") == 0
    socket.send.assert_not_called()
    socket.close.assert_not_called()


def test_read_zero_bytes_does_not_access_socket(wlan):
    handler, socket = wlan
    assert handler.read(0) == b""
    socket.recv.assert_not_called()
    socket.close.assert_not_called()
