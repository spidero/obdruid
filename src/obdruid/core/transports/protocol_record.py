"""pyserial handler for record://<port> – the real port, with all traffic noted by a recording.Recorder.

<port> is anything python-OBD could open itself: /dev/ttyUSB0, COM3, rfcomm://..., ble://..., socket://...
The recorder must be prepared first with recording.arm(port, ...), which also returns this URL.
"""

from __future__ import annotations

import serial
from serial import SerialBase, SerialException
from serial.serialutil import PortNotOpenError


class Serial(SerialBase):
    def open(self):
        from .. import recording

        if self._port is None:
            raise SerialException("Port must be configured before it can be used.")
        if self.is_open:
            raise SerialException("Port is already open.")
        inner = str(self._port).split("://", 1)[1]
        try:
            self._recorder = recording.take_armed(inner)
        except recording.RecordingError as e:
            raise SerialException(str(e)) from e
        self._inner = serial.serial_for_url(inner, baudrate=self._baudrate, bytesize=self._bytesize,
                                            parity=self._parity, stopbits=self._stopbits, timeout=self._timeout,
                                            write_timeout=self._write_timeout)
        self.is_open = True

    def _reconfigure_port(self, force_update=False):
        # python-OBD changes the baud rate (detection) and the timeout on the fly
        if getattr(self, "_inner", None) is not None:
            self._inner.baudrate = self._baudrate
            self._inner.timeout = self._timeout

    def close(self):
        if self.is_open:
            self.is_open = False
            try:
                self._inner.close()
            finally:
                self._recorder.save()

    @property
    def recorder(self):
        return self._recorder

    @property
    def in_waiting(self) -> int:
        if not self.is_open:
            raise PortNotOpenError()
        return self._inner.in_waiting

    def read(self, size=1):
        if not self.is_open:
            raise PortNotOpenError()
        data = self._inner.read(size)
        self._recorder.read(data)
        return data

    def write(self, data):
        if not self.is_open:
            raise PortNotOpenError()
        data = bytes(data)
        self._recorder.wrote(data)
        return self._inner.write(data)

    def flush(self):
        if self.is_open:
            self._inner.flush()

    def reset_input_buffer(self):
        if self.is_open:
            self._inner.reset_input_buffer()

    def reset_output_buffer(self):
        if self.is_open:
            self._inner.reset_output_buffer()
