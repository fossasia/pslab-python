"""Unit tests for WaveformGenerator.generate() requested-frequency preservation."""

from typing import Tuple
from unittest.mock import Mock

import pytest

from pslab.connection import ConnectionHandler
from pslab.instrument.waveform_generator import WaveformGenerator


def make_wavegen() -> Tuple[WaveformGenerator, Mock]:
    """Create a WaveformGenerator backed by a mocked ConnectionHandler."""
    device = Mock(spec=ConnectionHandler)
    return WaveformGenerator(device), device


def test_single_channel_preserves_requested_frequency_list():
    wavegen, _ = make_wavegen()
    requested = [1001]
    actual = wavegen.generate("SI1", requested)

    assert requested == [1001]
    assert len(actual) == 1
    assert actual[0] != 1001
    assert actual[0] == pytest.approx(1001, rel=0.01)


def test_two_channels_preserve_requested_frequency_list():
    wavegen, _ = make_wavegen()
    requested = [1001, 2003]
    actual = wavegen.generate(["SI1", "SI2"], requested)

    assert requested == [1001, 2003]
    assert len(actual) == 2
    assert actual != requested
    assert actual[0] == pytest.approx(1001, rel=0.01)
    assert actual[1] == pytest.approx(2003, rel=0.01)


def test_rejected_second_frequency_leaves_input_and_channel_state_unchanged():
    wavegen, device = make_wavegen()
    prior_si1 = wavegen._channels["SI1"].frequency
    requested = [1001, 0.05]

    with pytest.raises(ValueError):
        wavegen.generate(["SI1", "SI2"], requested)

    assert requested == [1001, 0.05]
    assert wavegen._channels["SI1"].frequency == prior_si1
    device.send_byte.assert_not_called()
    device.send_int.assert_not_called()


def test_scalar_and_list_requests_produce_identical_commands():
    wave_scalar, dev_scalar = make_wavegen()
    wave_list, dev_list = make_wavegen()

    actual_scalar = wave_scalar.generate("SI1", 1001)
    actual_list = wave_list.generate("SI1", [1001])

    assert actual_scalar == actual_list
    assert dev_scalar.mock_calls == dev_list.mock_calls
