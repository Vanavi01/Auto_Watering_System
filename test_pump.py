"""
test_system.py - end-to-end test: the sensor reads, the pump obeys

Everything is live: the probe measures the soil, and the pump switches on
whenever the raw ADC value is above the threshold. Once per second.

  raw > 3500  ->  pump ON   (reading is drier than the threshold)
  raw <= 3500 ->  pump OFF

Use it with the probe in a glass of water and then in dry air: the pump must
follow within one second each way. Push the probe into damp soil and watch the
number to pick a real threshold for main.py.

Wiring is the same as main.py: sensor AOUT -> GPIO4, MOSFET gate -> GPIO5.

  Stop it with the Thonny Stop button. The pump is forced off on every exit
  path, including a crash or Ctrl-C.
"""

import sys
import time
from machine import Pin, ADC

# ==========================================================================
#  SETTINGS
# ==========================================================================

SENSOR_PIN = 4          # sensor AOUT -> GPIO4 (ADC1, safe with Wi-Fi)
PUMP_PIN = 15            # MOSFET gate / relay IN -> GPIO15
PUMP_ON = 1             # 1 = active HIGH (MOSFET), 0 = active LOW (relay)

DRY_RAW = 3500          # pump runs when the raw reading is ABOVE this
LOOP_SEC = 1            # update and decide once per second

SAMPLE_COUNT = 5        # readings averaged per measurement
SAMPLE_GAP_MS = 10      # delay between those readings

# ==========================================================================
#  HARDWARE
# ==========================================================================

adc = ADC(Pin(SENSOR_PIN))
try:
    adc.atten(ADC.ATTN_11DB)
    adc.width(ADC.WIDTH_12BIT)
except AttributeError:
    pass  # newer MicroPython versions use the defaults already

pump = Pin(PUMP_PIN, Pin.OUT, value=0 if PUMP_ON else 1)

START_MS = time.ticks_ms()

# ==========================================================================
#  HELPERS
# ==========================================================================

on_seconds = 0


def log(message):
    print("[%6.1fs] %s" % (time.ticks_diff(time.ticks_ms(), START_MS) / 1000, message))


def pump_set(on):
    level = PUMP_ON if on else 1 - PUMP_ON
    pump.value(level)


def read_raw():
    """Average the middle readings so one spike cannot flip the pump."""
    values = []
    for _ in range(SAMPLE_COUNT):
        values.append(adc.read())
        time.sleep_ms(SAMPLE_GAP_MS)

    values.sort()
    trim = len(values) // 4
    kept = values[trim:len(values) - trim] or values
    return sum(kept) // len(kept)


def run():
    global on_seconds

    log("system test: sensor GPIO%d, pump GPIO%d, threshold raw > %d"
        % (SENSOR_PIN, PUMP_PIN, DRY_RAW))
    log("updating once per second - put the probe in water, then in air")

    was_on = None

    while True:
        cycle_start = time.ticks_ms()

        raw = read_raw()
        on = raw > DRY_RAW
        pump_set(on)

        if on:
            on_seconds += 1

        # Say so when the pump changes state, so a threshold that sits on the
        # edge is obvious instead of looking like random behaviour.
        if on != was_on:
            log("pump %s" % ("ON" if on else "OFF"))
            was_on = on

        log("raw %4d  %-3s  pump %s"
            % (raw, "dry" if on else "wet", "ON " if on else "OFF"))

        # Keep the cycle at LOOP_SEC even if the sensor was slow.
        elapsed = time.ticks_diff(time.ticks_ms(), cycle_start)
        wait_ms = LOOP_SEC * 1000 - elapsed
        if wait_ms > 0:
            time.sleep_ms(wait_ms)


try:
    run()
except KeyboardInterrupt:
    print("\nstopped by user")
except Exception as exc:
    print("error:", exc)
finally:
    pump_set(False)
    print("pump off - exiting. Pump was on for about %ds." % on_seconds)
    sys.exit(0)

