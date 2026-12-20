"""Tests for the HMC5883L magnetometer's I2C communication."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, call

import pytest

from pslab import protocol as CP
from pslab.bus.busio import I2C
from pslab.connection import ConnectionHandler
from pslab.external.HMC5883L import HMC5883L


def test_configure():
    bus = Mock()
    sensor = HMC5883L(bus, address=0x1F)

    assert [call.args for call in bus.writeto.call_args_list] == [
        (0x1F, b"\x00\x18"),
        (0x1F, b"\x01\xe0"),
        (0x1F, b"\x02\x00"),
    ]

    sensor.setSamplesToAverage(8)
    bus.writeto.assert_called_with(0x1F, b"\x00\x78")
    sensor.setDataOutputRate(15)
    bus.writeto.assert_called_with(0x1F, b"\x00\x70")
    sensor.setGain(8)
    bus.writeto.assert_called_with(0x1F, b"\x01\x00")


@pytest.mark.parametrize(
    "data, expected",
    [
        (b"\x00\x00\x00\x01\xff\xff", [0, -1, 1]),
        (b"\x7f\xff\x80\x00\x00\x00", [32767, 0, -32768]),
    ],
)
def test_read_signed_measurements(data, expected):
    bus = Mock()
    sensor = HMC5883L(bus)

    def read(address, register, buffer):
        assert address == 0x1E
        assert register == b"\x03"
        assert len(buffer) == 6
        buffer[:] = data

    bus.writeto_then_readfrom.side_effect = read

    assert sensor.getRaw() == pytest.approx([value / 230 for value in expected])


def test_read_failure_propagates():
    bus = Mock()
    sensor = HMC5883L(bus)
    bus.writeto_then_readfrom.side_effect = OSError("I2C failure")

    with pytest.raises(OSError, match="I2C failure"):
        sensor.getRaw()


def test_read_failure_releases_real_bus():
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    bus = I2C(device)
    sensor = HMC5883L(bus)
    device.reset_mock()
    device.get_byte.side_effect = [TimeoutError("transient"), 0, 1, 0, 2, 0, 3]

    with pytest.raises(TimeoutError, match="transient"):
        sensor.getRaw()

    assert call(CP.I2C_STOP) in device.send_byte.call_args_list
    assert sensor.getRaw() == pytest.approx([1 / 230, 3 / 230, 2 / 230])


def test_cleanup_failure_preserves_original_error():
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    bus = I2C(device)
    sensor = HMC5883L(bus)

    def fail_read():
        device.get_ack.side_effect = OSError("failed stop")
        raise TimeoutError("failed read")

    device.get_byte.side_effect = fail_read
    with pytest.raises(TimeoutError, match="failed read"):
        sensor.getRaw()

    device.get_ack.side_effect = None
    device.get_byte.side_effect = [0, 1, 0, 2, 0, 3]
    assert sensor.getRaw() == pytest.approx([1 / 230, 3 / 230, 2 / 230])


def test_concurrent_reads_on_same_bus_are_serialized():
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    bus = I2C(device)
    sensor = HMC5883L(bus)
    first_read_started = Event()
    second_read_requested = Event()
    readings = iter([0, 1, 0, 2, 0, 3, 0, 4, 0, 5, 0, 6])

    def read_byte():
        if not first_read_started.is_set():
            first_read_started.set()
            assert second_read_requested.wait(timeout=5)
        return next(readings)

    def second_read():
        assert first_read_started.wait(timeout=5)
        second_read_requested.set()
        return sensor.getRaw()

    device.get_byte.side_effect = read_byte
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(sensor.getRaw)
        second = executor.submit(second_read)
        assert first.result(timeout=5) == pytest.approx([1 / 230, 3 / 230, 2 / 230])
        assert second.result(timeout=5) == pytest.approx([4 / 230, 6 / 230, 5 / 230])


@pytest.mark.parametrize(
    "method, invalid",
    [("setSamplesToAverage", 3), ("setDataOutputRate", 100), ("setGain", 0)],
)
def test_invalid_configuration_does_not_write(method, invalid):
    bus = Mock()
    sensor = HMC5883L(bus)
    bus.reset_mock()

    with pytest.raises(ValueError):
        getattr(sensor, method)(invalid)

    bus.writeto.assert_not_called()
