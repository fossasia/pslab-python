"""Unit tests for the HMC5883L sensor driver."""

import pytest

from pslab.bus import I2CSlave
from pslab.external.HMC5883L import HMC5883L


@pytest.fixture
def sensor(monkeypatch):
    def fake_init(self, address, device=None):
        self.address = address
        self.writes = []
        self.read_data = bytearray()

    def fake_write(self, data, register_address=0):
        self.writes.append((bytearray(data), register_address))

    def fake_read(self, bytes_to_read, register_address=0):
        assert bytes_to_read == len(self.read_data)
        assert register_address == 0x03
        return self.read_data

    monkeypatch.setattr(I2CSlave, "__init__", fake_init)
    monkeypatch.setattr(I2CSlave, "write", fake_write)
    monkeypatch.setattr(I2CSlave, "read", fake_read)
    return HMC5883L()


def test_initialization_uses_i2c_slave_api(sensor):
    assert sensor.address == 0x1E
    assert sensor.writes == [
        (bytearray([0x18]), HMC5883L.CONFA),
        (bytearray([0xE0]), HMC5883L.CONFB),
        (bytearray([0x00]), HMC5883L.MODE),
    ]


def test_custom_address_is_passed_to_i2c_slave(monkeypatch):
    addresses = []

    def fake_init(self, address, device=None):
        addresses.append(address)

    monkeypatch.setattr(I2CSlave, "__init__", fake_init)
    monkeypatch.setattr(I2CSlave, "write", lambda *args, **kwargs: None)

    HMC5883L(address=0x1D)

    assert addresses == [0x1D]


@pytest.mark.parametrize(
    ("setter", "value", "register", "expected"),
    [
        ("setSamplesToAverage", 4, HMC5883L.CONFA, 0x58),
        ("setDataOutputRate", 15, HMC5883L.CONFA, 0x10),
        ("setGain", 2, HMC5883L.CONFB, 0xC0),
    ],
)
def test_configuration_setters(sensor, setter, value, register, expected):
    getattr(sensor, setter)(value)

    assert sensor.writes[-1] == (bytearray([expected]), register)


def test_get_raw_converts_signed_axis_values(sensor):
    sensor.read_data = bytearray([0x03, 0xE8, 0xFC, 0x18, 0x00, 0x00])

    assert sensor.getRaw() == pytest.approx(
        [1000 / 230.0, -1000 / 230.0, 0.0]
    )


@pytest.mark.parametrize("values", [bytearray(), bytearray([1, 2, 3])])
def test_get_raw_returns_false_for_incomplete_data(sensor, values):
    sensor.read_data = values

    assert sensor.getRaw() is False
