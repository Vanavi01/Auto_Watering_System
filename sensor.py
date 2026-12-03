# sensor.py - capacitive soil moisture sensor v1.2 on an ESP32 ADC pin.
#
# The capacitive sensor's voltage goes DOWN as the soil gets wetter:
#   in dry air   -> high reading
#   in water     -> low reading
# We convert the raw reading to 0-100 % using two calibration points.

from machine import ADC, Pin
import time


class MoistureSensor:
    def __init__(self, pin, dry_raw=48000, wet_raw=22000, samples=16):
        # Use an ADC1 pin (GPIO 32-39). ADC2 pins stop working while WiFi is on.
        self.adc = ADC(Pin(pin))
        self.adc.atten(ADC.ATTN_11DB)  # measure the full ~0-3.3 V range
        self.dry_raw = dry_raw
        self.wet_raw = wet_raw
        self.samples = samples

    def read_raw(self):
        """Average several readings (0-65535) to smooth out ADC noise."""
        total = 0
        for _ in range(self.samples):
            total += self.adc.read_u16()
            time.sleep_ms(5)
        return total // self.samples

    def to_percent(self, raw):
        """0 % = as dry as air, 100 % = as wet as a cup of water."""
        span = self.dry_raw - self.wet_raw
        if span <= 0:
            return None
        pct = (self.dry_raw - raw) * 100 // span
        return max(0, min(100, pct))

    def looks_disconnected(self, raw):
        # A loose wire usually pins the reading near 0 V or near 3.3 V.
        return raw < 1000 or raw > 64500

    def set_calibration(self, dry_raw=None, wet_raw=None):
        if dry_raw is not None:
            self.dry_raw = dry_raw
        if wet_raw is not None:
            self.wet_raw = wet_raw
