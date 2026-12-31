"""Hardware-free unit tests for AnalogOutput and WaveformGenerator._load_table."""

import logging

import numpy as np

from pslab.instrument.analog import AnalogOutput
from pslab.instrument.waveform_generator import WaveformGenerator
import pslab.protocol as CP


def _reference_normalize(points: np.ndarray, norm: int) -> list:
    clipped = np.clip(points, -3.3, 3.3)
    x = (clipped - (-3.3)) / (3.3 - (-3.3)) * norm
    return np.int16(np.round(x)).tolist()


class _RecordingDevice:
    def __init__(self):
        self.bytes_sent = []
        self.ints_sent = []
        self.acks = 0

    def send_byte(self, val):
        self.bytes_sent.append(val)

    def send_int(self, val):
        self.ints_sent.append(val)

    def get_ack(self):
        self.acks += 1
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


def test_waveform_generator_load_table_protocol():
    dev = _RecordingDevice()
    wg = WaveformGenerator(device=dev)
    pts = 3.3 * np.sin(np.arange(0, 2 * np.pi, 2 * np.pi / 512))

    wg._load_table("SI1", pts, "sine")
    assert wg._channels["SI1"].wavetype == "sine"
    assert dev.bytes_sent[:2] == [CP.WAVEGEN, CP.LOAD_WAVEFORM1]
    assert dev.ints_sent == _reference_normalize(pts, 511)
    assert dev.bytes_sent[2:] == _reference_normalize(pts[::16], 63)
    assert dev.acks == 1

    dev2 = _RecordingDevice()
    wg2 = WaveformGenerator(device=dev2)
    wg2._load_table("SI2", pts, "custom")
    assert wg2._channels["SI2"].wavetype == "custom"
    assert dev2.bytes_sent[:2] == [CP.WAVEGEN, CP.LOAD_WAVEFORM2]
    assert dev2.acks == 1
