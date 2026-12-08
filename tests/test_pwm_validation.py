"""Hardware-independent unit tests for PWMGenerator configuration validation."""

from typing import Tuple
from unittest.mock import Mock

import pytest

from pslab.connection import ConnectionHandler
from pslab.instrument.waveform_generator import PWMGenerator


def make_pwm() -> Tuple[PWMGenerator, Mock]:
    """Create a PWMGenerator backed by a mocked ConnectionHandler."""
    device = Mock(spec=ConnectionHandler)
    return PWMGenerator(device), device


@pytest.mark.parametrize(
    "bad_phases",
    [
        [],
        [0.1],
        [0.1, 0.2, 0.3],
    ],
)
def test_generate_rejects_mismatched_phase_list_without_side_effects(bad_phases):
    pwm, device = make_pwm()
    pwm.generate(["SQ1", "SQ2"], 1000, [0.5, 0.4], [0.0, 0.25])
    device.reset_mock()
    prior_freq = pwm.frequency

    with pytest.raises(ValueError, match="Dimension mismatch."):
        pwm.generate(["SQ1", "SQ2"], 2500, [0.6, 0.7], bad_phases)

    assert pwm.frequency == prior_freq
    assert pwm._channels["SQ1"].duty_cycle == pytest.approx(0.5)
    assert pwm._channels["SQ2"].duty_cycle == pytest.approx(0.4)
    assert pwm._channels["SQ1"].phase == pytest.approx(0.0)
    assert pwm._channels["SQ2"].phase == pytest.approx(0.25)
    device.send_byte.assert_not_called()
    device.send_int.assert_not_called()


def test_generate_rejects_empty_phase_list_for_single_channel():
    pwm, device = make_pwm()
    with pytest.raises(ValueError, match="Dimension mismatch."):
        pwm.generate("SQ1", 1000, 0.5, [])

    assert pwm.frequency == 0
    device.send_byte.assert_not_called()


def test_generate_rejects_mismatched_duty_list_before_updating_frequency():
    pwm, device = make_pwm()
    pwm.generate("SQ1", 1000, 0.5)
    device.reset_mock()
    prior_freq = pwm.frequency

    with pytest.raises(ValueError, match="Dimension mismatch."):
        pwm.generate(["SQ1", "SQ2"], 4000, [0.5], 0.1)

    assert pwm.frequency == prior_freq
    device.send_byte.assert_not_called()


def test_generate_preserves_valid_phase_list_and_scalar_incremental_phases():
    pwm, device = make_pwm()
    pwm.generate(["SQ1", "SQ2"], 1000, [0.25, 0.75], [0.1, 0.6])
    assert pwm._channels["SQ1"].phase == pytest.approx(0.1)
    assert pwm._channels["SQ2"].phase == pytest.approx(0.6)
    device.get_ack.assert_called()

    pwm.generate(["SQ1", "SQ2", "SQ3"], 1000, 0.5, 0.1)
    assert pwm._channels["SQ1"].phase == pytest.approx(0.0)
    assert pwm._channels["SQ2"].phase == pytest.approx(0.1)
    assert pwm._channels["SQ3"].phase == pytest.approx(0.2)
