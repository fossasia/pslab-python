"""MPU9250 and MPU9255 motion sensors with an AK8963 magnetometer."""

from struct import unpack
from threading import Lock

from numpy import std

from pslab.bus.busio import I2CNackError
from pslab.external.Kalman import KalmanFilter


def connect(route, **args):
    """Connect an MPU925x to a busio.I2C bus."""
    return MPU925x(route, **args)


class MPU925x:
    """Read acceleration, temperature and angular velocity over I2C."""

    INT_PIN_CFG = 0x37
    GYRO_CONFIG = 0x1B
    ACCEL_CONFIG = 0x1C
    GYRO_SCALING = [131, 65.5, 32.8, 16.4]
    ACCEL_SCALING = [16384, 8192, 4096, 2048]
    AR = 3
    GR = 3
    NUMPLOTS = 7
    PLOTNAMES = ["Ax", "Ay", "Az", "Temp", "Gx", "Gy", "Gz"]
    ADDRESS = 0x68
    AK8963_ADDRESS = 0x0C
    AK8963_CNTL = 0x0A
    name = "Accel/gyro"

    def __init__(self, I2C, **args):
        self._lock = Lock()
        self.I2C = I2C
        self.ADDRESS = args.get("address", self.ADDRESS)
        self.name = "Accel/gyro"
        self.params = {
            "powerUp": None,
            "setGyroRange": [250, 500, 1000, 2000],
            "setAccelRange": [2, 4, 8, 16],
            "KalmanFilter": [0.01, 0.1, 1, 10, 100, 1000, 10000, "OFF"],
        }
        self.setGyroRange(2000)
        self.setAccelRange(16)
        self.powerUp()
        self.K = None

    def KalmanFilter(self, opt):
        """Configure one filter per channel or turn filtering off."""
        with self._lock:
            if opt == "OFF":
                self.K = None
                return

            noise = [[] for _ in range(self.NUMPLOTS)]
            for _ in range(500):
                sample = self._sample()
                if not sample:
                    raise OSError("Incomplete MPU925x calibration sample")
                for channel, value in zip(noise, sample):
                    channel.append(value)

            self.K = [KalmanFilter(1.0 / opt, std(channel) ** 2) for channel in noise]

    def _read(self, address: int, register: int, size: int) -> bytearray:
        data = bytearray(size)
        self.I2C.writeto_then_readfrom(address, bytes([register]), data)
        return data

    def _write(self, address: int, register: int, value: int) -> None:
        self.I2C.writeto(address, bytes([register, value]))

    def getVals(self, addr: int, numbytes: int) -> bytearray:
        """Read consecutive MPU registers starting at addr."""
        return self._read(self.ADDRESS, addr, numbytes)

    def powerUp(self):
        """Wake the motion sensor."""
        self._write(self.ADDRESS, 0x6B, 0)

    def setGyroRange(self, rs):
        """Set the gyroscope range in degrees per second."""
        index = self.params["setGyroRange"].index(rs)
        with self._lock:
            try:
                self._write(self.ADDRESS, self.GYRO_CONFIG, index << 3)
            except I2CNackError:
                raise
            except Exception:
                self.GR = None
                raise
            self.GR = index

    def setAccelRange(self, rs):
        """Set the accelerometer range in g."""
        index = self.params["setAccelRange"].index(rs)
        with self._lock:
            try:
                self._write(self.ADDRESS, self.ACCEL_CONFIG, index << 3)
            except I2CNackError:
                raise
            except Exception:
                self.AR = None
                raise
            self.AR = index

    def _sample(self):
        if self.AR is None or self.GR is None:
            raise RuntimeError("Reapply the sensor range after a failed write")
        vals = self.getVals(0x3B, 14)
        if len(vals) != 14:
            return False

        values = unpack(">7h", vals)
        raw = [v / self.ACCEL_SCALING[self.AR] for v in values[:3]]
        raw.append(values[3] / 340.0 + 36.53)
        raw.extend(v / self.GYRO_SCALING[self.GR] for v in values[4:])
        return raw

    def getRaw(self):
        """Read the seven channels in plot order."""
        with self._lock:
            raw = self._sample()
            if raw and self.K:
                for i, kalman in enumerate(self.K):
                    kalman.input_latest_noisy_measurement(raw[i])
                    raw[i] = kalman.get_latest_estimated_measurement()

            return raw

    def getAccel(self):
        """Read the normalized acceleration vector."""
        return [v / 65535.0 for v in unpack(">3h", self.getVals(0x3B, 6))]

    def getTemp(self):
        """Read the normalized temperature register."""
        return unpack(">h", self.getVals(0x41, 2))[0] / 65535.0

    def getGyro(self):
        """Read the normalized angular velocity vector."""
        return [v / 65535.0 for v in unpack(">3h", self.getVals(0x43, 6))]

    def getMag(self):
        """Read the normalized magnetic field, or None on overflow."""
        # The AK8963 sends the low byte first, followed by ST2 after all axes.
        x, y, z, status = unpack("<3hB", self._read(self.AK8963_ADDRESS, 0x03, 7))
        if status & 0x08:
            return None

        return [v / 65535.0 for v in (x, y, z)]

    def WhoAmI(self):
        """Identify the motion sensor."""
        v = self.getVals(0x75, 1)[0]
        if v == 0x73:
            return "MPU9255 %s" % hex(v)
        if v == 0x71:
            return "MPU9250 %s" % hex(v)
        return "Error %s" % hex(v)

    def WhoAmI_AK8963(self):
        """Identify the magnetometer through the MPU bypass."""
        self.initMagnetometer()
        v = self._read(self.AK8963_ADDRESS, 0, 1)[0]
        if v == 0x48:
            return "AK8963 at %s" % hex(v)
        return "AK8963 not found. returned :%s" % hex(v)

    def initMagnetometer(self):
        """Enable bypass and select 16-bit continuous measurements at 100 Hz."""
        self._write(self.ADDRESS, self.INT_PIN_CFG, 0x22)
        self._write(self.AK8963_ADDRESS, self.AK8963_CNTL, 0)
        self._write(self.AK8963_ADDRESS, self.AK8963_CNTL, 0x16)
