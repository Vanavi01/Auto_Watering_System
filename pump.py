# pump.py - drives the 5 V pump through a logic-level MOSFET (or relay module).
# The ESP32 pin only switches the MOSFET; it must NOT power the pump directly.

from machine import Pin
import time


class Pump:
    def __init__(self, pin, max_seconds=10):
        # value=0 makes sure the pump is off the moment the board boots
        self.pin = Pin(pin, Pin.OUT, value=0)
        self.max_seconds = max_seconds

    def off(self):
        self.pin.value(0)

    def pulse(self, seconds=3):
        """Run the pump for `seconds`, clamped to a safe range. Always turns it off."""
        seconds = max(0.5, min(self.max_seconds, float(seconds)))
        try:
            self.pin.value(1)
            time.sleep_ms(int(seconds * 1000))
        finally:
            self.pin.value(0)
        return seconds
