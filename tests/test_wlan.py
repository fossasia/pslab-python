"""Tests for the WLAN connection handler."""

from unittest.mock import Mock

import pytest

from pslab.connection.wlan import WLANHandler


def test_read_raises_when_peer_closes_connection():
    handler = object.__new__(WLANHandler)
    handler._sock = Mock()
    handler._sock.recv.side_effect = [b"ab", b""]

    with pytest.raises(ConnectionError, match="connection closed"):
        handler.read(4)

    assert handler._sock.recv.call_count == 2
    handler._sock.settimeout.assert_not_called()
