"""Check SPI response framing without a connected board."""

from io import BytesIO
from unittest.mock import Mock, call

import pytest

from pslab.bus.spi import SPISlave
from pslab.connection import ConnectionHandler


def _device(reply: bytes) -> Mock:
    device = Mock(spec=ConnectionHandler)
    device.read.side_effect = BytesIO(reply).read
    device.get_ack.side_effect = lambda: ConnectionHandler.get_ack(device)
    return device


def test_transfer8_reads_one_byte_before_ack():
    """Keep the acknowledgement separate from the response byte."""
    device = _device(b"\xa5\x01")

    assert SPISlave(device).transfer8(0x55) == 0xA5
    assert device.read.call_args_list == [call(1), call(1)]


def test_read16_bulk_reads_ack_after_each_word():
    """Keep consecutive 16-bit responses aligned."""
    device = _device(b"\x34\x12\x01\xcd\xab\x01")

    assert SPISlave(device).read16_bulk(2) == [0x1234, 0xABCD]
    assert device.read.call_args_list == [call(2), call(1), call(2), call(1)]


def test_write8_rejects_missing_ack():
    """A response byte alone does not acknowledge a write."""
    device = _device(b"\x01")

    with pytest.raises(TimeoutError):
        SPISlave(device).write8(0x55)

    assert device.read.call_args_list == [call(1), call(1)]
