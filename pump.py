# pump.py - drives the 5 V pump through a logic-level MOSFET (or relay module).
# The ESP32 pin only switches the MOSFET; it must NOT power the pump directly.

from machine import Pin
import time


class Pump:
    def __init__(self, pin, max_seconds=10, active_high=True):
        # active_high=True  -> MOSFET gate (1 = pump on)
        # active_high=False -> relay module with active-LOW input (0 = pump on)
        self.on_level = 1 if active_high else 0
        self.off_level = 1 - self.on_level
        # Start at the OFF level so the pump is off the moment the board boots
        self.pin = Pin(pin, Pin.OUT, value=self.off_level)
        self.max_seconds = max_seconds

    def on(self):
        self.pin.value(self.on_level)

    def off(self):
        self.pin.value(self.off_level)

    def pulse(self, seconds=10):
        """Run the pump for `seconds`, clamped to a safe range. Always turns it off."""
        seconds = max(0.5, min(self.max_seconds, float(seconds)))
        try:
            self.on()
            time.sleep_ms(int(seconds * 1000))
        finally:
            self.off()
        return seconds
