"""Unit tests for binary integer helpers on ConnectionHandler/SerialHandler."""

from unittest.mock import Mock, patch

import pytest

from pslab.connection import SerialHandler


def make_handler(read_bytes: bytes) -> SerialHandler:
    """Create an unopened SerialHandler whose serial backend returns read_bytes."""
    with patch("pslab.connection._serial._check_serial_access_permission"):
        handler = SerialHandler(port="mock_port")
    handler._ser = Mock()
    handler._ser.read.return_value = read_bytes
    return handler


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"\x00", 0),
        (b"\x01", 1),
        (b"\xff", 255),
    ],
)
def test_get_byte_decodes_complete_values(raw: bytes, expected: int):
    handler = make_handler(raw)
    assert handler.get_byte() == expected
    handler._ser.read.assert_called_once_with(1)


def test_get_byte_raises_timeout_on_empty_read():
    handler = make_handler(b"")
    with pytest.raises(TimeoutError):
        handler.get_byte()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"\x00\x00", 0),
        (b"\x01\x00", 1),
        (b"\x34\x12", 0x1234),
        (b"\xff\xff", 0xFFFF),
    ],
)
def test_get_int_decodes_complete_little_endian_values(raw: bytes, expected: int):
    handler = make_handler(raw)
    assert handler.get_int() == expected
    handler._ser.read.assert_called_once_with(2)


@pytest.mark.parametrize("short_read", [b"", b"\x01"])
def test_get_int_raises_timeout_on_short_read(short_read: bytes):
    handler = make_handler(short_read)
    with pytest.raises(TimeoutError):
        handler.get_int()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"\x00\x00\x00\x00", 0),
        (b"\x01\x00\x00\x00", 1),
        (b"\x78\x56\x34\x12", 0x12345678),
        (b"\xff\xff\xff\xff", 0xFFFFFFFF),
    ],
)
def test_get_long_decodes_complete_little_endian_values(raw: bytes, expected: int):
    handler = make_handler(raw)
    assert handler.get_long() == expected
    handler._ser.read.assert_called_once_with(4)


@pytest.mark.parametrize("short_read", [b"", b"\x01", b"\x01\x02", b"\x01\x02\x03"])
def test_get_long_raises_timeout_on_short_read(short_read: bytes):
    handler = make_handler(short_read)
    with pytest.raises(TimeoutError):
        handler.get_long()
