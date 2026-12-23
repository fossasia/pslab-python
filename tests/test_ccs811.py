import pytest

from pslab.external.ccs811 import CCS811


def test_measure_reports_sensor_error(mocker):
    sensor = CCS811.__new__(CCS811)
    mocker.patch.object(
        sensor, "read", return_value=bytearray([0, 0, 0, 0, 1, 4, 0, 0])
    )

    with pytest.raises(RuntimeError, match="unsupported mode"):
        sensor.measure()
