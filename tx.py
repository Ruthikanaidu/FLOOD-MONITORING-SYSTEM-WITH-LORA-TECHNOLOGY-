# ESP32 + LoRa + DHT11 + HC-SR04 + BMP280 TX Code

from machine import Pin, SPI, I2C
from time import sleep, time
import ujson as json
import dht
from core import ULoRa
from hcsr04 import HCSR04
from bmp280 import BMP280

# ---------------- LoRa Setup ----------------
spi = SPI(1, baudrate=5000000, polarity=0, phase=0,
          sck=Pin(5), mosi=Pin(27), miso=Pin(19))
pins = {"ss": 14, "reset": 32, "dio0": 33}
lora = ULoRa(spi, pins)

print("\n🌐 LoRa TX Started...\n")

NODE_ID = "node_tx01"
AREA_ID = "zone_1"
SEND_INTERVAL = 10  # seconds

# ---------------- Sensors ----------------
dht_sensor = dht.DHT11(Pin(4))   # ✅ Correct pin for DHT11
ultra = HCSR04(trigger_pin=13, echo_pin=15)  # ✅ Correct ultrasonic pins

try:
    i2c = I2C(scl=Pin(22), sda=Pin(21))
    bmp = BMP280(i2c)
    bmp_ok = True
    print("✅ BMP280 OK")
except:
    bmp_ok = False
    bmp = None
    print("⚠ BMP280 Not detected")

def read_dht():
    try:
        dht_sensor.measure()
        return round(dht_sensor.temperature(),1), round(dht_sensor.humidity(),1)
    except:
        return None, None

def read_ultrasonic():
    try:
        dist = ultra.distance_mm() / 1000.0
        if 0.02 <= dist <= 4.0:
            sensor_height = 2.0 
            water = sensor_height - dist
            if water < 0: water = 0
            return round(water, 3)
        return None
    except:
        return None

def read_bmp():
    if not bmp_ok:
        return None, None
    try:
        return round(bmp.temperature,1), round(bmp.pressure,2)
    except:
        return None, None

while True:
    t,h = read_dht()
    w = read_ultrasonic()
    tb,p = read_bmp()

    payload = {
        "node": NODE_ID, "area_id": AREA_ID, "ts": int(time())
    }
    if t is not None: payload["temperature_c"] = t
    if h is not None: payload["humidity_pct"] = h
    if w is not None: payload["water_height_m"] = w
    if tb is not None: payload["temperature_bmp_c"] = tb
    if p is not None: payload["pressure_hpa"] = p

    msg = json.dumps(payload)
    print("📤 TX ->", msg)
    
    try:
        lora.println(msg)
    except:
        print("⚠ LoRa TX Failed")

    sleep(SEND_INTERVAL)