"""HMC5883L three-axis magnetometer driver for the PSLab I2C bus."""

from contextlib import nullcontext
from threading import Lock
from time import sleep

_SENSOR_REGISTRY_LOCK = Lock()


def connect(route, **args):
    """Connect to an HMC5883L using an initialized busio.I2C bus."""
    return HMC5883L(route, **args)


class _HMC5883LState:
    """Configuration shared by wrappers for the same bus and sensor address."""

    def __init__(self):
        self.lock = Lock()
        self.samples_to_average = 0
        self.data_output_rate = 6
        self.gain_value = 7
        self.gain_unknown = False
        self.configuration_unknown = False
        self.gain_sample_pending = True
        self.gain_conversion_pending = True
        self.generation = 0
        self.pending_conversion_interval = 0.0


def _get_sensor_state(I2C, address):
    """Return one shared state object for a physical bus/address pair."""
    bus_state = I2C.__dict__.get("_bus_state")
    owner = bus_state if bus_state is not None else I2C
    with _SENSOR_REGISTRY_LOCK:
        states = getattr(owner, "_hmc5883l_states", None)
        if states is None:
            states = {}
            setattr(owner, "_hmc5883l_states", states)
        return states.setdefault(address, _HMC5883LState())


class HMC5883L:
    """HMC5883L three-axis magnetometer.

    Parameters
    ----------
    I2C : pslab.bus.busio.I2C
        Initialized CircuitPython-compatible I2C bus.
    address : int, optional
        Sensor's 7-bit I2C address. Defaults to 0x1E.
    """

    CONFA = 0x00
    CONFB = 0x01
    MODE = 0x02
    STATUS = 0x09
    STATUS_LOCK = 0x02

    samplesToAverage_choices = [1, 2, 4, 8]
    dataOutputRate_choices = [0.75, 1.5, 3, 7.5, 15, 30, 75]
    gain_choices = [8, 7, 6, 5, 4, 3, 2, 1]
    scaling = [1370.0, 1090.0, 820.0, 660.0, 440.0, 390.0, 330.0, 230.0]

    params = {
        "init": None,
        "setSamplesToAverage": samplesToAverage_choices,
        "setDataOutputRate": dataOutputRate_choices,
        "setGain": gain_choices,
    }

    ADDRESS = 0x1E
    name = "Magnetometer"
    NUMPLOTS = 3
    PLOTNAMES = ["Bx", "By", "Bz"]
    measurementConf = 0

    def __init__(self, I2C, **args):
        self.I2C = I2C
        self.ADDRESS = args.get("address", self.ADDRESS)
        self._state = _get_sensor_state(I2C, self.ADDRESS)
        self._gain_lock = self._state.lock
        self.name = "Magnetometer"
        self.init()

    @property
    def samplesToAverage(self):
        return self._state.samples_to_average

    @property
    def dataOutputRate(self):
        return self._state.data_output_rate

    @property
    def gainValue(self):
        return self._state.gain_value

    def _bus_lock(self):
        """Return the bus lock, or a no-op context for lightweight test doubles."""
        return self.I2C.__dict__.get("_transaction_lock") or nullcontext()

    def _schedule_fresh_conversion(
        self, *, gain_changed=False, previous_rate=None, new_rate=None
    ):
        """Mark output registers stale and retain the slowest relevant rate."""
        rates = [self.dataOutputRate_choices[self.dataOutputRate]]
        if previous_rate is not None:
            rates.append(previous_rate)
        if new_rate is not None:
            rates.append(new_rate)

        interval = max(1 / rate for rate in rates)
        if self._state.gain_sample_pending:
            interval = max(self._state.pending_conversion_interval, interval)

        self._state.pending_conversion_interval = interval
        self._state.gain_sample_pending = True
        if gain_changed:
            self._state.gain_conversion_pending = True
        self._state.generation += 1

    def _fresh_conversion_delay(self):
        """Return a settling delay that covers all pending conversion rates."""
        # The first set after a gain change uses the previous gain.
        # Other configuration writes need 2/fDO for the first new data set.
        periods = 3 if self._state.gain_conversion_pending else 2
        interval = self._state.pending_conversion_interval
        if not interval:
            rate = self.dataOutputRate_choices[self.dataOutputRate]
            interval = 1 / rate
        return periods * interval

    def init(self):
        """Configure the sensor and enable continuous measurement mode."""
        with self._bus_lock(), self._gain_lock:
            self._state.configuration_unknown = True
            self._state.gain_unknown = True
            self._schedule_fresh_conversion(gain_changed=True)
            self.__writeCONFA__()
            self.__writeCONFB__()
            self.I2C.writeto(self.ADDRESS, bytes([self.MODE, 0x00]))
            self._state.configuration_unknown = False
            self._state.gain_unknown = False

    def __writeCONFB__(self):
        self.I2C.writeto(
            self.ADDRESS, bytes([self.CONFB, self._state.gain_value << 5])
        )

    def __writeCONFA__(self, samples_to_average=None, data_output_rate=None):
        samples = (
            self.samplesToAverage
            if samples_to_average is None
            else samples_to_average
        )
        rate = self.dataOutputRate if data_output_rate is None else data_output_rate
        value = (rate << 2) | (samples << 5) | self.measurementConf
        self.I2C.writeto(self.ADDRESS, bytes([self.CONFA, value]))

    def _ensure_configuration(self):
        """Reapply all cached registers after an ambiguous sensor write."""
        if not (self._state.configuration_unknown or self._state.gain_unknown):
            return

        self.__writeCONFA__()
        self.__writeCONFB__()
        self.I2C.writeto(self.ADDRESS, bytes([self.MODE, 0x00]))
        self._schedule_fresh_conversion(gain_changed=True)
        self._state.configuration_unknown = False
        self._state.gain_unknown = False

    def setSamplesToAverage(self, num):
        """Set the number of samples averaged for each measurement."""
        sample_value = self.samplesToAverage_choices.index(num)
        with self._bus_lock(), self._gain_lock:
            self._ensure_configuration()
            self._state.configuration_unknown = True
            self._schedule_fresh_conversion()
            self._state.samples_to_average = sample_value
            self.__writeCONFA__()
            self._state.configuration_unknown = False

    def setDataOutputRate(self, rate):
        """Set the sensor's data output rate in samples per second."""
        rate_value = self.dataOutputRate_choices.index(rate)
        with self._bus_lock(), self._gain_lock:
            self._ensure_configuration()
            previous_rate = self.dataOutputRate_choices[self.dataOutputRate]
            self._state.configuration_unknown = True
            self._schedule_fresh_conversion(
                previous_rate=previous_rate,
                new_rate=self.dataOutputRate_choices[rate_value],
            )
            self._state.data_output_rate = rate_value
            self.__writeCONFA__()
            self._state.configuration_unknown = False

    def setGain(self, gain):
        """Set gain and mark ambiguous writes for reapplication before reading."""
        gain_value = self.gain_choices.index(gain)
        with self._bus_lock(), self._gain_lock:
            self._ensure_configuration()
            self._state.configuration_unknown = True
            self._state.gain_unknown = True
            self._schedule_fresh_conversion(gain_changed=True)
            self._state.gain_value = gain_value
            self.__writeCONFB__()
            self._state.configuration_unknown = False
            self._state.gain_unknown = False

    def getVals(self, addr, numbytes):
        """Read consecutive bytes starting at the specified sensor register."""
        values = bytearray(numbytes)
        if numbytes == 0:
            return values

        self.I2C.writeto_then_readfrom(
            self.ADDRESS, bytes([addr]), values
        )
        return values

    def getRaw(self):
        """Return the signed, scaled X, Y, and Z magnetic field readings."""
        while True:
            with self._bus_lock(), self._gain_lock:
                self._ensure_configuration()
                status = self.getVals(self.STATUS, 1)
                if status and status[0] & self.STATUS_LOCK:
                    self.getVals(0x03, 6)

                if not self._state.gain_sample_pending:
                    values = self.getVals(0x03, 6)
                    if not values or len(values) != 6:
                        return False
                    scale = self.scaling[self._state.gain_value]
                    return [
                        int.from_bytes(
                            values[index : index + 2], "big", signed=True
                        )
                        / scale
                        for index in (0, 4, 2)
                    ]

                generation = self._state.generation
                delay = self._fresh_conversion_delay()

            # Do not block other I2C clients or configuration setters while
            # the sensor completes its next conversion.
            sleep(delay)

            with self._bus_lock(), self._gain_lock:
                self._ensure_configuration()
                if generation != self._state.generation:
                    # A setter ran during the wait; use its updated settings
                    # and the slowest conversion interval for the next wait.
                    continue

                values = self.getVals(0x03, 6)
                if not values or len(values) != 6:
                    return False

                self._state.gain_sample_pending = False
                self._state.gain_conversion_pending = False
                self._state.pending_conversion_interval = 0.0
                scale = self.scaling[self._state.gain_value]
                # The HMC5883L register sequence is X, Z, Y.
                return [
                    int.from_bytes(values[index : index + 2], "big", signed=True)
                    / scale
                    for index in (0, 4, 2)
                ]
