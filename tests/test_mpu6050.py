"""Hardware-free unit tests for the MPU6050 external sensor driver."""

import struct

import pytest

import pslab.protocol as CP
from pslab.bus.busio import I2C as BusioI2C
from pslab.bus.i2c import I2CSlave
from pslab.external.MPU6050 import MPU6050, connect


def _as_byte(value: int | bytes | bytearray) -> int:
    return value[0] if isinstance(value, (bytes, bytearray)) else int(value)


def _pack_words(*values: int) -> bytearray:
    """Pack signed 16-bit big-endian MPU6050 register words."""
    return bytearray(struct.pack(f">{len(values)}h", *values))


class FakeI2CConnection:
    """Minimal PSLab connection fake implementing the I2C wire protocol."""

    def __init__(self, registers: dict[int, int] | None = None):
        self.registers: dict[int, int] = dict(registers or {})
        self.writes: list[tuple[int, int, int]] = []
        self.reads: list[tuple[int, int, int]] = []
        self._tx: list[int] = []
        self._active_addr: int | None = None
        self._active_reg: int | None = None
        self._active_read_count = 0

    def send_byte(self, value: int | bytes | bytearray) -> None:
        self._tx.append(_as_byte(value))
        # I2C_SEND_BURST has no handshake ack on the wire.
        if len(self._tx) == 3 and self._tx[1] == _as_byte(CP.I2C_SEND_BURST):
            if self._active_reg is None:
                self._active_reg = self._tx[2]
            self._tx.clear()

    def send_int(self, value: int) -> None:
        self._tx.append(int(value))

    def read(self, length: int) -> bytes:
        cmd = self._tx[1]
        if cmd == _as_byte(CP.I2C_READ_BULK):
            addr, reg, count = self._tx[2], self._tx[3], self._tx[4]
            self.reads.append((addr, reg, count))
            return bytes(self.registers.get(reg + i, 0) for i in range(length))
        raise AssertionError(f"Unexpected read() for command {self._tx!r}")

    def get_byte(self) -> int:
        cmd = self._tx[1]
        if cmd in (_as_byte(CP.I2C_READ_MORE), _as_byte(CP.I2C_READ_END)):
            reg = self._active_reg + self._active_read_count
            self._active_read_count += 1
            if cmd == _as_byte(CP.I2C_READ_END) and self._active_addr is not None:
                self.reads.append(
                    (self._active_addr, self._active_reg, self._active_read_count)
                )
            return self.registers.get(reg, 0)
        raise AssertionError(f"Unexpected get_byte() for command {self._tx!r}")

    def get_ack(self) -> int:
        cmd = self._tx[1]
        if cmd == _as_byte(CP.I2C_WRITE_BULK):
            addr = self._tx[2]
            length = self._tx[3]
            payload = self._tx[4 : 4 + length]
            assert len(payload) == length
            reg = payload[0]
            for offset, val in enumerate(payload[1:]):
                self.registers[reg + offset] = val
                self.writes.append((addr, reg + offset, val))
        elif cmd == _as_byte(CP.I2C_START):
            self._active_addr = self._tx[2] >> 1
            self._active_reg = None
            self._active_read_count = 0
        elif cmd == _as_byte(CP.I2C_RESTART):
            self._active_addr = self._tx[2] >> 1
        self._tx.clear()
        return 0


class LegacyI2C:
    """Minimal fake implementing the removed writeBulk/readBulk API."""

    def __init__(self, registers: dict[int, int] | None = None):
        self.registers: dict[int, int] = dict(registers or {})
        self.writes: list[tuple[int, list[int]]] = []
        self.reads: list[tuple[int, int, int]] = []

    def writeBulk(self, address: int, data: list[int]) -> None:
        self.writes.append((address, list(data)))
        reg = data[0]
        for offset, val in enumerate(data[1:]):
            self.registers[reg + offset] = val

    def readBulk(self, address: int, register: int, count: int) -> list[int]:
        self.reads.append((address, register, count))
        return [self.registers.get(register + i, 0) for i in range(count)]


def _sensor_registers(words: tuple[int, ...], base: int = 0x3B) -> dict[int, int]:
    payload = _pack_words(*words)
    return {base + offset: val for offset, val in enumerate(payload)}


def test_busio_i2c_init_writes_config_and_power_up():
    conn = FakeI2CConnection()
    bus = BusioI2C(device=conn)
    sensor = connect(bus)

    assert isinstance(sensor, MPU6050)
    assert conn.writes == [
        (0x68, 0x1B, 0x18),  # 2000 deg/s full scale.
        (0x68, 0x1C, 0x18),  # 16g full scale.
        (0x68, 0x6B, 0x00),  # Wake from sleep.
    ]


def test_busio_i2c_reads_and_signed_16bit_decoding():
    words = (2048, -2048, -32768, -340, 164, -1, 0)
    conn = FakeI2CConnection(_sensor_registers(words))
    sensor = connect(BusioI2C(device=conn))

    raw = sensor.getRaw()
    assert raw == pytest.approx(
        [
            2048 / 2048.0,
            -2048 / 2048.0,
            -32768 / 2048.0,
            -340 / 340.0 + 36.53,
            164 / 16.4,
            -1 / 16.4,
            0.0,
        ]
    )
    assert conn.reads[-1] == (0x68, 0x3B, 14)

    accel = sensor.getAccel()
    assert accel == pytest.approx([2048 / 65535.0, -2048 / 65535.0, -32768 / 65535.0])
    assert conn.reads[-1] == (0x68, 0x3B, 6)

    temp = sensor.getTemp()
    assert temp == pytest.approx(-340 / 65535.0)
    assert conn.reads[-1] == (0x68, 0x41, 2)

    gyro = sensor.getGyro()
    assert gyro == pytest.approx([164 / 65535.0, -1 / 65535.0, 0.0])
    assert conn.reads[-1] == (0x68, 0x43, 6)


def test_i2c_slave_compatibility():
    words = (1024, 0, -1024, 0, 0, 0, 32767)
    conn = FakeI2CConnection(_sensor_registers(words))
    slave = I2CSlave(0x68, device=conn)
    sensor = connect(slave)

    assert conn.writes == [
        (0x68, 0x1B, 0x18),
        (0x68, 0x1C, 0x18),
        (0x68, 0x6B, 0x00),
    ]
    raw = sensor.getRaw()
    assert raw[0] == pytest.approx(0.5)
    assert raw[2] == pytest.approx(-0.5)
    assert raw[6] == pytest.approx(32767 / 16.4)
    assert conn.reads[-1] == (0x68, 0x3B, 14)


def test_legacy_bulk_api_compatibility():
    words = (4096, -4096, 0, 340, 16, -16, 0)
    legacy = LegacyI2C(_sensor_registers(words))
    sensor = connect(legacy)

    assert legacy.writes == [
        (0x68, [0x1B, 0x18]),
        (0x68, [0x1C, 0x18]),
        (0x68, [0x6B, 0x00]),
    ]
    assert sensor.getTemp() == pytest.approx(340 / 65535.0)
    assert legacy.reads[-1] == (0x68, 0x41, 2)


def test_get_raw_returns_false_on_short_or_empty_read():
    class ShortReadI2C:
        def writeto(self, address, data):
            pass

        def writeto_then_readfrom(self, address, buffer_out, buffer_in):
            pass

    sensor = connect(ShortReadI2C())
    sensor.getVals = lambda addr, numbytes: bytearray()
    assert sensor.getRaw() is False

    sensor.getVals = lambda addr, numbytes: bytearray(13)
    assert sensor.getRaw() is False


def test_kalman_filter_uses_independent_channel_lists(monkeypatch):
    sensor = connect(LegacyI2C(_sensor_registers((2048, 0, 0, 0, 0, 0, 0))))
    index = {"n": 0}

    def fake_get_raw():
        n = index["n"]
        index["n"] += 1
        return [0.0, float(n % 2), 0.0, 0.0, 0.0, 0.0, 0.0]

    monkeypatch.setattr(sensor, "getRaw", fake_get_raw)
    sensor.KalmanFilter(10.0)

    assert sensor.K[0].estimated_measurement_variance == pytest.approx(0.0)
    assert sensor.K[1].estimated_measurement_variance == pytest.approx(0.25)

    monkeypatch.undo()
    filtered = sensor.getRaw()
    assert len(filtered) == 7
    assert all(isinstance(val, float) for val in filtered)

    sensor.KalmanFilter(0)
    assert sensor.K is None


def test_i2c_slave_address_handling():
    conn = FakeI2CConnection()
    sensor = connect(I2CSlave(0x69, device=conn))
    assert sensor.ADDRESS == 0x69
    assert conn.writes[0][0] == 0x69

    with pytest.raises(ValueError, match="does not match"):
        connect(I2CSlave(0x68, device=FakeI2CConnection()), address=0x69)


def test_failed_range_write_preserves_previous_scale():
    legacy = LegacyI2C()
    sensor = connect(legacy)
    assert sensor.GR == 3
    assert sensor.AR == 3

    def fail_write(*_args, **_kwargs):
        raise OSError("bus error")

    legacy.writeBulk = fail_write

    with pytest.raises(OSError):
        sensor.setGyroRange(250)
    assert sensor.GR == 3

    with pytest.raises(OSError):
        sensor.setAccelRange(2)
    assert sensor.AR == 3
