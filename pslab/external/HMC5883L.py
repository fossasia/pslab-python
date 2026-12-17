"""HMC5883L three-axis magnetometer driver for the PSLab I2C bus."""

from threading import Lock


def connect(route, **args):
    """Connect to an HMC5883L using an initialized busio.I2C bus."""
    return HMC5883L(route, **args)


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

    samplesToAverage = 0
    samplesToAverage_choices = [1, 2, 4, 8]

    dataOutputRate = 6
    dataOutputRate_choices = [0.75, 1.5, 3, 7.5, 15, 30, 75]

    measurementConf = 0

    gainValue = 7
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

    def __init__(self, I2C, **args):
        self.I2C = I2C
        self.ADDRESS = args.get("address", self.ADDRESS)
        self._gain_lock = Lock()
        self.name = "Magnetometer"
        self.init()

    def init(self):
        """Configure the sensor and enable continuous measurement mode."""
        self.__writeCONFA__()
        self.__writeCONFB__()
        self.I2C.writeto(self.ADDRESS, bytes([self.MODE, 0x00]))

    def __writeCONFB__(self):
        self.I2C.writeto(self.ADDRESS, bytes([self.CONFB, self.gainValue << 5]))

    def __writeCONFA__(self):
        value = (
            (self.dataOutputRate << 2)
            | (self.samplesToAverage << 5)
            | self.measurementConf
        )
        self.I2C.writeto(self.ADDRESS, bytes([self.CONFA, value]))

    def setSamplesToAverage(self, num):
        """Set the number of samples averaged for each measurement."""
        self.samplesToAverage = self.samplesToAverage_choices.index(num)
        self.__writeCONFA__()

    def setDataOutputRate(self, rate):
        """Set the sensor's data output rate in samples per second."""
        self.dataOutputRate = self.dataOutputRate_choices.index(rate)
        self.__writeCONFA__()

    def setGain(self, gain):
        """Set the sensor gain without racing an in-progress sample read."""
        gain_value = self.gain_choices.index(gain)
        with self._gain_lock:
            self.I2C.writeto(
                self.ADDRESS, bytes([self.CONFB, gain_value << 5])
            )
            self.gainValue = gain_value

    def getVals(self, addr, numbytes):
        """Read consecutive bytes starting at the specified sensor register."""
        values = bytearray(numbytes)
        self.I2C.writeto_then_readfrom(
            self.ADDRESS, bytes([addr]), values
        )
        return values

    def getRaw(self):
        """Return the signed, scaled X, Y, and Z magnetic field readings."""
        with self._gain_lock:
            values = self.getVals(0x03, 6)
            if not values or len(values) != 6:
                return False

            scale = self.scaling[self.gainValue]
            # The HMC5883L register sequence is X, Z, Y.
            return [
                int.from_bytes(values[index : index + 2], "big", signed=True)
                / scale
                for index in (0, 4, 2)
            ]
