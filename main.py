# main.py - ESP32 plant waterer (MicroPython)
#
# - Connects to WiFi and to an MQTT broker
# - Listens for commands from the web page (plant type, water now, check, calibrate)
# - Every hour: reads the soil and runs the pump for a few seconds if the plant is dry
# - Every 10 minutes: takes a status-only reading so hand-watering shows up in the app
#
# If "from umqtt.simple import MQTTClient" fails, connect to WiFi in the REPL and run:
#   import mip; mip.install("umqtt.simple")

import time
import json
import network
import machine
import ubinascii
import secrets

try:
    from umqtt.simple import MQTTClient
except ImportError:
    # Upload umqtt/simple.py to the board's /lib/umqtt/ folder (see README / Thonny:
    # View > Files, right-click the file > "Upload to /lib/umqtt").
    raise SystemExit("Missing library: upload umqtt/simple.py to /lib/umqtt/ on the board")

from sensor import MoistureSensor
from pump import Pump

# ---------------- hardware + timing settings ----------------
SENSOR_SDA = 8               # STEMMA soil sensor SDA -> GPIO8 (default S3 I2C)
SENSOR_SCL = 9               # STEMMA soil sensor SCL -> GPIO9 (default S3 I2C)
SENSOR_ADDR = 0x36           # I2C address (0x36 default; 0x37-0x39 via solder jumpers)
PUMP_PIN = 4                  # GPIO4 -> MOSFET gate / relay IN (same as test_pump.py)
PUMP_ACTIVE_HIGH = True       # True = MOSFET (1 = on), False = active-LOW relay (0 = on)
TEST_MODE = False              # True = check every minute and ignore the cooldown (testing only!)
CHECK_INTERVAL_S = 60 if TEST_MODE else 3600   # auto-water decision: 1 min test / 1 hour normal
REPORT_INTERVAL_S = 600       # status-only reading every 10 minutes
FIRST_CHECK_DELAY_S = 60      # first auto check one minute after boot
MAX_AUTO_PULSES_PER_DAY = 6   # safety cap in case the sensor falls out of the pot
NET_RETRY_S = 15              # wait between WiFi/MQTT reconnect attempts
SETTINGS_FILE = "settings.json"
FW_VERSION = "1.0"

BASE = "plantwater/" + secrets.DEVICE_ID + "/"
T_CMD = BASE + "cmd"          # web page -> ESP32
T_STATE = BASE + "state"      # ESP32 -> web page (retained)
T_ONLINE = BASE + "online"    # "online" / "offline" (retained, last will)

DEFAULTS = {
    "plant": "pothos",
    "name": "Pothos",
    "dry_below": 35,      # water when moisture % drops below this
    "wet_above": 80,      # flag as overwatered above this
    "cooldown_h": 4,      # minimum hours between automatic waterings
    "pulse_s": 10,         # pump run time per watering
    "auto": True,
    "cal_dry": 350,       # raw reading in dry air (capacitive: higher = wetter)
    "cal_wet": 1000,      # raw reading in a cup of water
    "last_watered": 0,
    "last_reason": "",
}

# MicroPython ports may count time from 2000 instead of 1970. Normalise to Unix time.
EPOCH_OFFSET = 946684800 if time.gmtime(0)[0] == 2000 else 0


def now():
    return time.time() + EPOCH_OFFSET


# ---------------- settings storage ----------------
def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass  # first boot or corrupt file: use defaults
    # Calibrations saved for the old analog probe (tens of thousands, inverted) don't apply
    if s["cal_dry"] > 5000 or s["cal_wet"] > 5000 or s["cal_dry"] >= s["cal_wet"]:
        s["cal_dry"] = DEFAULTS["cal_dry"]
        s["cal_wet"] = DEFAULTS["cal_wet"]
    return s


def save_settings():
    try:
        with open(SETTINGS_FILE, "w") as f:
            json.dump(settings, f)
    except OSError as e:
        print("Could not save settings:", e)


settings = load_settings()
sensor = MoistureSensor(SENSOR_SDA, SENSOR_SCL, SENSOR_ADDR, settings["cal_dry"], settings["cal_wet"])
pump = Pump(PUMP_PIN, active_high=PUMP_ACTIVE_HIGH)
pump.off()

wlan = network.WLAN(network.STA_IF)
client = None
time_synced = False
pending = []          # commands received from the web page, handled in the main loop
auto_times = []       # time.time() of each automatic watering, for the daily cap
reading = {"raw": None, "moisture": None, "health": "unknown", "read_at": 0}
boot_time = time.time()
next_check = 0
next_report = 0
next_net_try = 0
last_ping = 0


# ---------------- networking ----------------
def ensure_wifi():
    if wlan.isconnected():
        return
    print("Connecting to WiFi", secrets.WIFI_SSID)
    wlan.active(True)
    wlan.connect(secrets.WIFI_SSID, secrets.WIFI_PASSWORD)
    t0 = time.ticks_ms()
    while not wlan.isconnected():
        if time.ticks_diff(time.ticks_ms(), t0) > 20000:
            raise OSError("WiFi connection timed out")
        time.sleep_ms(250)
    print("WiFi connected:", wlan.ifconfig()[0])


def sync_time():
    global time_synced
    try:
        import ntptime
        ntptime.settime()  # sets the clock to UTC
        time_synced = True
        print("Clock synced")
    except Exception as e:
        print("NTP sync failed:", e)


def on_message(topic, msg):
    try:
        cmd = json.loads(msg)
        if isinstance(cmd, dict) and len(pending) < 10:
            pending.append(cmd)
    except ValueError:
        print("Ignored message that isn't JSON:", msg)


def ensure_mqtt():
    global client, last_ping
    if client is not None:
        return
    cid = "esp32-plant-" + ubinascii.hexlify(machine.unique_id()).decode()
    c = MQTTClient(cid, secrets.MQTT_BROKER, port=secrets.MQTT_PORT, keepalive=60)
    c.set_callback(on_message)
    c.set_last_will(T_ONLINE, b"offline", retain=True)
    c.connect()
    c.subscribe(T_CMD)
    c.publish(T_ONLINE, b"online", retain=True)
    client = c
    last_ping = time.time()
    print("MQTT connected, listening on", T_CMD)


def drop_connection():
    global client
    if client is not None:
        try:
            client.disconnect()
        except Exception:
            pass
    client = None


def publish_state(note=""):
    if client is None:
        return
    h = hours_since_watered()
    state = {
        "fw": FW_VERSION,
        "plant": settings["plant"],
        "name": settings["name"],
        "dry_below": settings["dry_below"],
        "wet_above": settings["wet_above"],
        "cooldown_h": settings["cooldown_h"],
        "pulse_s": settings["pulse_s"],
        "auto": settings["auto"],
        "moisture": reading["moisture"],
        "raw": reading["raw"],
        "health": reading["health"],
        "read_at": reading["read_at"],
        "last_watered": settings["last_watered"],
        "last_reason": settings["last_reason"],
        "hours_since_watered": None if h is None else round(h, 1),
        "auto_pulses_24h": auto_pulses_last_24h(),
        "max_auto_pulses": MAX_AUTO_PULSES_PER_DAY,
        "next_check_in_s": max(0, next_check - time.time()),
        "cal_dry": settings["cal_dry"],
        "cal_wet": settings["cal_wet"],
        "time_synced": time_synced,
        "time": now(),
        "uptime_s": time.time() - boot_time,
        "note": note,
    }
    try:
        client.publish(T_STATE, json.dumps(state), retain=True)
    except OSError as e:
        print("Publish failed:", e)
        drop_connection()


# ---------------- plant logic ----------------
def take_reading():
    raw = sensor.read_raw()
    if sensor.looks_disconnected(raw):
        pct, health = None, "sensor_error"
    else:
        pct = sensor.to_percent(raw)
        if pct is None:
            health = "sensor_error"      # bad calibration (wet <= dry)
        elif pct < settings["dry_below"]:
            health = "dry"
        elif pct > settings["wet_above"]:
            health = "wet"
        else:
            health = "ok"
    reading.update(raw=raw, moisture=pct, health=health, read_at=now())
    print("Moisture:", pct, "% raw:", raw, "->", health)
    return reading


def hours_since_watered():
    lw = settings["last_watered"]
    if not lw:
        return None
    d = now() - lw
    if d < 0:            # clock not synced this boot; can't tell
        return None
    return d / 3600


def auto_pulses_last_24h():
    cutoff = time.time() - 86400
    auto_times[:] = [t for t in auto_times if t > cutoff]
    return len(auto_times)


def water(reason):
    print("Watering (%s) for %s s" % (reason, settings["pulse_s"]))
    pump.pulse(settings["pulse_s"])
    settings["last_watered"] = now()
    settings["last_reason"] = reason
    if reason == "auto":
        auto_times.append(time.time())
    save_settings()


def auto_check():
    r = take_reading()
    if not settings["auto"]:
        note = "Automatic watering is paused."
    elif r["health"] == "sensor_error":
        note = "Sensor not responding, so the pump was skipped. Check the I2C wiring."
    elif r["health"] != "dry":
        note = "Hourly check: no water needed."
    else:
        h = hours_since_watered()
        if not TEST_MODE and h is not None and h < settings["cooldown_h"]:
            note = "Soil is dry, but the last watering is still soaking in."
        elif auto_pulses_last_24h() >= MAX_AUTO_PULSES_PER_DAY:
            note = "Soil is still dry after the daily pump limit. Check the tank and tubing."
        else:
            water("auto")
            note = "Soil was dry, so the plant was watered."
    publish_state(note)


def handle_command(cmd):
    global next_check
    action = cmd.get("action")
    print("Command:", cmd)

    if action == "status":
        take_reading()
        publish_state("Fresh reading taken.")

    elif action == "water":
        water("manual")
        take_reading()
        publish_state("Watered by hand from the app.")

    elif action == "set_plant":
        try:
            dry = int(cmd["dry_below"])
            wet = int(cmd["wet_above"])
            cool = float(cmd.get("cooldown_h", 4))
            pulse = float(cmd.get("pulse_s", 10))
        except (KeyError, ValueError, TypeError):
            publish_state("Plant settings were incomplete, so nothing changed.")
            return
        if not (0 <= dry < wet <= 100):
            publish_state("Thresholds must satisfy 0 <= water-below < too-wet-above <= 100.")
            return
        settings["plant"] = str(cmd.get("plant", "custom"))[:24]
        settings["name"] = str(cmd.get("name", "Custom plant"))[:40]
        settings["dry_below"] = dry
        settings["wet_above"] = wet
        settings["cooldown_h"] = max(0.5, min(336, cool))
        settings["pulse_s"] = max(1, min(10, pulse))
        save_settings()
        take_reading()
        publish_state("Now caring for: " + settings["name"] + ".")

    elif action == "set_auto":
        settings["auto"] = bool(cmd.get("auto", True))
        save_settings()
        publish_state("Automatic watering " + ("on." if settings["auto"] else "paused."))

    elif action == "calibrate":
        which = cmd.get("which")
        raw = sensor.read_raw()
        if raw is None:
            publish_state("Sensor not responding on I2C. Check the wiring.")
            return
        if which == "dry":
            settings["cal_dry"] = raw
        elif which == "wet":
            settings["cal_wet"] = raw
        else:
            return
        sensor.set_calibration(settings["cal_dry"], settings["cal_wet"])
        save_settings()
        take_reading()
        note = "Recorded %s reading: %d." % (which, raw)
        if settings["cal_wet"] - settings["cal_dry"] < 200:
            note += " Dry and wet readings are very close; record both again."
        publish_state(note)

    elif action == "check_now":
        next_check = time.time()  # runs the hourly logic on the next loop pass


# ---------------- main loop ----------------
def main():
    global next_check, next_report, next_net_try, last_ping

    try:
        ensure_wifi()
        sync_time()
    except OSError as e:
        print("Starting without network:", e)

    next_check = time.time() + FIRST_CHECK_DELAY_S
    take_reading()

    while True:
        t = time.time()

        # 1) Keep the network link alive. Watering keeps working even if this fails.
        if client is None and t >= next_net_try:
            try:
                ensure_wifi()
                if not time_synced:
                    sync_time()
                ensure_mqtt()
                publish_state("Device connected.")
            except OSError as e:
                print("Network problem:", e)
                drop_connection()
                next_net_try = t + NET_RETRY_S

        if client is not None:
            try:
                client.check_msg()
                if t - last_ping >= 30:
                    client.ping()
                    last_ping = t
            except OSError as e:
                print("MQTT dropped:", e)
                drop_connection()
                next_net_try = t + 2

        # 2) Commands from the web page (manual watering overrides the schedule)
        while pending:
            handle_command(pending.pop(0))

        # 3) Scheduled work
        t = time.time()
        if t >= next_check:
            next_check = t + CHECK_INTERVAL_S
            next_report = t + REPORT_INTERVAL_S
            auto_check()
        elif t >= next_report:
            next_report = t + REPORT_INTERVAL_S
            take_reading()
            publish_state()

        time.sleep_ms(200)


try:
    main()
except KeyboardInterrupt:
    pump.off()
    print("Stopped by user")
except Exception as e:
    pump.off()
    print("Crashed:", e, "- restarting in 10 s")
    time.sleep(10)
    machine.reset()
