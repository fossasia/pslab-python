"""Hardware-independent tests for the HMC5883L sensor driver."""

from threading import Event, Lock, Thread, current_thread
from unittest.mock import Mock, call

import pytest

import pslab.protocol as CP
from pslab.bus import busio
from pslab.connection import ConnectionHandler
from pslab.external.HMC5883L import connect


@pytest.fixture
def bus():
    device = Mock(spec=ConnectionHandler)
    device.get_ack.return_value = 1
    i2c = busio.I2C(device)
    device.reset_mock()
    return i2c, device


def write_calls(address, register, value):
    calls = [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_START),
        call.send_byte(address << 1),
        call.get_ack(),
    ]
    for byte in (register, value):
        calls.extend(
            [
                call.send_byte(CP.I2C_HEADER),
                call.send_byte(CP.I2C_SEND),
                call.send_byte(byte),
                call.get_ack(),
            ]
        )
    return calls + [
        call.send_byte(CP.I2C_HEADER),
        call.send_byte(CP.I2C_STOP),
        call.get_ack(),
    ]


def test_initialization_writes_configuration_registers(bus):
    i2c, device = bus

    sensor = connect(i2c)

    assert sensor.ADDRESS == 0x1E
    assert device.mock_calls == (
        write_calls(0x1E, 0x00, 0x18)
        + write_calls(0x1E, 0x01, 0xE0)
        + write_calls(0x1E, 0x02, 0x00)
    )


def test_custom_address_is_used_for_register_writes(bus):
    i2c, device = bus

    sensor = connect(i2c, address=0x1D)

    assert sensor.ADDRESS == 0x1D
    assert device.mock_calls == (
        write_calls(0x1D, 0x00, 0x18)
        + write_calls(0x1D, 0x01, 0xE0)
        + write_calls(0x1D, 0x02, 0x00)
    )


@pytest.mark.parametrize(
    ("setter", "value", "register", "expected"),
    [
        ("setSamplesToAverage", 4, 0x00, 0x58),
        ("setDataOutputRate", 15, 0x00, 0x10),
        ("setGain", 2, 0x01, 0xC0),
    ],
)
def test_configuration_setters(bus, setter, value, register, expected):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()

    getattr(sensor, setter)(value)

    assert device.mock_calls == write_calls(0x1E, register, expected)


@pytest.mark.parametrize(
    ("raw_values", "expected"),
    [
        (
            bytes([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]),
            [1000 / 230.0, 300 / 230.0, -1000 / 230.0],
        ),
        (
            bytes([0x00, 0x00, 0x00, 0x01, 0xFF, 0xFF]),
            [0.0, -1 / 230.0, 1 / 230.0],
        ),
    ],
)
def test_get_raw_reads_and_scales_signed_axis_values(bus, raw_values, expected):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    # Return data only after the configuration-settling interval.
    device.get_byte.side_effect = bytes([0]) + raw_values

    assert sensor.getRaw() == pytest.approx(expected)

    assert call.send_byte(CP.I2C_RESTART) in device.mock_calls
    assert call.send_byte(CP.I2C_READ_MORE) in device.mock_calls
    assert call.send_byte(CP.I2C_READ_END) in device.mock_calls
    calls = device.mock_calls
    pointers = [
        calls[index + 1].args[0]
        for index, item in enumerate(calls[:-1])
        if item == call.send_byte(CP.I2C_SEND)
        and calls[index + 1].args
    ]
    assert pointers == [0x03]


@pytest.mark.parametrize("values", [bytearray(), bytearray([1, 2, 3])])
def test_get_raw_returns_false_for_incomplete_data(bus, monkeypatch, values):
    i2c, _ = bus
    sensor = connect(i2c)
    sensor._state.gain_sample_pending = False
    get_vals = Mock(side_effect=[bytearray([0]), values])
    monkeypatch.setattr(sensor, "getVals", get_vals)

    assert sensor.getRaw() is False
    assert get_vals.call_args_list == [
        call(sensor.STATUS, 1),
        call(0x03, 6),
    ]


def _make_stop_ack_fail(device):
    """Raise on the ACK immediately following the STOP command."""
    stop_pending = False

    def send_byte(value):
        nonlocal stop_pending
        if value == CP.I2C_STOP:
            stop_pending = True

    def get_ack():
        nonlocal stop_pending
        if stop_pending:
            stop_pending = False
            raise RuntimeError("STOP failed")
        return 1

    device.send_byte.side_effect = send_byte
    device.get_ack.side_effect = get_ack


def test_connection_get_byte_rejects_an_empty_response():
    class EmptyConnection(ConnectionHandler):
        def connect(self):
            pass

        def disconnect(self):
            pass

        def read(self, numbytes):
            return b""

        def write(self, data):
            return len(data)

    with pytest.raises(TimeoutError, match="one byte"):
        EmptyConnection().get_byte()


def test_i2c_missing_data_byte_is_not_treated_as_zero(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    sensor._state.gain_sample_pending = False
    device.get_byte.side_effect = [
        0,
        TimeoutError("data byte timed out"),
        TimeoutError("late data byte was lost"),
    ]

    with pytest.raises(TimeoutError, match="data byte timed out"):
        sensor.getRaw()

    read_more_index = device.mock_calls.index(call.send_byte(CP.I2C_READ_MORE))
    assert device.mock_calls[read_more_index + 1] == call.get_byte()
    assert device.mock_calls[read_more_index + 2] == call.get_byte()
    assert device.disconnect.called
    assert device.connect.called
    assert i2c._bus_state.pending_responses == []


def test_failed_start_attempts_stop_and_preserves_start_error(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    device.get_ack.side_effect = [
        TimeoutError("START ACK failed"),
        1,
        1,
    ]

    with pytest.raises(TimeoutError, match="START ACK failed"):
        sensor.getRaw()

    assert call.send_byte(CP.I2C_STOP) in device.mock_calls
    assert not i2c._running
    assert i2c._mode is None


@pytest.mark.parametrize("failure", ["read", "stop"])
def test_get_raw_recovers_bus_after_transaction_error(bus, failure):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    valid_data = bytes([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C])

    sensor._state.gain_sample_pending = False
    if failure == "read":
        device.get_byte.side_effect = [
            0,
            TimeoutError("read timed out"),
            TimeoutError("late data byte was lost"),
        ]
        expected_error = "read timed out"
    else:
        device.get_byte.side_effect = bytes([0]) + valid_data
        _make_stop_ack_fail(device)
        expected_error = "STOP failed"

    with pytest.raises((TimeoutError, RuntimeError), match=expected_error):
        sensor.getRaw()

    assert i2c._needs_reinit
    if failure == "stop":
        assert i2c._mode == 1
    else:
        assert i2c._mode is None

    device.reset_mock()
    device.send_byte.side_effect = None
    device.get_ack.side_effect = None
    device.get_ack.return_value = 1
    device.get_byte.side_effect = bytes([0]) + valid_data

    assert sensor.getRaw() == pytest.approx(
        [1000 / 230.0, 300 / 230.0, -1000 / 230.0]
    )
    assert device.mock_calls.count(call.send_byte(CP.I2C_PULLDOWN_SCL)) == 9
    assert device.mock_calls.count(call.send_byte(CP.I2C_CONFIG)) == 2
    assert device.send_int.call_args_list[:9] == [call(5)] * 9
    target_brg = i2c._get_i2c_brgval(i2c._bus_state.frequency)
    assert device.send_int.call_args_list[-2:] == [
        call(target_brg + 1),
        call(target_brg),
    ]


def test_late_stop_ack_is_drained_before_bus_recovery(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    sensor._state.gain_sample_pending = False
    stop_pending = False
    valid_data = bytes([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C])

    def send_byte(value):
        nonlocal stop_pending
        if value == CP.I2C_STOP:
            stop_pending = True

    def get_ack():
        nonlocal stop_pending
        if stop_pending:
            stop_pending = False
            raise TimeoutError("STOP response arrived late")
        return 1

    device.send_byte.side_effect = send_byte
    device.get_ack.side_effect = get_ack
    device.get_byte.side_effect = bytes([0]) + valid_data

    with pytest.raises(TimeoutError, match="STOP response arrived late"):
        sensor.getRaw()

    assert i2c._bus_state.pending_responses == ["ack"]

    device.send_byte.side_effect = None
    device.get_ack.side_effect = None
    device.get_ack.return_value = 1
    device.get_byte.side_effect = bytes([0]) + valid_data
    device.reset_mock()

    assert sensor.getRaw() == pytest.approx(
        [1000 / 230.0, 300 / 230.0, -1000 / 230.0]
    )
    assert i2c._bus_state.pending_responses == []
    assert device.mock_calls[0] == call.get_ack()
    assert device.mock_calls.count(call.send_byte(CP.I2C_PULLDOWN_SCL)) == 9


def test_failed_transport_reconnect_is_retried_before_response_drain(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    sensor._state.gain_sample_pending = False
    i2c._bus_state.pending_responses.append("ack")
    i2c._needs_reinit = True
    device.get_ack.side_effect = [OSError("serial response stream failed")] + [1] * 40
    device.connect.side_effect = [OSError("serial port temporarily unavailable"), None]

    with pytest.raises(OSError, match="temporarily unavailable"):
        sensor.getRaw()

    assert i2c._bus_state.transport_needs_connect
    assert i2c._bus_state.pending_responses == ["ack"]

    device.reset_mock()
    device.get_byte.side_effect = bytes([0]) + bytes(
        [0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]
    )

    assert sensor.getRaw() == pytest.approx(
        [1000 / 230.0, 300 / 230.0, -1000 / 230.0]
    )

    assert device.mock_calls[0] == call.connect()
    assert not i2c._bus_state.transport_needs_connect
    assert i2c._bus_state.pending_responses == []
    assert device.mock_calls.count(call.send_byte(CP.I2C_PULLDOWN_SCL)) == 9


def test_read_error_is_preserved_when_stop_cleanup_also_fails(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    sensor._state.gain_sample_pending = False
    device.get_byte.side_effect = [
        0,
        TimeoutError("measurement read failed"),
        TimeoutError("late data byte was lost"),
    ]
    _make_stop_ack_fail(device)

    with pytest.raises(TimeoutError, match="measurement read failed"):
        sensor.getRaw()

    assert i2c._needs_reinit


def test_failed_gain_write_is_reapplied_before_read(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()
    device.get_ack.side_effect = TimeoutError("gain ACK timed out")

    with pytest.raises(TimeoutError, match="gain ACK timed out"):
        sensor.setGain(2)

    assert sensor._state.gain_unknown
    device.reset_mock()
    device.get_ack.side_effect = None
    device.get_ack.return_value = 1
    device.get_byte.side_effect = bytes([0]) + bytes(
        [0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]
    )

    assert sensor.getRaw() == pytest.approx(
        [1000 / 330.0, 300 / 330.0, -1000 / 330.0]
    )
    gain_write = write_calls(0x1E, 0x01, 0xC0)
    calls = device.mock_calls
    assert any(
        calls[index : index + len(gain_write)] == gain_write
        for index in range(len(calls) - len(gain_write) + 1)
    )
    assert not sensor._state.gain_unknown


def test_sensor_wrappers_share_gain_state_for_same_bus_and_address(bus):
    i2c, device = bus
    first = connect(i2c)
    second = connect(i2c)

    first.setGain(2)

    assert first._gain_lock is second._gain_lock
    assert second.gainValue == first.gainValue
    device.reset_mock()
    device.get_byte.side_effect = bytes([0]) + bytes(
        [0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]
    )

    assert second.getRaw() == pytest.approx(
        [1000 / 330.0, 300 / 330.0, -1000 / 330.0]
    )


def test_get_raw_waits_for_gain_settling_interval(bus, monkeypatch):
    i2c, _ = bus
    sensor = connect(i2c)
    sensor.setGain(2)
    events = []
    reads = iter(
        [
            bytearray([0]),  # STATUS.LOCK is clear.
            bytearray([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]),
        ]
    )

    def record_read(address, count):
        events.append(("read", address, count))
        return next(reads)

    def record_sleep(delay):
        events.append(("sleep", delay))
        acquired = []

        def try_acquire_bus():
            locked = i2c._transaction_lock.acquire(blocking=False)
            acquired.append(locked)
            if locked:
                i2c._transaction_lock.release()

        contender = Thread(target=try_acquire_bus)
        contender.start()
        contender.join(timeout=1)
        assert not contender.is_alive()
        assert acquired == [True]

    get_vals = Mock(side_effect=record_read)
    monkeypatch.setattr(sensor, "getVals", get_vals)
    monkeypatch.setattr("pslab.external.HMC5883L.sleep", record_sleep)

    result = sensor.getRaw()

    assert result == pytest.approx(
        [1000 / 330.0, 300 / 330.0, -1000 / 330.0]
    )
    assert get_vals.call_args_list == [
        call(sensor.STATUS, 1),
        call(0x03, 6),
    ]
    assert events == [
        ("read", sensor.STATUS, 1),
        ("sleep", 3 / 75),
        ("read", 0x03, 6),
    ]
    assert events.index(("sleep", 3 / 75)) < events.index(("read", 0x03, 6))
    assert not sensor._state.gain_sample_pending


def test_get_raw_drains_locked_output_registers_before_settling(bus, monkeypatch):
    i2c, _ = bus
    sensor = connect(i2c)
    sensor.setGain(2)
    events = []
    reads = iter(
        [
            bytearray([sensor.STATUS_LOCK]),  # Partial read left LOCK set.
            bytearray(6),  # Drain all six output registers.
            bytearray([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]),
        ]
    )

    def record_read(address, count):
        events.append(("read", address, count))
        return next(reads)

    def record_sleep(delay):
        events.append(("sleep", delay))

    get_vals = Mock(side_effect=record_read)
    monkeypatch.setattr(sensor, "getVals", get_vals)
    monkeypatch.setattr("pslab.external.HMC5883L.sleep", record_sleep)

    assert sensor.getRaw() == pytest.approx(
        [1000 / 330.0, 300 / 330.0, -1000 / 330.0]
    )
    assert get_vals.call_args_list == [
        call(sensor.STATUS, 1),
        call(0x03, 6),
        call(0x03, 6),
    ]
    assert events == [
        ("read", sensor.STATUS, 1),
        ("read", 0x03, 6),
        ("sleep", 3 / 75),
        ("read", 0x03, 6),
    ]


def test_get_vals_zero_bytes_returns_without_starting_i2c_transfer(bus):
    i2c, device = bus
    sensor = connect(i2c)
    device.reset_mock()

    assert sensor.getVals(0x03, 0) == bytearray()
    assert device.mock_calls == []


def test_writeto_stop_false_can_be_finished_with_public_stop(bus):
    i2c, device = bus
    second_adapter = busio.I2C(device)
    device.reset_mock()

    i2c.writeto(0x1E, bytes([0x03]), stop=False)

    assert i2c._mode == 0
    lock_attempts = []

    def try_acquire_from_another_thread():
        acquired = second_adapter._transaction_lock.acquire(blocking=False)
        lock_attempts.append(acquired)
        if acquired:
            second_adapter._transaction_lock.release()

    contender = Thread(target=try_acquire_from_another_thread)
    contender.start()
    contender.join(timeout=1)
    assert not contender.is_alive()
    assert lock_attempts == [False]

    i2c.stop()

    assert not i2c._running
    assert i2c._mode is None
    contender = Thread(target=try_acquire_from_another_thread)
    contender.start()
    contender.join(timeout=1)
    assert not contender.is_alive()
    assert lock_attempts == [False, True]


def test_writeto_rejects_address_nack_without_sending_data(bus):
    i2c, device = bus
    device.get_ack.side_effect = [0x11, 1]

    with pytest.raises(OSError, match="write address"):
        i2c.writeto(0x1E, bytes([0x03, 0x01]))

    assert call.send_byte(CP.I2C_SEND) not in device.mock_calls
    assert call.send_byte(CP.I2C_STOP) in device.mock_calls
    assert not i2c._running
    assert i2c._mode is None


def test_keyboard_interrupt_during_repeated_start_marks_bus_for_recovery(bus):
    i2c, device = bus
    i2c._start(0x1E, 0)

    def interrupt_on_restart(value):
        if value == CP.I2C_RESTART:
            raise KeyboardInterrupt

    device.send_byte.side_effect = interrupt_on_restart
    with pytest.raises(KeyboardInterrupt):
        i2c._restart(0x1E, 1)

    assert i2c._needs_reinit
    device.send_byte.side_effect = None
    i2c._stop()


def test_try_lock_does_not_recursively_acquire_for_same_thread(bus):
    i2c, _ = bus

    assert i2c.try_lock()
    assert not i2c.try_lock()

    i2c.unlock()
    assert i2c.try_lock()
    i2c.unlock()


def test_interrupted_i2c_waiter_does_not_mark_bus_for_recovery(bus, monkeypatch):
    i2c, _ = bus
    i2c._needs_reinit = False
    monkeypatch.setattr(i2c, "_start", Mock(side_effect=KeyboardInterrupt))

    with pytest.raises(KeyboardInterrupt):
        i2c.readfrom_into(0x1E, bytearray(1))

    assert not i2c._needs_reinit


def test_keyboard_interrupt_during_i2c_write_releases_shared_lock(bus):
    i2c, device = bus
    second_adapter = busio.I2C(device)
    device.reset_mock()

    def interrupt_on_data(value):
        if value == CP.I2C_SEND:
            raise KeyboardInterrupt

    device.send_byte.side_effect = interrupt_on_data
    with pytest.raises(KeyboardInterrupt):
        i2c.writeto(0x1E, bytes([0x03]))

    lock_attempts = []

    def try_lock_from_another_thread():
        acquired = second_adapter._transaction_lock.acquire(blocking=False)
        lock_attempts.append(acquired)
        if acquired:
            second_adapter._transaction_lock.release()

    contender = Thread(target=try_lock_from_another_thread)
    contender.start()
    contender.join(timeout=1)

    assert not contender.is_alive()
    assert lock_attempts == [True]
    assert i2c._needs_reinit


def test_i2c_adapters_share_a_lock_for_the_same_connection(bus):
    i2c, device = bus
    second_adapter = busio.I2C(device)
    device.reset_mock()
    read_started = Event()
    release_read = Event()
    values = iter([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C])

    def read_byte():
        read_started.set()
        assert release_read.wait(timeout=2)
        return next(values)

    device.get_byte.side_effect = read_byte
    reader = Thread(
        target=lambda: i2c.writeto_then_readfrom(0x1E, bytes([0x03]), bytearray(6))
    )
    reader.start()
    assert read_started.wait(timeout=1)

    # A second adapter sharing the same connection cannot enter the bus while
    # the first adapter's combined write/read transaction is in progress.
    assert not second_adapter._transaction_lock.acquire(blocking=False)
    release_read.set()
    reader.join(timeout=2)

    assert not reader.is_alive()
    assert second_adapter._transaction_lock.acquire(blocking=False)
    second_adapter._transaction_lock.release()


def test_set_gain_waits_for_an_in_progress_read():
    class ObservableLock:
        """A real lock that reports when the gain thread encounters contention."""

        def __init__(self):
            self._lock = Lock()
            self.gain_contention_observed = Event()
            self.gain_was_blocked = None

        def __enter__(self):
            if current_thread().name == "gain-changer":
                acquired = self._lock.acquire(blocking=False)
                self.gain_was_blocked = not acquired
                self.gain_contention_observed.set()
                if acquired:
                    self._lock.release()

            self._lock.acquire()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self._lock.release()

    i2c = Mock(spec=busio.I2C)
    read_started = Event()
    release_read = Event()
    gain_write_started = Event()
    readings = []

    def read_transaction(address, register, buffer):
        read_started.set()
        assert release_read.wait(timeout=2)
        if register == sensor.STATUS:
            buffer[:] = bytes([0])
        else:
            buffer[:] = bytes([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C])

    i2c.writeto_then_readfrom.side_effect = read_transaction
    sensor = connect(i2c)
    sensor._gain_lock = ObservableLock()
    sensor._state.gain_sample_pending = False

    def record_write(address, buffer):
        if buffer[0] == sensor.CONFB:
            gain_write_started.set()

    i2c.writeto.side_effect = record_write

    reader = Thread(target=lambda: readings.append(sensor.getRaw()))
    reader.start()
    assert read_started.wait(timeout=1)

    changer = Thread(target=lambda: sensor.setGain(2), name="gain-changer")
    changer.start()
    contention_observed = sensor._gain_lock.gain_contention_observed.wait(timeout=1)
    gain_was_blocked = sensor._gain_lock.gain_was_blocked
    release_read.set()

    reader.join(timeout=1)
    changer.join(timeout=1)

    assert contention_observed
    assert gain_was_blocked
    assert not reader.is_alive()
    assert not changer.is_alive()
    assert readings == [
        pytest.approx([1000 / 230.0, 300 / 230.0, -1000 / 230.0])
    ]
    assert gain_write_started.is_set()
    assert sensor.gainValue == sensor.gain_choices.index(2)



@pytest.mark.parametrize(
    ("setter", "value", "cache_name", "unknown_name"),
    [
        ("setSamplesToAverage", 4, "samples_to_average", "configuration_unknown"),
        ("setDataOutputRate", 15, "data_output_rate", "configuration_unknown"),
        ("setGain", 2, "gain_value", "gain_unknown"),
    ],
)
def test_configuration_is_marked_unknown_before_cache_update(
    bus, setter, value, cache_name, unknown_name
):
    i2c, _ = bus
    sensor = connect(i2c)
    state = sensor._state

    class InterruptOnCacheUpdate:
        def __init__(self, wrapped):
            object.__setattr__(self, "_wrapped", wrapped)

        def __getattr__(self, name):
            return getattr(self._wrapped, name)

        def __setattr__(self, name, new_value):
            if name == cache_name:
                assert getattr(self._wrapped, unknown_name)
                raise KeyboardInterrupt
            setattr(self._wrapped, name, new_value)

    sensor._state = InterruptOnCacheUpdate(state)
    sensor._gain_lock = state.lock

    with pytest.raises(KeyboardInterrupt):
        getattr(sensor, setter)(value)

    assert getattr(state, unknown_name)


def test_rate_change_from_slow_to_fast_waits_for_old_conversion(bus, monkeypatch):
    i2c, _ = bus
    sensor = connect(i2c)
    sensor._state.gain_conversion_pending = False
    sensor.setDataOutputRate(0.75)
    sensor.setDataOutputRate(75)
    delays = []
    reads = iter(
        [
            bytearray([0]),
            bytearray([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]),
        ]
    )
    monkeypatch.setattr(sensor, "getVals", Mock(side_effect=lambda *_: next(reads)))
    monkeypatch.setattr(
        "pslab.external.HMC5883L.sleep", lambda delay: delays.append(delay)
    )

    assert sensor.getRaw() == pytest.approx(
        [1000 / 230.0, 300 / 230.0, -1000 / 230.0]
    )
    assert delays == pytest.approx([2 / 0.75])


def test_rate_change_during_wait_restarts_with_updated_generation(bus, monkeypatch):
    i2c, _ = bus
    sensor = connect(i2c)
    sensor._state.gain_conversion_pending = False
    sensor.setDataOutputRate(0.75)
    delays = []
    reads = iter(
        [
            bytearray([0]),
            bytearray([0]),
            bytearray([0x03, 0xE8, 0xFC, 0x18, 0x01, 0x2C]),
        ]
    )

    def record_sleep(delay):
        delays.append(delay)
        if len(delays) == 1:
            sensor.setDataOutputRate(75)

    monkeypatch.setattr(sensor, "getVals", Mock(side_effect=lambda *_: next(reads)))
    monkeypatch.setattr("pslab.external.HMC5883L.sleep", record_sleep)

    assert sensor.getRaw() == pytest.approx(
        [1000 / 230.0, 300 / 230.0, -1000 / 230.0]
    )
    assert delays == pytest.approx([2 / 0.75, 2 / 0.75])


def test_bulk_write_interrupt_resets_transport_and_marks_bus_for_recovery(bus):
    i2c, device = bus
    sent = []

    def interrupt_after_first_payload_byte(value):
        sent.append(value)
        if len(sent) == 5:
            raise KeyboardInterrupt

    device.send_byte.side_effect = interrupt_after_first_payload_byte

    with pytest.raises(KeyboardInterrupt):
        i2c._write_bulk(0x1E, bytearray([0x03, 0x01]))

    assert sent[-1] == 0x03
    assert device.disconnect.called
    assert device.connect.called
    assert i2c._needs_reinit
    assert not i2c._bus_state.transport_needs_connect


def test_bulk_read_short_response_resets_transport(bus):
    i2c, device = bus
    device.read.return_value = b"\x01"

    with pytest.raises(TimeoutError, match="bulk I2C read"):
        i2c._read_bulk(0x1E, 2)

    assert device.disconnect.called
    assert device.connect.called
    assert i2c._needs_reinit
    assert not i2c._bus_state.transport_needs_connect
