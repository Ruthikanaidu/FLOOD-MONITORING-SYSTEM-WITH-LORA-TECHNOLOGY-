# hcsr04.py - Ultrasonic distance sensor driver for MicroPython (ESP32/ESP8266)
# Works with HC-SR04 or JSN-SR04T

from machine import Pin, time_pulse_us
from time import sleep_us

class HCSR04:
    def _init_(self, trigger_pin, echo_pin, echo_timeout_us=30000):
        """
        trigger_pin: Output pin to send pulses
        echo_pin: Input pin to receive echo
        echo_timeout_us: Timeout in microseconds (default 30ms = ~5m)
        """
        self.trigger = Pin(trigger_pin, mode=Pin.OUT)
        self.echo = Pin(echo_pin, mode=Pin.IN)
        self.echo_timeout_us = echo_timeout_us
        self.trigger.value(0)

    def distance_mm(self):
        """Return distance in millimeters"""
        self.trigger.value(0)
        sleep_us(5)
        self.trigger.value(1)
        sleep_us(10)
        self.trigger.value(0)
        try:
            pulse_time = time_pulse_us(self.echo, 1, self.echo_timeout_us)
            # distance = (time × speed of sound) / 2
            mm = pulse_time * 0.343 / 2
            return mm
        except OSError as ex:
            if ex.args[0] == 110:  # timeout
                raise OSError('Out of range')
            raise ex

    def distance_cm(self):
        """Return distance in centimeters"""
        return self.distance_mm() / 10