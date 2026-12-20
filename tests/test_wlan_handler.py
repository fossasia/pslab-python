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


def test_connect_creates_new_socket_after_peer_closes(wlan, monkeypatch):
    handler, socket = wlan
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
    replacement.settimeout.assert_called_once_with(handler.timeout)
    replacement.connect.assert_called_once_with((handler.host, handler.port))
    handler.get_version.assert_called_once_with()


def test_read_zero_bytes_does_not_access_socket(wlan):
    handler, socket = wlan
    assert handler.read(0) == b""
    socket.recv.assert_not_called()
    socket.close.assert_not_called()
