"""Driver for the HMC5883L three-axis magnetometer."""

from pslab.bus import I2CSlave


class HMC5883L(I2CSlave):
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

    def __init__(self, address=ADDRESS, device=None):
        super().__init__(address, device)
        self.name = "Magnetometer"
        self.init()

    def init(self):
        self.__writeCONFA__()
        self.__writeCONFB__()
        self.write(bytearray([0]), self.MODE)

    def __writeCONFB__(self):
        self.write(bytearray([self.gainValue << 5]), self.CONFB)

    def __writeCONFA__(self):
        value = (
            (self.dataOutputRate << 2)
            | (self.samplesToAverage << 5)
            | self.measurementConf
        )
        self.write(bytearray([value]), self.CONFA)

    def setSamplesToAverage(self, num):
        self.samplesToAverage = self.samplesToAverage_choices.index(num)
        self.__writeCONFA__()

    def setDataOutputRate(self, rate):
        self.dataOutputRate = self.dataOutputRate_choices.index(rate)
        self.__writeCONFA__()

    def setGain(self, gain):
        self.gainValue = self.gain_choices.index(gain)
        self.__writeCONFB__()

    def getVals(self, addr, numbytes):
        return self.read(numbytes, addr)

    def getRaw(self):
        values = self.getVals(0x03, 6)
        if not values or len(values) != 6:
            return False

        scale = self.scaling[self.gainValue]
        return [
            int.from_bytes(values[index : index + 2], "big", signed=True) / scale
            for index in (0, 2, 4)
        ]
