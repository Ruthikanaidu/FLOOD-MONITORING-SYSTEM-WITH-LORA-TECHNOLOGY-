# bmp280.py (Fixed for MicroPython ESP32)
# Works with I2C, reads pressure, temperature, and altitude.

from machine import I2C
from time import sleep
import math

class BMP280:
    def _init_(self, i2c, addr=0x76):
        self.i2c = i2c
        self.addr = addr
        self._read_calib()
        self.i2c.writeto_mem(self.addr, 0xF4, bytes([0x27]))  # Normal mode, temp & press oversampling x1
        self.i2c.writeto_mem(self.addr, 0xF5, bytes([0xA0]))  # Standby 1000ms, filter off
        sleep(0.1)

    def _read_calib(self):
        data = self.i2c.readfrom_mem(self.addr, 0x88, 24)
        self.dig_T1 = data[1] << 8 | data[0]
        self.dig_T2 = self._to_signed(data[3] << 8 | data[2])
        self.dig_T3 = self._to_signed(data[5] << 8 | data[4])
        self.dig_P1 = data[7] << 8 | data[6]
        self.dig_P2 = self._to_signed(data[9] << 8 | data[8])
        self.dig_P3 = self._to_signed(data[11] << 8 | data[10])
        self.dig_P4 = self._to_signed(data[13] << 8 | data[12])
        self.dig_P5 = self._to_signed(data[15] << 8 | data[14])
        self.dig_P6 = self._to_signed(data[17] << 8 | data[16])
        self.dig_P7 = self._to_signed(data[19] << 8 | data[18])
        self.dig_P8 = self._to_signed(data[21] << 8 | data[20])
        self.dig_P9 = self._to_signed(data[23] << 8 | data[22])

    def _to_signed(self, n):
        return n - 65536 if n > 32767 else n

    def _read_raw_data(self):
        data = self.i2c.readfrom_mem(self.addr, 0xF7, 6)
        adc_P = (data[0] << 12) | (data[1] << 4) | (data[2] >> 4)
        adc_T = (data[3] << 12) | (data[4] << 4) | (data[5] >> 4)
        return adc_T, adc_P

    def read_temperature(self):
        adc_T, _ = self._read_raw_data()
        var1 = (((adc_T >> 3) - (self.dig_T1 << 1)) * self.dig_T2) >> 11
        var2 = (((((adc_T >> 4) - self.dig_T1) * ((adc_T >> 4) - self.dig_T1)) >> 12) * self.dig_T3) >> 14
        t_fine = var1 + var2
        temp = (t_fine * 5 + 128) >> 8
        self.t_fine = t_fine
        return temp / 100.0

    def read_pressure(self):
        _, adc_P = self._read_raw_data()
        self.read_temperature()
        var1 = self.t_fine - 128000
        var2 = var1 * var1 * self.dig_P6
        var2 = var2 + ((var1 * self.dig_P5) << 17)
        var2 = var2 + (self.dig_P4 << 35)
        var1 = ((var1 * var1 * self.dig_P3) >> 8) + ((var1 * self.dig_P2) << 12)
        var1 = (((1 << 47) + var1) * self.dig_P1) >> 33
        if var1 == 0:
            return 0  # avoid div by zero
        p = 1048576 - adc_P
        p = int((((p << 31) - var2) * 3125) / var1)
        var1 = (self.dig_P9 * (p >> 13) * (p >> 13)) >> 25
        var2 = (self.dig_P8 * p) >> 19
        p = ((p + var1 + var2) >> 8) + (self.dig_P7 << 4)
        return p / 25600.0  # hPa

    @property
    def temperature(self):
        return self.read_temperature()

    @property
    def pressure(self):
        return self.read_pressure()

    @property
    def altitude(self):
        p0 = 1013.25  # hPa (sea level standard pressure)
        p = self.pressure
        return round(44330.0 * (1.0 - math.pow(p / p0, 0.1903)), 2)