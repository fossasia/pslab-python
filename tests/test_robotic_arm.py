"""Test robotic arm timelines without a physical PSLab device."""

import csv
from unittest.mock import Mock

import pytest

from pslab.external.motor import RoboticArm, Servo
from pslab.instrument.waveform_generator import PWMGenerator


def make_arm(count):
    pwm = Mock(spec=PWMGenerator)
    servos = [Servo(f"SQ{i + 1}", pwm) for i in range(count)]
    return RoboticArm(servos), pwm


@pytest.mark.parametrize("count", [0, 1, 2, 3, 4])
def test_timeline_round_trip(tmp_path, count):
    arm, pwm = make_arm(count)
    first = list(range(10, 10 + count))
    last = list(range(30, 30 + count))
    timeline = [first.copy(), [None] * count, last.copy()]

    arm.export_timeline_to_csv(timeline, str(tmp_path))
    (path,) = tmp_path.glob("*.csv")
    with path.open(newline="") as stream:
        rows = list(csv.reader(stream))

    assert rows[0] == ["Timestep", "Servo1", "Servo2", "Servo3", "Servo4"]
    assert rows[1] == ["0"] + [str(angle) for angle in first] + ["null"] * (4 - count)
    assert rows[2] == ["1"] + ["null"] * 4
    assert rows[3] == ["2"] + [str(angle) for angle in last] + ["null"] * (4 - count)
    assert timeline == [first, [None] * count, last]
    imported = arm.import_timeline_from_csv(str(path))
    assert imported == timeline
    pwm.generate.assert_not_called()

    arm.run_schedule(imported, time_step=0)
    assert [servo.angle for servo in arm.servos] == last
    assert pwm.generate.call_count == 2 * count


@pytest.mark.parametrize("count", [1, 2, 3])
def test_import_legacy_short_rows(tmp_path, count):
    arm, _ = make_arm(count)
    path = tmp_path / "legacy.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Timestep", "Servo1", "Servo2", "Servo3", "Servo4"])
        writer.writerow([0] + ["null"] * count)
        writer.writerow([1] + [12] * count)

    assert arm.import_timeline_from_csv(str(path)) == [[None] * count, [12] * count]


@pytest.mark.parametrize("count", [1, 2, 3])
def test_import_rejects_angle_for_absent_servo(tmp_path, count):
    arm, pwm = make_arm(count)
    path = tmp_path / "extra.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Timestep", "Servo1", "Servo2", "Servo3", "Servo4"])
        writer.writerow([0] + [10] * (count + 1) + ["null"] * (3 - count))

    with pytest.raises(ValueError, match=f"Servo{count + 1}"):
        arm.import_timeline_from_csv(str(path))
    pwm.generate.assert_not_called()


@pytest.mark.parametrize("row", [[0, 10], [0, 10, ""], [0, 10, "bad"]])
def test_import_rejects_missing_or_invalid_connected_angle(tmp_path, row):
    arm, _ = make_arm(2)
    path = tmp_path / "invalid.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Timestep", "Servo1", "Servo2", "Servo3", "Servo4"])
        writer.writerow(row)

    with pytest.raises(ValueError):
        arm.import_timeline_from_csv(str(path))


@pytest.mark.parametrize("timeline", [[[10]], [[10, 20, 30]], [[10, 20], [30]]])
def test_export_rejects_wrong_row_length_before_writing(tmp_path, timeline):
    arm, pwm = make_arm(2)

    with pytest.raises(ValueError, match="every servo"):
        arm.export_timeline_to_csv(timeline, str(tmp_path))
    assert not list(tmp_path.iterdir())
    pwm.generate.assert_not_called()


def test_empty_timeline(tmp_path):
    arm, pwm = make_arm(2)
    arm.export_timeline_to_csv([], str(tmp_path))
    (path,) = tmp_path.glob("*.csv")

    assert arm.import_timeline_from_csv(str(path)) == []
    arm.run_schedule([], time_step=0)
    pwm.generate.assert_not_called()


def test_arm_rejects_more_than_four_servos():
    arm, _ = make_arm(4)
    with pytest.raises(ValueError, match="At most 4 servos"):
        RoboticArm(arm.servos + [arm.servos[0]])


@pytest.mark.parametrize("timeline", [[[10]], [[10, 20], [30]]])
def test_schedule_rejects_wrong_row_length_before_moving(timeline):
    arm, pwm = make_arm(2)
    with pytest.raises(ValueError):
        arm.run_schedule(timeline, time_step=0)
    pwm.generate.assert_not_called()


@pytest.mark.parametrize(
    "header",
    [
        [],
        ["Timestep"],
        ["Timestep", "Servo1"],
        ["Servo1", "Servo2"],
        ["Timestep", "Servo1", "Servo2", "Servo2"],
        ["Timestep", "Servo1", "Servo2", "Servo5"],
        ["Timestep", "Servo1", "Servo2", ""],
    ],
)
def test_import_rejects_invalid_header_without_data(tmp_path, header):
    arm, _ = make_arm(2)
    path = tmp_path / "invalid.csv"
    with path.open("w", newline="") as stream:
        if header:
            csv.writer(stream).writerow(header)

    with pytest.raises(ValueError, match="header"):
        arm.import_timeline_from_csv(str(path))


@pytest.mark.parametrize(
    "header, row",
    [
        (["Timestep", "Servo1", "Servo2"], [0, 10, 20, 30]),
        (
            ["Timestep", "Servo1", "Servo2", "Servo3", "Servo4"],
            [0, 10, 20, "null", "null", 90],
        ),
        (["Timestep", "Servo1", "Servo2", "Servo5"], [0, 10, 20, 90]),
        (["Timestep", "Servo1", "Servo2"], [0, 10, 20, ""]),
    ],
)
def test_import_rejects_surplus_angles(tmp_path, header, row):
    arm, pwm = make_arm(2)
    path = tmp_path / "surplus.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerow(row)

    with pytest.raises(ValueError, match="header|extra"):
        arm.import_timeline_from_csv(str(path))
    pwm.generate.assert_not_called()


@pytest.mark.parametrize("count", [0, 1, 2, 3, 4])
def test_import_accepts_short_header_and_reordered_columns(tmp_path, count):
    arm, _ = make_arm(count)
    path = tmp_path / "short.csv"
    header = [f"Servo{i + 1}" for i in reversed(range(count))] + ["Timestep"]
    angles = list(range(10, 10 + count))
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerow(list(reversed(angles)) + [0])

    assert arm.import_timeline_from_csv(str(path)) == [angles]
