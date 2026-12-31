"""Tests for pslab.bus.uart.

The PSLab's logic analyzer is used to verify the function of the UART bus. Before
running the tests, connect:
    TxD2->LA1 | PGD2 -> LA1 (for v5)
    RxD2->SQ1 | PGC2 -> SQ1 (for v5)
"""

from collections import deque

import pytest

from pslab.bus import busio
from pslab.bus.busio import UART as BusioUART
from pslab.bus.uart import UART
from pslab.instrument.logic_analyzer import LogicAnalyzer
from pslab.instrument.waveform_generator import PWMGenerator
from pslab.connection import SerialHandler

WRITE_DATA = 0x55
TXD2 = "LA1"
RXD2 = "SQ1"
PWM_FERQUENCY = UART._baudrate // 2
MICROSECONDS = 1e-6
RELTOL = 0.05
# Number of expected logic level changes.
TXD_START = 1
TXD_WRITE_DATA = 8  # if LSB is 1
TXD_STOP = 1  # if data MSB is 0


@pytest.fixture
def uart(handler: SerialHandler) -> UART:
    return UART(device=handler)


@pytest.fixture
def la(handler: SerialHandler) -> LogicAnalyzer:
    return LogicAnalyzer(handler)


@pytest.fixture
def pwm(handler: SerialHandler) -> None:
    pwm = PWMGenerator(handler)
    pwm.generate(RXD2, PWM_FERQUENCY, 0.5)


def test_configure(la: LogicAnalyzer, uart: UART):
    baudrate = 1000000
    uart.configure(baudrate)
    la.capture(1, block=False)
    uart.write_byte(WRITE_DATA)
    la.stop()
    (txd2,) = la.fetch_data()
    start_to_stop = 9
    period = (txd2[-1] - txd2[0]) / start_to_stop

    assert (period * MICROSECONDS) ** -1 == pytest.approx(baudrate, rel=RELTOL)


def test_write_byte(la: LogicAnalyzer, uart: UART):
    la.capture(1, block=False)
    uart.write_byte(WRITE_DATA)
    la.stop()
    (txd2,) = la.fetch_data()

    assert len(txd2) == (TXD_START + TXD_WRITE_DATA + TXD_STOP)


def test_write_int(la: LogicAnalyzer, uart: UART):
    la.capture(1, block=False)
    uart.write_int((WRITE_DATA << 8) | WRITE_DATA)
    la.stop()
    (txd2,) = la.fetch_data()

    assert len(txd2) == 2 * (TXD_START + TXD_WRITE_DATA + TXD_STOP)


def test_read_byte(pwm: PWMGenerator, uart: UART):
    value = uart.read_byte()

    assert value in (0x55, 0xAA)


def test_read_int(pwm: PWMGenerator, uart: UART):
    value = uart.read_int()

    assert value in (0x5555, 0x55AA, 0xAA55, 0xAAAA)


class _FakeUARTDevice:
    """In-memory byte buffer backing a mocked busio.UART without hardware."""

    def __init__(self, initial: bytes = b""):
        self.buf = deque(initial)

    def read_status(self) -> int:
        return 1 if self.buf else 0

    def read_byte(self) -> int:
        return self.buf.popleft()


def _make_mock_busio_uart(initial: bytes = b"", timeout: float = 0.02) -> BusioUART:
    uart = BusioUART.__new__(BusioUART)
    uart._timeout = timeout
    fake = _FakeUARTDevice(initial)
    uart._read_uart_status = fake.read_status
    uart._read_byte = fake.read_byte
    return uart


def test_busio_uart_read_and_readline_buffered_and_timeout(monkeypatch):
    sleep_calls = []
    real_sleep = busio.time.sleep

    def fake_sleep(seconds):
        sleep_calls.append(seconds)
        real_sleep(seconds)

    monkeypatch.setattr(busio.time, "sleep", fake_sleep)

    uart = _make_mock_busio_uart(b"hello\nworld\n12345", timeout=0.02)

    assert uart.read(0) is None
    assert uart.readline() == b"hello"
    assert uart.readline() == b"world"
    assert uart.read(3) == b"123"
    assert sleep_calls == []

    assert uart.read() == b"45"
    assert sleep_calls

    sleep_calls.clear()
    assert uart.read() is None
    assert sleep_calls

    sleep_calls.clear()
    assert uart.readline() is None
    assert sleep_calls


def test_busio_uart_readline_respects_max_line_bytes(monkeypatch):
    monkeypatch.setattr(busio, "_MAX_LINE_BYTES", 16)
    sleep_calls = []
    monkeypatch.setattr(busio.time, "sleep", sleep_calls.append)

    uart = _make_mock_busio_uart(b"a" * 32, timeout=0.02)

    assert uart.readline() == b"a" * 16
    assert uart.readline() == b"a" * 16
    assert sleep_calls == []
