"""Read SHT21 temperature and humidity using the CircuitPython-compatible I2C bus."""

import time


def connect(route, **args):
    """Connect to an SHT21 using a :class:`pslab.bus.busio.I2C` instance."""
    return SHT21(route, **args)


def rawToTemp(vals):
    """Convert measurement bytes to a single temperature in degrees Celsius."""
    if vals:
        if len(vals):
            v = (vals[0] << 8) | (vals[1] & 0xFC)  # make integer & remove status bits
            v *= 175.72
            v /= 1 << 16
            v -= 46.85
            return [v]
    return False


def rawToRH(vals):
    """Convert measurement bytes to a single relative humidity percentage."""
    if vals:
        if len(vals):
            v = (vals[0] << 8) | (vals[1] & 0xFC)  # make integer & remove status bits
            v *= 125.0
            v /= 1 << 16
            v -= 6
            return [v]
    return False


class SHT21:
    """SHT21 sensor connected through :class:`pslab.bus.busio.I2C`.

    Notes
    -----
    Calls are synchronous and not thread-safe. Serialize parameter selection,
    reset and the complete measurement, including its conversion delay, with
    other users of this sensor and the shared PSLab connection.
    Legacy ``writeBulk``/``simpleRead`` and RadioLink objects are not supported;
    pass a ``busio.I2C`` instance instead.

    Examples
    --------
    >>> from pslab.bus import busio
    >>> sensor = SHT21(busio.I2C())  # doctest: +SKIP
    >>> sensor.selectParameter("humidity")  # doctest: +SKIP
    >>> sensor.getRaw()  # doctest: +SKIP
    [56.5]
    """

    RESET = 0xFE
    TEMP_ADDRESS = 0xF3
    HUMIDITY_ADDRESS = 0xF5
    selected = 0xF3
    NUMPLOTS = 1
    PLOTNAMES = ["Data"]
    ADDRESS = 0x40
    name = "Humidity/Temperature"

    def __init__(self, I2C, **args):
        self.I2C = I2C
        self.ADDRESS = args.get("address", self.ADDRESS)
        self.name = "Humidity/Temperature"
        self.params = {"selectParameter": ["temperature", "humidity"], "init": None}
        self.init()

    def init(self):
        """Reset the sensor and wait for it to become ready."""
        self.I2C.writeto(self.ADDRESS, bytes([self.RESET]))
        time.sleep(0.1)

    @staticmethod
    def _calculate_checksum(data, number_of_bytes):
        """Calculate the CRC checksum using the polynomial in datasheet section 5.7.

        Credits: https://github.com/jaques/sht21_python/blob/master/sht21.py
        """
        # CRC
        POLYNOMIAL = 0x131  # //P(x)=x^8+x^5+x^4+1 = 100110001
        crc = 0
        # calculates 8-Bit checksum with given polynomial
        for byteCtr in range(number_of_bytes):
            crc ^= data[byteCtr]
            for _ in range(8, 0, -1):
                if crc & 0x80:
                    crc = (crc << 1) ^ POLYNOMIAL
                else:
                    crc = crc << 1
        return crc

    def selectParameter(self, param):
        """Select temperature or humidity for subsequent measurements."""
        if param == "temperature":
            self.selected = self.TEMP_ADDRESS
        elif param == "humidity":
            self.selected = self.HUMIDITY_ADDRESS

    def getRaw(self):
        """Return one measurement, or False if its checksum is invalid."""
        self.I2C.writeto(self.ADDRESS, bytes([self.selected]))
        if self.selected == self.TEMP_ADDRESS:
            time.sleep(0.1)
        elif self.selected == self.HUMIDITY_ADDRESS:
            time.sleep(0.05)

        vals = bytearray(3)
        self.I2C.readfrom_into(self.ADDRESS, vals)
        if vals:
            if self._calculate_checksum(vals, 2) != vals[2]:
                print(vals)
                return False
        if self.selected == self.TEMP_ADDRESS:
            return rawToTemp(vals)
        elif self.selected == self.HUMIDITY_ADDRESS:
            return rawToRH(vals)
