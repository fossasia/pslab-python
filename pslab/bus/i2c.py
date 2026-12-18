"""Control the PSLab's I2C bus and devices connected on the bus.

Examples
--------
Set I2C bus speed to 400 kbit/s:

>>> from pslab.bus.i2c import I2CMaster, I2CSlave
>>> bus = I2CMaster()
>>> bus.configure(frequency=4e5)

Scan for connected devices:

>>> bus.scan()
[96, 104]

Connect to the PSLab's built-in DS1307 RTC:

>>> rtc = I2CSlave(address=104)
"""

import logging
from threading import Lock, RLock, get_ident
from typing import List

import pslab.protocol as CP
from pslab.connection import ConnectionHandler, autoconnect
from pslab.external.sensorlist import sensors

__all__ = (
    "I2CMaster",
    "I2CSlave",
)
logger = logging.getLogger(__name__)
_BUS_STATE_INIT_LOCK = Lock()


class _I2CBusState:
    """State shared by all I2C wrappers using the same connection."""

    def __init__(self):
        self.lock = RLock()
        self.running = False
        self.mode = None
        self.needs_reinit = False
        self.frequency = 125e3
        self.owner = None
        self.pending_responses = []
        self.transport_needs_connect = False


class _I2CPrimitive:
    """I2C primitive commands.

    Handles all the I2C subcommands coded in pslab-firmware.

    Parameters
    ----------
    device : :class:`SerialHandler`, optional
        Serial connection to PSLab device. If not provided, a new one will be
        created.
    """

    _MIN_BRGVAL = 2
    _MAX_BRGVAL = 511

    # Specs say typical delay is 110 ns to 130 ns; 150 ns from testing.
    _SCL_DELAY = 150e-9

    _ACK = 0
    _READ = 1
    _WRITE = 0

    def __init__(self, device: ConnectionHandler | None = None):
        self._device = device if device is not None else autoconnect()
        with _BUS_STATE_INIT_LOCK:
            state = getattr(self._device, "_pslab_i2c_bus_state", None)
            if state is None:
                state = _I2CBusState()
                setattr(self._device, "_pslab_i2c_bus_state", state)
        self._bus_state = state
        self._transaction_lock = state.lock

    @property
    def _running(self):
        return self._bus_state.running

    @_running.setter
    def _running(self, value):
        self._bus_state.running = value

    @property
    def _mode(self):
        return self._bus_state.mode

    @_mode.setter
    def _mode(self, value):
        self._bus_state.mode = value

    @property
    def _needs_reinit(self):
        return self._bus_state.needs_reinit

    @_needs_reinit.setter
    def _needs_reinit(self, value):
        self._bus_state.needs_reinit = value

    def _init(self):
        """Initialize the I2C controller."""
        with self._transaction_lock:
            self._drain_pending_responses()
            self._device.send_byte(CP.I2C_HEADER)
            self._device.send_byte(CP.I2C_INIT)
            self._get_ack()

    def _configure(self, frequency: float):
        """Configure bus frequency.

        Parameters
        ----------
        frequency : float
            Frequency of SCL in Hz.

        Raises
        ------
        ValueError
            If given frequency is not supported by PSLab board.
        """
        brgval = self._get_i2c_brgval(frequency)

        if self._MIN_BRGVAL <= brgval <= self._MAX_BRGVAL:
            with self._transaction_lock:
                self._drain_pending_responses()
                self._device.send_byte(CP.I2C_HEADER)
                self._device.send_byte(CP.I2C_CONFIG)
                self._device.send_int(brgval)
                self._get_ack()
                self._bus_state.frequency = frequency
        else:
            min_frequency = self._get_i2c_frequency(self._MAX_BRGVAL)
            max_frequency = self._get_i2c_frequency(self._MIN_BRGVAL)
            e = f"Frequency must be between {min_frequency} and {max_frequency} Hz."
            raise ValueError(e)

    def _get_ack(self):
        """Read an ACK and remember a response if the read is interrupted."""
        try:
            return self._device.get_ack()
        except (TimeoutError, KeyboardInterrupt, SystemExit):
            self._bus_state.pending_responses.append("ack")
            self._needs_reinit = True
            raise

    def _read_response_byte(self):
        """Read a data byte and track its byte-plus-ACK response if interrupted."""
        try:
            return self._device.get_byte()
        except (TimeoutError, KeyboardInterrupt, SystemExit):
            self._bus_state.pending_responses.extend(("byte", "ack"))
            self._needs_reinit = True
            raise

    def _ensure_transport_connected(self):
        """Retry a failed reconnect before consuming pending response bytes."""
        if not self._bus_state.transport_needs_connect:
            return

        self._device.connect()
        # A successful connection handshake establishes a fresh response stream.
        self._bus_state.pending_responses.clear()
        self._bus_state.transport_needs_connect = False
        self._running = False
        self._mode = None
        self._needs_reinit = True

    def _reset_transport(self):
        """Reconnect the transport to discard an irretrievably incomplete response."""
        self._bus_state.transport_needs_connect = True
        self._needs_reinit = True
        self._device.disconnect()
        self._ensure_transport_connected()

    def _recover_after_bulk_error(self):
        """Reset the byte stream after an interrupted bulk transfer."""
        self._needs_reinit = True
        try:
            self._reset_transport()
        except BaseException:
            # Preserve the transfer exception; the next operation retries connect.
            logger.exception("Failed to reset transport after a bulk I2C error")

    def _drain_pending_responses(self):
        """Consume late response bytes in order, reconnecting if a response is lost."""
        while self._bus_state.pending_responses:
            response_type = self._bus_state.pending_responses[0]
            try:
                if response_type == "byte":
                    self._device.get_byte()
                else:
                    self._device.get_ack()
            except (OSError, RuntimeError):
                # A response may be lost or malformed. Reconnect before another
                # command so later replies cannot be paired with the wrong request.
                self._reset_transport()
                return
            else:
                self._bus_state.pending_responses.pop(0)

    def _recover(self):
        """Clear a stalled I2C bus and reinitialize the hardware controller."""
        self._ensure_transport_connected()
        if not self._needs_reinit:
            return

        # Drain any late response before issuing recovery commands.
        self._drain_pending_responses()

        # A slave may be holding SDA while waiting for the rest of a byte.
        # The firmware exposes one SCL pulse per command; I2C bus clear uses
        # up to nine clocks to let the slave finish and release the data line.
        for _ in range(9):
            self._device.send_byte(CP.I2C_HEADER)
            self._device.send_byte(CP.I2C_PULLDOWN_SCL)
            self._device.send_int(5)
            self._get_ack()

        # Try to leave the external bus in the idle condition before resetting
        # the peripheral itself.
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_STOP)
        self._get_ack()

        target_brg = self._get_i2c_brgval(self._bus_state.frequency)
        if not self._MIN_BRGVAL <= target_brg <= self._MAX_BRGVAL:
            raise RuntimeError("Cannot recover I2C bus with an invalid baud rate")

        # I2C_INIT is a no-op when the baud rate is unchanged in firmware.
        # Change it temporarily to force I2C_Initialize(), then restore the
        # configured rate so the peripheral registers and pins are reset.
        temporary_brg = (
            target_brg + 1
            if target_brg < self._MAX_BRGVAL
            else target_brg - 1
        )
        for baud_rate in (temporary_brg, target_brg):
            self._device.send_byte(CP.I2C_HEADER)
            self._device.send_byte(CP.I2C_CONFIG)
            self._device.send_int(baud_rate)
            self._get_ack()

        self._running = False
        self._mode = None
        self._needs_reinit = False

    @classmethod
    def _get_i2c_brgval(cls, frequency: float) -> int:
        return int((1 / frequency - cls._SCL_DELAY) * CP.CLOCK_RATE - 2)

    @classmethod
    def _get_i2c_frequency(cls, brgval: int) -> float:
        return 1 / ((brgval + 2) / CP.CLOCK_RATE + cls._SCL_DELAY)

    def _scan(self, start: int = 1, end: int = 128) -> List[int]:
        """Scan I2C port for connected devices.

        Parameters
        ----------
        start : int
            Address to start scaning at. Defaults to 1(0 is the general call address).
        end : int
            Address to scan up to. Defaults to 128.

        Returns
        -------
        addrs : list of int
            List of 7-bit addresses on which slave devices replied.
        """
        addrs = []

        for address in range(start, end):
            slave = I2CSlave(address, self._device)

            if slave.ping():
                addrs.append(address)

        return addrs

    def _start_owned_transaction(self, address: int, mode: int):
        """Continue a transaction already owned by this thread."""
        if self._needs_reinit:
            self._stop()
            return None

        try:
            return self._restart(address, mode)
        except BaseException:
            self._stop_preserving_error(
                "Failed to stop I2C after an unsuccessful repeated START"
            )
            raise

    def _start_new_transaction(self, address: int, mode: int) -> int:
        """Send START and the first address phase after recording ownership."""
        self._running = True
        self._mode = mode
        self._bus_state.owner = get_ident()
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_START)
        self._device.send_byte((address << 1) | mode)
        return self._get_ack() >> 4

    def _stop_preserving_error(self, message: str) -> None:
        """Attempt STOP without replacing the error that triggered cleanup."""
        try:
            self._stop()
        except BaseException:
            logger.exception(message)

    def _start(self, address: int, mode: int) -> int:
        """Initiate a transfer or repeated START, releasing the lock on all exits."""
        if self._bus_state.owner == get_ident() and self._mode is not None:
            ackstat = self._start_owned_transaction(address, mode)
            if ackstat is not None:
                return ackstat

        self._transaction_lock.acquire()
        try:
            self._recover()
            if self._mode is not None:
                msg = (
                    f"An I2C transaction is already active on "
                    f"peripheral 0x{address:X}. Use _restart instead."
                )
                raise RuntimeError(msg)
            return self._start_new_transaction(address, mode)
        except BaseException:
            if self._bus_state.owner == get_ident():
                self._stop_preserving_error(
                    "Failed to stop I2C after an unsuccessful START/address phase"
                )
            else:
                self._transaction_lock.release()
            raise

    def _restart(self, address: int, mode: int) -> int:
        """Send repeated start.

        Reinitiate I2C transfer without stoping.

        Parameters
        ----------
        address : int
            7-bit I2C device address.
        mode : {0, 1}
            0: write
            1: read

        Returns
        -------
        ackstat : int
            ACK (0) or NACK (1) from addressed peripheral.
        """
        try:
            self._device.send_byte(CP.I2C_HEADER)
            self._device.send_byte(CP.I2C_RESTART)
            self._device.send_byte((address << 1) | mode)
            response = self._get_ack()
        except BaseException:
            self._needs_reinit = True
            raise
        ackstat = response >> 4
        self._running = True
        self._mode = mode

        return ackstat

    def _stop(self):
        """Stop I2C transfer, retaining uncertain state until controller recovery."""
        try:
            if self._running or self._mode is not None:
                self._drain_pending_responses()
                self._device.send_byte(CP.I2C_HEADER)
                self._device.send_byte(CP.I2C_STOP)
                self._get_ack()
                self._running = False
                self._mode = None
        except BaseException:
            # A failed STOP may not have reached the controller. Do not claim
            # that the hardware is idle; the next transaction must reinitialize it.
            self._needs_reinit = True
            raise
        finally:
            if self._bus_state.owner == get_ident():
                self._bus_state.owner = None
                self._transaction_lock.release()

    def _wait(self):
        """Wait for I2C."""
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_WAIT)
        self._get_ack()

    @property
    def _status(self):
        """int: Contents of the I2C2STAT register.

        bit 15  ACKSTAT: Acknowledge Status
                1 = NACK received from slave.
                0 = ACK received from slave.
        bit 14  TRSTAT: Transmit Status
                1 = Master transmit is in progress (8 bits + ACK).
                0 = Master transmit is not in progress.
        bit 10  BCL: Bus Collision Detect
                1 = A bus collision has been detected.
                0 = No collision.
        bit 7   IWCOL: I2C Write Collision Detect
                1 = An attempt to write to the I2C2TRN register failed because
                    the I2C module is busy.
                0 = No collision.
        bit 6   I2COV: I2C Receive Overflow Flag
                1 = A byte is received while the I2C2RCV register is still
                    holding the previous byte.
                0 = No overflow.
        bit 4   P: Stop
                1 = Indicates that a Stop bit has been detected last.
                0 = Stop bit was not detected last.
        bit 3   S: Start
                1 = Indicates that a Start (or Repeated Start) bit has been
                    detected last.
                0 = Start bit was not detected last.
        bit 1   RBF: Receive Buffer Full Status
                1 = Receive completes; the I2C2RCV register is full.
                0 = Receive is not complete; the I2C2RCV register is empty.
        bit 0   TBF: Transmit Buffer Full Status
                1 = Transmit is in progress; the I2C2TRN register is full.
                0 = Transmit completes; the I2C2TRN register is empty.
        """
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_STATUS)
        status = self._device.get_int()
        self._get_ack()

        return status

    def _send_byte(self, data: int) -> int:
        """Send data over I2C.

        The I2C bus needs to be initialized and set to the correct slave address first.

        It is a primitive I2C method, prefered to use :meth:`I2CSlave.read` and
        :meth:`I2CSlave.write`.

        Parameters
        ----------
        data : int
            An integer that fits in a uint8.

        Returns
        -------
        response : int
            Response from I2C slave device.
        """
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_SEND)
        self._device.send_byte(data)  # data byte
        response = self._get_ack() >> 4  # ACKSTAT

        return response

    def _send_byte_burst(self, data: int):
        """Send data over I2C.

        The function does not wait for the I2C to finish before returning.
        It is used for sending large packets quickly.

        The I2C bus needs to be initialized and set to the correct slave address first.

        It is a primitive I2C method, prefered to use :meth:`I2CSlave.read` and
        :meth:`I2CSlave.write`.

        Parameters
        ----------
        data : int
            An integer that fits in a uint8.
        """
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_SEND_BURST)
        self._device.send_byte(data)  # data byte
        # No handshake. for the sake of speed.
        # e.g. loading a frame buffer onto an I2C display such as ssd1306

    def _send(self, bytes_to_write: bytearray):
        """Send data over I2C.

        This method uses :meth:`_send_byte_burst` to send all the bytes quickly.

        The I2C bus needs to be initialized and set to the correct slave address first.

        It is a primitive I2C method, prefered to use :meth:`I2CSlave.read` and
        :meth:`I2CSlave.write`.

        Parameters
        ----------
        bytes_to_write : bytearray
            Send data as a bytearray.
        """
        for byte in bytes_to_write:
            self._send_byte_burst(byte)

    def _write_bulk(self, address: int, bytes_to_write: bytearray):
        """Write data to an I2C slave as one atomic bus transaction."""
        with self._transaction_lock:
            self._recover()
            try:
                self._device.send_byte(CP.I2C_HEADER)
                self._device.send_byte(CP.I2C_WRITE_BULK)
                self._device.send_byte(address)
                self._device.send_byte(len(bytes_to_write))

                for byte in bytes_to_write:
                    self._device.send_byte(byte)

                self._get_ack()
            except BaseException:
                self._recover_after_bulk_error()
                raise

    def _read_more(self) -> int:
        """Read data from I2C then send ACK.

        The I2C bus needs to be initialized and set to the correct slave address first.

        It is a primitive I2C method, prefered to use :meth:`I2CSlave.read` and
        :meth:`I2CSlave.write`.

        Returns
        -------
        data : int
            A byte interpreted as a uint8.
        """
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_READ_MORE)
        data = self._read_response_byte()
        self._get_ack()

        return data

    def _read_end(self) -> int:
        """Read data from I2C then send NACK.

        The I2C bus needs to be initialized and set to the correct slave address first.

        It is a primitive I2C method, prefered to use :meth:`I2CSlave.read` and
        :meth:`I2CSlave.write`.

        Returns
        -------
        data : int
            A byte interpreted as a uint8.
        """
        self._device.send_byte(CP.I2C_HEADER)
        self._device.send_byte(CP.I2C_READ_END)
        data = self._read_response_byte()
        self._get_ack()

        return data

    def _read(self, bytes_to_read: int) -> bytearray:
        """Read data from I2C.

        The I2C bus needs to be initialized and set to the correct slave address first.

        It is a primitive I2C method, prefered to use :meth:`I2CSlave.read` and
        :meth:`I2CSlave.write`.

        Parameters
        ----------
        bytes_to_read : int
            Number of bytes to read from I2C.

        Returns
        -------
        data : bytearray
            Read data as a bytearray.
        """
        data = bytearray()

        for _ in range(bytes_to_read - 1):
            data.append(self._read_more())

        data.append(self._read_end())

        return data

    def _read_bulk(
        self, address: int, bytes_to_read: int, register_address: int = 0x0
    ) -> bytearray:
        """Read data from an I2C device as one atomic bus transaction."""
        with self._transaction_lock:
            self._recover()
            try:
                self._device.send_byte(CP.I2C_HEADER)
                self._device.send_byte(CP.I2C_READ_BULK)
                self._device.send_byte(address)
                self._device.send_byte(register_address)
                self._device.send_byte(bytes_to_read)
                data = self._device.read(bytes_to_read)
                if len(data) != bytes_to_read:
                    raise TimeoutError("Timed out during a bulk I2C read.")
                self._get_ack()
                return bytearray(data)
            except BaseException:
                self._recover_after_bulk_error()
                raise


class I2CMaster(_I2CPrimitive):
    """I2C bus controller.

    Handles slave independent functionality with the I2C port.

    Parameters
    ----------
    device : :class:`SerialHandler`, optional
        Serial connection to PSLab device. If not provided, a new one will be
        created.
    """

    def __init__(self, device: ConnectionHandler | None = None):
        super().__init__(device)
        self._init()
        self.configure(125e3)  # 125 kHz is as low as the PSLab can go.

    def configure(self, frequency: float):
        """Configure bus frequency.

        Parameters
        ----------
        frequency : float
            Frequency of SCL in Hz.

        Raises
        ------
        ValueError
            If given frequency is not supported by PSLab board.
        """
        self._configure(frequency)

    def scan(self) -> List[int]:
        """Scan I2C port for connected devices.

        Returns
        -------
        addrs : list of int
            List of 7-bit addresses on which slave devices replied.
        """
        addrs = self._scan(1, 128)

        for address in addrs:
            logger.info(
                f"Response from slave on {hex(address)} "
                + f"({sensors.get(address, 'None')})."
            )

        return addrs


class I2CSlave(_I2CPrimitive):
    """I2C slave device.

    Parameters
    ----------
    address : int
        7-bit I2C device address.
    device : :class:`SerialHandler`, optional
        Serial interface for communicating with the PSLab device. If not
        provided, a new one will be created.

    Attributes
    ----------
    address : int
        7-bit I2C device address.
    """

    def __init__(
        self,
        address: int,
        device: ConnectionHandler | None = None,
    ):
        super().__init__(device)
        self.address = address

    def ping(self) -> bool:
        """Ping the I2C slave.

        Returns
        -------
        response : bool
            True is slave responded, False otherwise.
        """
        response = self._start(self.address, self._WRITE)
        self._stop()

        return response == self._ACK

    def read(self, bytes_to_read: int, register_address: int = 0x0) -> bytearray:
        """Read data from I2C device.

        This method relies on the slave device auto incrementing its internal
        pointer after each read. Most devices do, but it is not part of the
        I2C standard. Refer to the device's documentation.

        If the slave device does not auto increment, use one of
        :meth:`read_byte`, :meth:`read_int`, or :meth:`read_long` instead,
        depending on how wide the device registers are.

        Parameters
        ----------
        bytes_to_read : int
            Number of bytes to read from slave device.
        register_address : int, optional
            Slave device internal memory address to read from. The default
            value is 0x0.

        Returns
        -------
        data : bytearray
            Read data as a bytearray.
        """
        return self._read_bulk(self.address, bytes_to_read, register_address)

    def read_byte(self, register_address: int = 0x0) -> int:
        """Read a single byte from the I2C slave.

        Parameters
        ----------
        register_address : int, optional
            Slave device internal memory address to read from. The default
            value is 0x0.

        Returns
        -------
        data : int
            A byte interpreted as a uint8.
        """
        return self.read(1, register_address)[0]

    def read_int(self, register_address: int = 0x0) -> int:
        """Read a two byte value from the I2C slave.

        Parameters
        ----------
        register_address : int, optional
            Slave device internal memory address to read from. The default
            value is 0x0.

        Returns
        -------
        data : int
            Two bytes interpreted as a uint16.
        """
        data = self.read(2, register_address)

        return CP.ShortInt.unpack(data)[0]

    def read_long(self, register_address: int = 0x0) -> int:
        """Read a four byte value from the I2C slave.

        Parameters
        ----------
        register_address : int, optional
            Slave device internal memory address to read from. The default
            value is 0x0.

        Returns
        -------
        data : int
            Four bytes interpreted as a uint32.
        """
        data = self.read(4, register_address)

        return CP.Integer.unpack(data)[0]

    def write(self, bytes_to_write: bytearray, register_address: int = 0x0):
        """Write data to I2C slave.

        This method relies on the slave device auto incrementing its internal
        pointer after each write. Most devices do, but it is not part of the
        I2C standard. Refer to the device's documentation.

        If the slave device does not auto increment, use one of
        :meth:`write_byte`, :meth:`write_int`, or :meth:`write_long` instead,
        depending on how wide the device registers are.

        Parameters
        ----------
        bytes_to_write : bytearray
            Data to write to the slave.
        register_address : int, optional
            Slave device internal memory address to write to. The default
            value is 0x0.
        """
        register_address = bytearray(CP.Byte.pack(register_address))
        bytes_to_write = bytearray(bytes_to_write)
        self._write_bulk(self.address, register_address + bytes_to_write)

    def write_byte(self, data: int, register_address: int = 0x0):
        """Write a single byte to the I2C slave.

        Parameters
        ----------
        data : int
            An integer that fits in a uint8.
        register_address : int, optional
            Slave device internal memory address to write to. The default
            value is 0x0.
        """
        self.write(CP.Byte.pack(data), register_address)

    def write_int(self, data: int, register_address: int = 0x0):
        """Write a two byte value to the I2C slave.

        Parameters
        ----------
        data : int
            An integer that fits in a uint16.
        register_address : int, optional
            Slave device internal memory address to write to. The default
            value is 0x0.
        """
        self.write(CP.ShortInt.pack(data), register_address)

    def write_long(self, data: int, register_address: int = 0x0):
        """Write a four byte value to the I2C slave.

        Parameters
        ----------
        data : int
            An integer that fits in a uint32.
        register_address : int, optional
            Slave device internal memory address to write to. The default
            value is 0x0.
        """
        self.write(CP.Integer.pack(data), register_address)
