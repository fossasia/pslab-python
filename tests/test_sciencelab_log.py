"""Exercise hardware log reads without a physical PSLab."""

from unittest.mock import Mock, call

import pytest

import pslab.protocol as CP
from pslab.connection.connection import ConnectionHandler, FirmwareVersion
from pslab.sciencelab import ScienceLab


@pytest.fixture
def lab():
    lab = ScienceLab.__new__(ScienceLab)
    lab.device = Mock(spec=ConnectionHandler)
    lab.firmware = FirmwareVersion(2, 0, 0)
    return lab


@pytest.mark.parametrize("payload", [b"", b" debug message \r"])
def test_read_log_consumes_the_line_before_the_ack(lab, payload):
    response = [bytes([byte]) for byte in payload + b"\n"]
    lab.device.read.side_effect = response

    assert lab.read_log() == payload.strip()
    assert lab.device.mock_calls == [
        call.send_byte(CP.COMMON),
        call.send_byte(CP.READ_LOG),
        *[call.read(1) for _ in response],
        call.get_ack(),
    ]


def test_read_log_times_out_before_the_terminator(lab):
    lab.device.read.side_effect = [b"x", b""]

    with pytest.raises(TimeoutError):
        lab.read_log()

    lab.device.get_ack.assert_not_called()


def test_read_log_rejects_firmware_without_the_command(lab):
    lab.firmware = FirmwareVersion(3, 0, 0)

    with pytest.raises(NotImplementedError):
        lab.read_log()

    assert lab.device.mock_calls == []
