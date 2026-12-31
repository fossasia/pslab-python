"""Tests for PSL.multimeter.

Before running the tests, connect:
    PV1 -> 10K resistor -> VOL
    RES -> 10K resistor -> GND
    CAP -> 1 nF capacitor -> GND
"""

import pytest

from pslab.instrument.multimeter import Multimeter
from pslab.instrument.power_supply import PowerSupply
from pslab.connection import SerialHandler


RELTOL = 0.05


@pytest.fixture
def multi(handler: SerialHandler) -> Multimeter:
    return Multimeter(handler)


@pytest.fixture
def source(handler: SerialHandler):
    ps = PowerSupply()
    ps.pv1.voltage = 2.2


def test_measure_resistance(multi: Multimeter):
    assert multi.measure_resistance() == pytest.approx(1e4, rel=RELTOL)


def test_measure_voltage(multi: Multimeter, source):
    assert multi.measure_voltage("VOL") == pytest.approx(2.2, rel=RELTOL)


def test_voltmeter_autorange(multi: Multimeter):
    assert multi._voltmeter_autorange("CH1") <= 3.3


def test_calibrate_capacitance(multi: Multimeter):
    multi.calibrate_capacitance()
    # Need bigger tolerance because measurement will be 1 nF + actual stray
    # capacitance (ca 50 pF).
    assert multi._stray_capacitance == pytest.approx(1e-9, rel=3 * RELTOL)


def test_measure_capacitance(multi: Multimeter):
    assert multi.measure_capacitance() == pytest.approx(1e-9, rel=RELTOL)


def test_measure_rc_capacitance(multi: Multimeter):
    assert multi._measure_rc_capacitance() == pytest.approx(1e-9, rel=RELTOL)


def test_import_pslab_does_not_import_scipy():
    import os
    import subprocess
    import sys
    from pathlib import Path

    repo_root = str(Path(__file__).resolve().parents[1])
    env = os.environ.copy()
    env["PYTHONPATH"] = repo_root + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, pslab; assert 'scipy' not in sys.modules",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_measure_rc_capacitance_mocked(mocker):
    import numpy as np

    multi = Multimeter(mocker.MagicMock())
    # Simulate a 10 uF capacitor discharging through _RC_RESISTANCE (10 kOhm):
    # tau = R * C = 1e4 * 1e-5 = 0.1 s.
    target_capacitance = 1e-5
    tau = multi._RC_RESISTANCE * target_capacitance
    x_us = np.linspace(0, 2e5, 200)  # 0 to 0.2 s in microseconds
    v_init = 3.0
    # Include a flat charged plateau before CAP is set LOW (creates sharp negative
    # derivative at index 10 so cap_low detection selects the discharge start).
    y = np.where(x_us < 1e4, v_init, v_init * np.exp(-(x_us - 1e4) * 1e-6 / tau))

    mocker.patch.object(multi, "capture", return_value=(x_us.copy(),))
    mocker.patch.object(multi, "_set_cap")
    mocker.patch.object(multi, "fetch_data", return_value=(y,))

    measured = multi._measure_rc_capacitance()
    assert measured == pytest.approx(target_capacitance, rel=RELTOL)
