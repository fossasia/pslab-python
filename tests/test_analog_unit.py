"""Hardware-free unit tests for AnalogOutput and WaveformGenerator._load_table."""

import logging
import threading

import numpy as np
import pytest

from pslab.instrument.analog import AnalogOutput
from pslab.instrument.waveform_generator import WaveformGenerator
import pslab.protocol as CP


def _reference_normalize(points: np.ndarray, norm: int) -> list:
    clipped = np.clip(points, -3.3, 3.3)
    x = (clipped - (-3.3)) / (3.3 - (-3.3)) * norm
    return np.int16(np.round(x)).tolist()


class _RecordingDevice:
    def __init__(self):
        self.events = []

    def send_byte(self, val):
        self.events.append(("byte", val))

    def send_int(self, val):
        self.events.append(("int", val))

    def get_ack(self):
        self.events.append(("ack",))
        return 1


def test_analog_output_waveform_tables_equivalence():
    ao = AnalogOutput("SI1")

    x_sine = np.arange(0, 2 * np.pi, 2 * np.pi / 512)
    sine = 3.3 * np.sin(x_sine)

    x_tria = np.arange(0, 4, 4 / 512)
    tria = 3.3 * (np.abs(x_tria % 4 - 2) - 1)

    rng = np.random.default_rng(42)
    custom = rng.uniform(-5.0, 5.0, size=512)
    constant = np.full(512, 1.25)
    boundary = np.linspace(-3.3, 3.3, 512)

    for pts in (sine, tria, custom, constant, boundary, sine.tolist()):
        pts_arr = np.asarray(pts)
        ao.waveform_table = pts
        highres = ao.waveform_table
        lowres = ao.lowres_waveform_table

        assert isinstance(highres, list)
        assert isinstance(lowres, list)
        assert len(highres) == 512
        assert len(lowres) == 32
        assert highres == _reference_normalize(pts_arr, 511)
        assert lowres == _reference_normalize(np.clip(pts_arr, -3.3, 3.3)[::16], 63)


def test_analog_output_saturation_warning(caplog):
    ao = AnalogOutput("SI1")
    pts = np.linspace(-4.0, 4.0, 512)
    with caplog.at_level(logging.WARNING):
        ao.waveform_table = pts
    assert "Analog output SI1 saturated." in caplog.text


def test_analog_output_boolean_list():
    dev = _RecordingDevice()
    wg = WaveformGenerator(device=dev)
    pts = [False, True] * 256

    wg.load_table("SI1", pts)
    pts_arr = np.asarray(pts, dtype=np.int16)
    expected = (
        [("byte", CP.WAVEGEN), ("byte", CP.LOAD_WAVEFORM1)]
        + [("int", v) for v in _reference_normalize(pts_arr, 511)]
        + [("byte", v) for v in _reference_normalize(pts_arr[::16], 63)]
        + [("ack",)]
    )
    assert dev.events == expected


@pytest.mark.parametrize("bad_points", [1.0, np.array(1.0), np.zeros((2, 256))])
def test_analog_output_rejects_non_1d(bad_points):
    ao = AnalogOutput("SI1")
    with pytest.raises(ValueError, match="1-dimensional"):
        ao.waveform_table = bad_points


def test_analog_output_large_int64_span_saturation_warning(caplog):
    ao = AnalogOutput("SI1")
    pts = [-(2**62)] + [0] * 510 + [2**62]
    with caplog.at_level(logging.WARNING):
        ao.waveform_table = pts
    assert "Analog output SI1 saturated." in caplog.text


def test_analog_output_nan_with_out_of_range_saturation_warning(caplog):
    ao = AnalogOutput("SI1")
    pts = [np.nan, -4.0, 4.0] + [0.0] * 509
    with caplog.at_level(logging.WARNING):
        ao.waveform_table = pts
    assert "Analog output SI1 saturated." in caplog.text


def test_waveform_generator_load_table_protocol():
    dev = _RecordingDevice()
    wg = WaveformGenerator(device=dev)
    pts = 3.3 * np.sin(np.arange(0, 2 * np.pi, 2 * np.pi / 512))

    wg._load_table("SI1", pts, "sine")
    assert wg._channels["SI1"].wavetype == "sine"
    expected_si1 = (
        [("byte", CP.WAVEGEN), ("byte", CP.LOAD_WAVEFORM1)]
        + [("int", v) for v in _reference_normalize(pts, 511)]
        + [("byte", v) for v in _reference_normalize(pts[::16], 63)]
        + [("ack",)]
    )
    assert dev.events == expected_si1

    dev2 = _RecordingDevice()
    wg2 = WaveformGenerator(device=dev2)
    wg2._load_table("SI2", pts, "custom")
    assert wg2._channels["SI2"].wavetype == "custom"
    expected_si2 = (
        [("byte", CP.WAVEGEN), ("byte", CP.LOAD_WAVEFORM2)]
        + [("int", v) for v in _reference_normalize(pts, 511)]
        + [("byte", v) for v in _reference_normalize(pts[::16], 63)]
        + [("ack",)]
    )
    assert dev2.events == expected_si2


def test_waveform_generator_concurrent_load_table_serialized():
    dev = _RecordingDevice()
    wg1 = WaveformGenerator(device=dev)
    wg2 = WaveformGenerator(device=dev)
    pts1 = np.full(512, -3.3)
    pts2 = np.full(512, 3.3)

    expected_si1 = (
        [("byte", CP.WAVEGEN), ("byte", CP.LOAD_WAVEFORM1)]
        + [("int", v) for v in _reference_normalize(pts1, 511)]
        + [("byte", v) for v in _reference_normalize(pts1[::16], 63)]
        + [("ack",)]
    )
    expected_si2 = (
        [("byte", CP.WAVEGEN), ("byte", CP.LOAD_WAVEFORM2)]
        + [("int", v) for v in _reference_normalize(pts2, 511)]
        + [("byte", v) for v in _reference_normalize(pts2[::16], 63)]
        + [("ack",)]
    )

    barrier = threading.Barrier(2)
    errors = []

    def upload(wg, channel, pts):
        try:
            barrier.wait()
            wg.load_table(channel, pts)
        except Exception as exc:  # pragma: no cover - surfaced by assertion
            errors.append(exc)

    t1 = threading.Thread(target=upload, args=(wg1, "SI1", pts1))
    t2 = threading.Thread(target=upload, args=(wg2, "SI2", pts2))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors
    assert dev.events in (expected_si1 + expected_si2, expected_si2 + expected_si1)
