# flood_dashboard_weather.py
"""
Flood Monitor Dashboard — Beautified + Weather API integration
- Metric cards (Temp / Humidity / Pressure / Water / Last update)
- Live weather cards (outside temp / humidity / pressure / condition)
- Live matplotlib plots (Temperature, Humidity)
- Live scrolling log, CSV logging (includes weather columns)
- Serial connect / disconnect, auto-refresh ports
- Background weather fetch (every 5 minutes) using WeatherAPI (current.json)
"""

import customtkinter as ctk
import threading
import serial
import serial.tools.list_ports
import json
import time
from datetime import datetime
import os
import queue
from collections import deque
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import tkinter.scrolledtext as scrolledtext
import platform
import requests

# ---------------------------- config ----------------------------
SERIAL_BAUD = 115200
SERIAL_TIMEOUT = 0.2
DATA_WINDOW = 60  # number of samples to keep in plots
CSV_FILENAME = "flood_data.csv"
WEATHER_POLL_INTERVAL_SECONDS = 300  # 5 minutes
# -----------------------------------------------------------------

# ---------------------------- Weather client ----------------------------
class WeatherAPIClient:
    """
    Minimal WeatherAPI.com current weather client.
    You may supply API key via GUI. If not supplied or call fails,
    weather methods will return None.
    """
    BASE_URL = "http://api.weatherapi.com/v1/current.json"

    def __init__(self, api_key=None):
        self.api_key = api_key

    def set_key(self, key):
        self.api_key = key

    def get_current(self, location):
        if not self.api_key or not location:
            return None, "No API key or location"
        try:
            params = {"key": self.api_key, "q": location, "aqi": "no"}
            resp = requests.get(self.BASE_URL, params=params, timeout=8)
            data = resp.json()
            if resp.status_code == 200 and "current" in data:
                cur = data["current"]
                return {
                    "temperature": cur.get("temp_c"),
                    "humidity": cur.get("humidity"),
                    "pressure": cur.get("pressure_mb"),
                    "rain_1h": cur.get("precip_mm"),
                    "description": cur.get("condition", {}).get("text")
                }, None
            else:
                # try extract error message
                err = data.get("error", {}).get("message", f"HTTP {resp.status_code}")
                return None, err
        except Exception as e:
            return None, str(e)

# ---------------------------- helper classes ----------------------------
class DataLogger:
    def __init__(self, filename=CSV_FILENAME):
        self.filename = filename
        if not os.path.exists(self.filename):
            df = pd.DataFrame(columns=[
                'timestamp', 'area_id', 'node_id', 'temperature', 'humidity', 'pressure', 'water_level',
                'weather_temp', 'weather_humidity', 'weather_pressure', 'weather_rain_1h', 'weather_desc'
            ])
            df.to_csv(self.filename, index=False)

    def append(self, record, weather_data=None):
        if not record:
            return
        row = {
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'area_id': record.get('area_id'),
            'node_id': record.get('node') or record.get('node_id'),
            'temperature': record.get('temperature_c') if record.get('temperature_c') is not None else record.get('temperature'),
            'humidity': record.get('humidity_pct') if record.get('humidity_pct') is not None else record.get('humidity'),
            'pressure': record.get('pressure_hpa') if record.get('pressure_hpa') is not None else record.get('pressure'),
            'water_level': record.get('water_height_m') or record.get('water_height') or record.get('water_level'),
            'weather_temp': weather_data.get('temperature') if weather_data else None,
            'weather_humidity': weather_data.get('humidity') if weather_data else None,
            'weather_pressure': weather_data.get('pressure') if weather_data else None,
            'weather_rain_1h': weather_data.get('rain_1h') if weather_data else None,
            'weather_desc': weather_data.get('description') if weather_data else None
        }
        try:
            pd.DataFrame([row]).to_csv(self.filename, mode='a', header=False, index=False)
        except Exception:
            # if writing fails, ignore silently (app shouldn't crash)
            pass


class SerialReaderThread(threading.Thread):
    """
    Thread that reads lines from serial and puts parsed dict into queue.
    Accepts lines starting with "DATA:" + JSON, or raw JSON.
    """
    def __init__(self, port, out_queue, on_error=None):
        super().__init__(daemon=True)
        self.port = port
        self.out_queue = out_queue
        self.on_error = on_error
        self._stop_event = threading.Event()
        self.ser = None

    def run(self):
        try:
            self.ser = serial.Serial(self.port, SERIAL_BAUD, timeout=SERIAL_TIMEOUT)
        except Exception as e:
            if self.on_error:
                self.on_error(f"Serial open error: {e}")
            return

        while not self._stop_event.is_set():
            try:
                raw = self.ser.readline().decode(errors='ignore').strip()
                if not raw:
                    continue
                if raw.startswith("DATA:"):
                    payload = raw[5:]
                else:
                    payload = raw
                # try parse JSON
                try:
                    obj = json.loads(payload)
                    self.out_queue.put(obj)
                except Exception:
                    # if not JSON, put raw string as debug
                    self.out_queue.put({"_raw": raw})
            except Exception as e:
                if self.on_error:
                    self.on_error(str(e))
                time.sleep(0.2)

        # close serial
        try:
            if self.ser and self.ser.is_open:
                self.ser.close()
        except:
            pass

    def stop(self):
        self._stop_event.set()

# ---------------------------- UI / App ----------------------------
class FloodDashboard(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Flood Monitor — Beautified + Weather")
        self.geometry("1200x820")
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")

        # state
        self.serial_thread = None
        self.queue = queue.Queue()
        self.logger = DataLogger()
        self.latest_record = None
        self.last_update = None

        # plotting buffers
        self.time_buf = deque(maxlen=DATA_WINDOW)
        self.temp_buf = deque(maxlen=DATA_WINDOW)
        self.hum_buf = deque(maxlen=DATA_WINDOW)
        self.wh_buf = deque(maxlen=DATA_WINDOW)

        # weather
        self.weather_client = WeatherAPIClient(api_key=None)
        self.weather_data = None

        # simulator refs
        self._sim_thread = None
        self._sim_stop = None

        # build UI
        self._build_header()
        self._build_left_controls()
        self._build_center_cards_and_plots()
        self._build_right_log_panel()

        # periodic tasks
        self.after(500, self._process_queue)
        self.after(1000, self._refresh_ports)
        self.after(1000, self._refresh_plots)
        # start weather polling loop (non-blocking; user must set API key in GUI)
        self.after(2000, self._schedule_weather_fetch)

    # ---------------- UI building ----------------
    def _build_header(self):
        header = ctk.CTkFrame(self, height=60)
        header.pack(fill="x", padx=12, pady=(12, 6))
        title = ctk.CTkLabel(header, text="Flood Monitor", font=ctk.CTkFont(size=20, weight="bold"))
        title.pack(side="left", padx=(12, 6))
        subtitle = ctk.CTkLabel(header, text="Live LoRa → USB serial  •  Clean monochrome dashboard", font=ctk.CTkFont(size=12))
        subtitle.pack(side="left")
        # status on right
        self.conn_status = ctk.CTkLabel(header, text="Disconnected", font=ctk.CTkFont(size=12))
        self.conn_status.pack(side="right", padx=12)

    def _build_left_controls(self):
        left = ctk.CTkFrame(self, width=260, height=720)
        left.place(x=12, y=90)

        ctk.CTkLabel(left, text="Serial & Weather Controls", font=ctk.CTkFont(size=16, weight="bold")).pack(pady=(12,6))

        # serial port controls
        self.port_var = ctk.StringVar()
        ports = self._list_serial_ports()
        self.port_menu = ctk.CTkOptionMenu(left, values=ports, variable=self.port_var, width=200)
        self.port_menu.pack(pady=(6,8))
        self.btn_refresh_ports = ctk.CTkButton(left, text="Refresh ports", command=self._refresh_ports)
        self.btn_refresh_ports.pack(pady=4)
        self.btn_connect = ctk.CTkButton(left, text="Connect", command=self._toggle_connection)
        self.btn_connect.pack(pady=(8, 12))

        # sampling speed
        ctk.CTkLabel(left, text="Sampling interval (s)", font=ctk.CTkFont(size=12)).pack(pady=(6,2))
        self.interval_entry = ctk.CTkEntry(left, placeholder_text="1 (default)", width=120)
        self.interval_entry.pack(pady=(2,6))
        self.interval_entry.insert(0, "1")

        # simulation mode
        self.sim_var = ctk.BooleanVar(value=False)
        self.sim_chk = ctk.CTkCheckBox(left, text="Simulate data (no serial)", variable=self.sim_var, command=self._on_sim_toggle)
        self.sim_chk.pack(pady=(6,8))

        # Weather controls: API key + location + fetch now
        ctk.CTkLabel(left, text="Weather API (WeatherAPI.com)", font=ctk.CTkFont(size=12, weight="bold")).pack(pady=(12,6))
        self.api_entry = ctk.CTkEntry(left, placeholder_text="API key", width=220)
        self.api_entry.pack(pady=(2,6))
        self.location_entry = ctk.CTkEntry(left, placeholder_text="Location (city or lat,lng)", width=220)
        self.location_entry.pack(pady=(2,6))
        self.location_entry.insert(0, "Vijayawada")
        ctk.CTkButton(left, text="Set & Fetch Now", command=self._on_set_weather).pack(pady=(6,6))

        # quick actions
        ctk.CTkButton(left, text="Clear Log", command=self._clear_log).pack(pady=(12,6))
        ctk.CTkButton(left, text="Open CSV", command=self._open_csv).pack(pady=(6,8))

    def _build_center_cards_and_plots(self):
        center = ctk.CTkFrame(self, width=680, height=720)
        center.place(x=292, y=90)

        # metric cards
        cards_frame = ctk.CTkFrame(center)
        cards_frame.pack(fill="x", padx=8, pady=(8, 10))

        pad = 8
        self.temp_card = self._make_card(cards_frame, "Temperature", "-- °C")
        self.temp_card.pack(side="left", padx=pad)
        self.hum_card = self._make_card(cards_frame, "Humidity", "-- %")
        self.hum_card.pack(side="left", padx=pad)
        self.pres_card = self._make_card(cards_frame, "Pressure", "-- hPa")
        self.pres_card.pack(side="left", padx=pad)
        self.wh_card = self._make_card(cards_frame, "Water Height", "-- m")
        self.wh_card.pack(side="left", padx=pad)
        self.update_card = self._make_card(cards_frame, "Last update", "--")
        self.update_card.pack(side="left", padx=pad)

        # Weather cards (below metrics)
        weather_frame = ctk.CTkFrame(center)
        weather_frame.pack(fill="x", padx=8, pady=(4, 10))

        self.weather_temp_card = self._make_card(weather_frame, "Outside Temp", "-- °C")
        self.weather_temp_card.pack(side="left", padx=6)
        self.weather_hum_card = self._make_card(weather_frame, "Outside Humidity", "-- %")
        self.weather_hum_card.pack(side="left", padx=6)
        self.weather_pres_card = self._make_card(weather_frame, "Outside Pressure", "-- hPa")
        self.weather_pres_card.pack(side="left", padx=6)
        self.weather_desc_card = self._make_card(weather_frame, "Condition", "--")
        self.weather_desc_card.pack(side="left", padx=6)

        # plots area (two stacked plots)
        plots_frame = ctk.CTkFrame(center)
        plots_frame.pack(fill="both", expand=True, padx=8, pady=(6,12))

        # Temperature plot
        temp_plot_frame = ctk.CTkFrame(plots_frame)
        temp_plot_frame.pack(fill="both", expand=True, padx=4, pady=4)
        self.fig_temp, self.ax_temp = plt.subplots(figsize=(6,2.2))
        self.ax_temp.set_title("Temperature (°C)")
        self.ax_temp.set_xlabel("Time (s)")
        self.ax_temp.set_ylabel("°C")
        self.fig_temp.tight_layout()
        self.canvas_temp = FigureCanvasTkAgg(self.fig_temp, master=temp_plot_frame)
        self.canvas_temp.get_tk_widget().pack(fill="both", expand=True)

        # Humidity plot
        hum_plot_frame = ctk.CTkFrame(plots_frame)
        hum_plot_frame.pack(fill="both", expand=True, padx=4, pady=4)
        self.fig_hum, self.ax_hum = plt.subplots(figsize=(6,2.2))
        self.ax_hum.set_title("Humidity (%)")
        self.ax_hum.set_xlabel("Time (s)")
        self.ax_hum.set_ylabel("%")
        self.fig_hum.tight_layout()
        self.canvas_hum = FigureCanvasTkAgg(self.fig_hum, master=hum_plot_frame)
        self.canvas_hum.get_tk_widget().pack(fill="both", expand=True)

    def _build_right_log_panel(self):
        right = ctk.CTkFrame(self, width=228, height=720)
        right.place(x=984, y=90)

        ctk.CTkLabel(right, text="Live Log", font=ctk.CTkFont(size=16, weight="bold")).pack(pady=(8,4))
        self.log_widget = scrolledtext.ScrolledText(right, width=28, height=45, state='disabled', wrap='none', bg='#1e1e1e', fg='white')
        self.log_widget.pack(fill="both", expand=True, padx=8, pady=(4,12))

    # small helper to create card
    def _make_card(self, parent, title, value):
        f = ctk.CTkFrame(parent, corner_radius=8)
        ctk.CTkLabel(f, text=title, font=ctk.CTkFont(size=12)).pack(padx=12, pady=(10,2))
        lbl = ctk.CTkLabel(f, text=value, font=ctk.CTkFont(size=16, weight="bold"))
        lbl.pack(padx=12, pady=(0,10))
        f.value_label = lbl
        return f

    # ---------------- actions ----------------
    def _list_serial_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        if not ports:
            # common defaults for user convenience
            return ["COM3", "/dev/ttyUSB0", "/dev/ttyACM0"]
        return ports

    def _refresh_ports(self):
        try:
            ports = self._list_serial_ports()
            menu_values = ports
            current = self.port_var.get()
            self.port_menu.configure(values=menu_values)
            if current not in menu_values:
                self.port_var.set(menu_values[0] if menu_values else "")
        except Exception as e:
            self._log(f"Port refresh error: {e}")
        self.after(3000, self._refresh_ports)

    def _toggle_connection(self):
        # disconnect existing serial thread
        if self.serial_thread and self.serial_thread.is_alive():
            self._log("Disconnecting from serial...")
            try:
                self.serial_thread.stop()
            except Exception:
                pass
            self.serial_thread = None
            self.conn_status.configure(text="Disconnected")
            self.btn_connect.configure(text="Connect")
            return

        # stop simulator if running
        if self._sim_thread:
            self._stop_simulator()
            self.conn_status.configure(text="Simulation stopped")
            self.btn_connect.configure(text="Connect")
            self._log("Simulation stopped")
            return

        if self.sim_var.get():
            self._start_simulator()
            self.conn_status.configure(text="Simulation running")
            self.btn_connect.configure(text="Stop")
            self._log("Simulation started")
            return

        port = self.port_var.get()
        if not port:
            self._log("No serial port selected")
            return

        try:
            self.serial_thread = SerialReaderThread(port, self.queue, on_error=self._on_serial_error)
            self.serial_thread.start()
            self.conn_status.configure(text=f"Connected ({port})")
            self.btn_connect.configure(text="Disconnect")
            self._log(f"Connected to {port}")
        except Exception as e:
            self._log(f"Failed to start serial thread: {e}")

    def _on_serial_error(self, msg):
        self._log(f"[Serial Error] {msg}")
        self.conn_status.configure(text="Serial error")

    def _on_sim_toggle(self):
        if self.sim_var.get():
            self._log("Simulation enabled (use Connect to start)")
        else:
            self._log("Simulation disabled")

    # ---------------- logging ----------------
    def _log(self, text):
        ts = datetime.now().strftime("%H:%M:%S")
        message = f"[{ts}] {text}\n"
        try:
            self.log_widget.configure(state='normal')
            self.log_widget.insert('end', message)
            self.log_widget.yview_moveto(1.0)
            self.log_widget.configure(state='disabled')
        except Exception:
            # if logging to UI fails, print to console as fallback
            print(message, end="")

    def _clear_log(self):
        self.log_widget.configure(state='normal')
        self.log_widget.delete('1.0', 'end')
        self.log_widget.configure(state='disabled')

    def _open_csv(self):
        try:
            path = os.path.abspath(CSV_FILENAME)
            system = platform.system()
            if system == 'Windows':
                os.startfile(path)
            elif system == 'Darwin':
                os.system(f"open '{path}'")
            else:
                os.system(f"xdg-open '{path}'")
        except Exception as e:
            self._log(f"Open CSV failed: {e}")

    # ---------------- weather integration ----------------
    def _on_set_weather(self):
        key = self.api_entry.get().strip()
        loc = self.location_entry.get().strip()
        if key:
            self.weather_client.set_key(key)
            self._log("Weather API key set.")
        if loc:
            self._log(f"Weather location set to: {loc}")
        # immediate fetch
        self._fetch_weather_async()

    def _schedule_weather_fetch(self):
        # run initial fetch only if API key set
        if self.weather_client.api_key:
            self._fetch_weather_async()
        # schedule next poll
        self.after(WEATHER_POLL_INTERVAL_SECONDS * 1000, self._schedule_weather_fetch)

    def _fetch_weather_async(self):
        """Fetch weather in background thread and update UI when done."""
        loc = self.location_entry.get().strip()
        key = self.api_entry.get().strip()
        if key and key != self.weather_client.api_key:
            self.weather_client.set_key(key)
        if not self.weather_client.api_key or not loc:
            self._log("Weather fetch skipped: API key or location not provided.")
            return

        def worker():
            data, err = self.weather_client.get_current(loc)
            # schedule UI update
            self.after(1, lambda: self._on_weather_result(data, err))

        threading.Thread(target=worker, daemon=True).start()
        self._log("Fetching weather...")

    def _on_weather_result(self, data, err):
        if err:
            self._log(f"Weather error: {err}")
            return
        self.weather_data = data
        # Update weather cards
        try:
            t = data.get('temperature')
            h = data.get('humidity')
            p = data.get('pressure')
            desc = data.get('description')
            self.weather_temp_card.value_label.configure(text=f"{t:.1f} °C" if t is not None else "-- °C")
            self.weather_hum_card.value_label.configure(text=f"{h:.0f} %" if h is not None else "-- %")
            self.weather_pres_card.value_label.configure(text=f"{p:.1f} hPa" if p is not None else "-- hPa")
            self.weather_desc_card.value_label.configure(text=desc or "--")
            self._log("Weather updated")
        except Exception as e:
            self._log(f"Weather UI update error: {e}")

    # ---------------- queue processing ----------------
    def _process_queue(self):
        try:
            while not self.queue.empty():
                item = self.queue.get_nowait()
                if isinstance(item, dict) and '_raw' in item:
                    self._log(f"DBG: {item['_raw']}")
                    continue

                self.latest_record = item
                self.last_update = datetime.now()
                self._update_cards_from_record(item)
                # log with current weather snapshot (may be None)
                try:
                    self.logger.append(item, self.weather_data)
                except Exception:
                    pass
                # append to plot buffers
                t = time.time()
                self.time_buf.append(t)
                try:
                    temp = float(item.get('temperature_c') if item.get('temperature_c') is not None else (item.get('temperature') or 0.0))
                except Exception:
                    temp = 0.0
                try:
                    hum = float(item.get('humidity_pct') if item.get('humidity_pct') is not None else (item.get('humidity') or 0.0))
                except Exception:
                    hum = 0.0
                try:
                    wh = float(item.get('water_height_m') or item.get('water_height') or item.get('water_level') or 0.0)
                except Exception:
                    wh = 0.0
                self.temp_buf.append(temp)
                self.hum_buf.append(hum)
                self.wh_buf.append(wh)
                short = json.dumps(item, default=str)
                if len(short) > 140:
                    short = short[:137] + "..."
                self._log(short)
        except Exception as e:
            self._log(f"Queue processing error: {e}")

        self.after(300, self._process_queue)

    def _update_cards_from_record(self, rec):
        temp = rec.get('temperature_c') if rec.get('temperature_c') is not None else rec.get('temperature')
        hum = rec.get('humidity_pct') if rec.get('humidity_pct') is not None else rec.get('humidity')
        pres = rec.get('pressure_hpa') if rec.get('pressure_hpa') is not None else rec.get('pressure')
        wh = rec.get('water_height_m') or rec.get('water_height') or rec.get('water_level')

        try:
            temp_s = f"{float(temp):.1f} °C" if temp is not None else "-- °C"
        except Exception:
            temp_s = "-- °C"
        try:
            hum_s = f"{float(hum):.0f} %" if hum is not None else "-- %"
        except Exception:
            hum_s = "-- %"
        try:
            pres_s = f"{float(pres):.1f} hPa" if pres is not None else "-- hPa"
        except Exception:
            pres_s = "-- hPa"
        try:
            wh_s = f"{float(wh):.2f} m" if wh is not None else "-- m"
        except Exception:
            wh_s = "-- m"
        update_s = self.last_update.strftime("%Y-%m-%d %H:%M:%S") if self.last_update else "--"

        try:
            self.temp_card.value_label.configure(text=temp_s)
            self.hum_card.value_label.configure(text=hum_s)
            self.pres_card.value_label.configure(text=pres_s)
            self.wh_card.value_label.configure(text=wh_s)
            self.update_card.value_label.configure(text=update_s)
        except Exception:
            pass

    # ---------------- plotting ----------------
    def _refresh_plots(self):
        if len(self.time_buf) > 0:
            t0 = self.time_buf[0]
            times = [t - t0 for t in self.time_buf]
        else:
            times = []

        try:
            self.ax_temp.clear()
            self.ax_temp.set_title("Temperature (°C)")
            self.ax_temp.set_xlabel("Time (s)")
            self.ax_temp.set_ylabel("°C")
            if times:
                self.ax_temp.plot(times, list(self.temp_buf))
                self.ax_temp.set_xlim(max(0, times[0]), times[-1])
            self.fig_temp.tight_layout()
            self.canvas_temp.draw_idle()
        except Exception:
            pass

        try:
            self.ax_hum.clear()
            self.ax_hum.set_title("Humidity (%)")
            self.ax_hum.set_xlabel("Time (s)")
            self.ax_hum.set_ylabel("%")
            if times:
                self.ax_hum.plot(times, list(self.hum_buf))
                self.ax_hum.set_xlim(max(0, times[0]), times[-1])
            self.fig_hum.tight_layout()
            self.canvas_hum.draw_idle()
        except Exception:
            pass

        self.after(1000, self._refresh_plots)

    # ---------------- simulation ----------------
    def _start_simulator(self):
        if self._sim_thread:
            return
        def sim_worker(stop_event):
            import random
            while not stop_event.is_set():
                rec = {
                    "area_id": "A1",
                    "node": "sim_01",
                    "temperature_c": round(20 + random.uniform(-2, 6), 1),
                    "humidity_pct": round(50 + random.uniform(-10, 20), 1),
                    "pressure_hpa": round(1013 + random.uniform(-6, 6), 1),
                    "water_height_m": round(2.0 + random.uniform(-0.1, 0.4), 2)
                }
                self.queue.put(rec)
                try:
                    interval = float(self.interval_entry.get())
                except Exception:
                    interval = 1.0
                time.sleep(max(0.1, interval))
        self._sim_stop = threading.Event()
        self._sim_thread = threading.Thread(target=sim_worker, args=(self._sim_stop,), daemon=True)
        self._sim_thread.start()

    def _stop_simulator(self):
        if self._sim_stop:
            self._sim_stop.set()
        self._sim_thread = None
        self._sim_stop = None

    # ---------------- closing ----------------
    def on_closing(self):
        try:
            if self.serial_thread:
                self.serial_thread.stop()
        except Exception:
            pass
        try:
            if self._sim_thread:
                self._stop_simulator()
        except Exception:
            pass
        self.destroy()


# ---------------------------- run ----------------------------
if __name__ == "__main__":
    app = FloodDashboard()
    app.protocol("WM_DELETE_WINDOW", app.on_closing)
    app.mainloop()
