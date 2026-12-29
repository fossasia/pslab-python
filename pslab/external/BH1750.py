"""BH1750 light sensor using the CircuitPython-compatible I2C bus."""


def connect(route, **args):
    """Connect to a BH1750 using a :class:`pslab.bus.busio.I2C` instance."""
    return BRIDGE(route, **args)


class BRIDGE:
    """BH1750 driver.

    Parameters
    ----------
    I2C : pslab.bus.busio.I2C
        Initialized I2C bus connected to the sensor.
    address : int, optional
        Sensor address, either 0x23 (default) or 0x5C.
    """

    POWER_ON = 0x01
    RESET = 0x07
    RES_1000mLx = 0x10
    RES_500mLx = 0x11
    RES_4000mLx = 0x13

    gain_choices = [RES_500mLx, RES_1000mLx, RES_4000mLx]
    gain_literal_choices = ["500mLx", "1000mLx", "4000mLx"]
    gain = 0
    scaling = [2, 1, 0.25]

    # --------------Parameters--------------------
    # This must be defined in order to let GUIs automatically create menus
    # for changing various options of this sensor
    # It's a dictionary of the string representations of functions matched with an array
    # of options that each one can accept
    params = {
        "init": None,
        "setRange": gain_literal_choices,
    }

    NUMPLOTS = 1
    PLOTNAMES = ["Lux"]
    ADDRESS = 0x23
    name = "Luminosity"

    def __init__(self, I2C, **args):
        self.I2C = I2C
        self.ADDRESS = args.get("address", 0x23)
        self.init()

    def init(self):
        """Start continuous high-resolution measurements."""
        self.I2C.writeto(self.ADDRESS, bytes([self.RES_500mLx]))

    def setRange(self, g):
        """Select a resolution from ``gain_literal_choices``."""
        self.gain = self.gain_literal_choices.index(g)
        self.I2C.writeto(self.ADDRESS, bytes([self.gain_choices[self.gain]]))

    def getVals(self, numbytes):
        """Read measurement bytes without writing a register address."""
        vals = bytearray(numbytes)
        self.I2C.readfrom_into(self.ADDRESS, vals)
        return vals

    def getRaw(self):
        """Return the converted measurement as a single-element list."""
        vals = self.getVals(2)
        if vals:
            if len(vals) == 2:
                return [(vals[0] << 8 | vals[1]) / 1.2]  # /self.scaling[self.gain]
            else:
                return False
        else:
            return False


if __name__ == "__main__":
    import time

    from pslab.bus import busio

    A = connect(busio.I2C())
    A.setRange("1000mLx")
    time.sleep(0.2)
    print(A.getRaw())
