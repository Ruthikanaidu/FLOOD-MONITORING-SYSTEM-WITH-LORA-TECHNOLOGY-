from machine import Pin, SPI
from time import sleep
import ujson as json
import sys
from core import ULoRa

spi = SPI(1, baudrate=5000000, polarity=0, phase=0,
          sck=Pin(5), mosi=Pin(27), miso=Pin(19))
pins = {"ss": 14, "reset": 32, "dio0": 33}

lora = ULoRa(spi, pins)
print("✅ LoRa RX Ready")

def send_to_usb_data(line):
    sys.stdout.write("DATA:" + line + "\n")

while True:
    try:
        if lora.received_packet():
            pl = lora.read_payload()
            if not pl:
                sleep(0.2)
                continue
            
            if isinstance(pl, bytes):
                try: s = pl.decode("utf-8")
                except: s = str(pl)
            else:
                s = str(pl)

            try:
                obj = json.loads(s)
                s = json.dumps(obj)
            except:
                s = s.strip()

            print("📩 RX ->", s)
            send_to_usb_data(s)

        sleep(0.2)

    except Exception as e:
        print("⚠ RX error:", e)
        sleep(0.5)