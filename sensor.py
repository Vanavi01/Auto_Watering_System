# sensor.py - Adafruit STEMMA Soil Sensor (product 4026) over I2C.
#
# The board has an ATSAMD10 running "seesaw" firmware. We talk to it directly,
# so no Adafruit library is needed.
#
# Unlike the old analog probe, a HIGHER reading means WETTER soil:
#   in dry air      -> roughly 200-350
#   in a cup water  -> roughly 1000-2000
# We convert the raw reading to 0-100 % using two calibration points.

from machine import I2C, Pin
import time

_TOUCH_BASE = 0x0F       # seesaw module: capacitive touch (moisture)
_TOUCH_CH0 = 0x10        # function register: channel 0
_STATUS_BASE = 0x00      # seesaw module: status
_STATUS_TEMP = 0x04      # function register: on-chip temperature


class MoistureSensor:
    def __init__(self, sda, scl, addr=0x36, dry_raw=350, wet_raw=1000, samples=8):
        # Default I2C address is 0x36; the solder jumpers on the board can make it 0x37-0x39.
        self.i2c = I2C(0, sda=Pin(sda), scl=Pin(scl), freq=100000)
        self.addr = addr
        self.dry_raw = dry_raw
        self.wet_raw = wet_raw
        self.samples = samples

    def is_present(self):
        return self.addr in self.i2c.scan()

    def _read_touch(self):
        """One raw moisture reading (200-2000), or None if the sensor didn't answer."""
        for _ in range(3):
            try:
                self.i2c.writeto(self.addr, bytes([_TOUCH_BASE, _TOUCH_CH0]))
                time.sleep_ms(5)     # the seesaw needs a moment before it can answer
                data = self.i2c.readfrom(self.addr, 2)
                val = (data[0] << 8) | data[1]
                if val != 0xFFFF:    # 0xFFFF = chip not ready
                    return val
            except OSError:
                pass
            time.sleep_ms(10)
        return None

    def read_raw(self):
        """Average several readings to smooth noise. Returns None if the sensor is unreachable."""
        values = []
        for _ in range(self.samples):
            v = self._read_touch()
            if v is not None:
                values.append(v)
            time.sleep_ms(10)
        if len(values) < max(1, self.samples // 2):
            return None
        return sum(values) // len(values)

    def read_temp_c(self):
        """On-chip temperature in deg C (about +/-2 deg), or None."""
        try:
            self.i2c.writeto(self.addr, bytes([_STATUS_BASE, _STATUS_TEMP]))
            time.sleep_ms(5)
            d = self.i2c.readfrom(self.addr, 4)
            return ((d[0] << 24 | d[1] << 16 | d[2] << 8 | d[3]) & 0x3FFFFFFF) / 65536
        except OSError:
            return None

    def to_percent(self, raw):
        """0 % = as dry as air, 100 % = as wet as a cup of water."""
        span = self.wet_raw - self.dry_raw
        if span <= 0:
            return None
        pct = (raw - self.dry_raw) * 100 // span
        return max(0, min(100, pct))

    def looks_disconnected(self, raw):
        # No answer on I2C (loose SDA/SCL/power wire) -> read_raw() gave None.
        return raw is None

    def set_calibration(self, dry_raw=None, wet_raw=None):
        if dry_raw is not None:
            self.dry_raw = dry_raw
        if wet_raw is not None:
            self.wet_raw = wet_raw
