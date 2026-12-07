"""Synthetic BIS frames, fake serial ports and fake adapters for the tests."""
import math
import struct
from types import SimpleNamespace

import serial

from bisbridge.protocol import ack_frame, make_frame

FIRST_REQUEST_FRAME = bytes.fromhex("baab00000d000100040000000104000000000100001800")   # captured
START_REQUEST = FIRST_REQUEST_FRAME + make_frame(1, 0x402, b"\x01\x00")              # second: synthetic


def eeg_frame(seq, k0):
    samples = []
    for k in range(k0, k0 + 16):
        samples += [-2720 + (k % 3), int(500 * math.sin(2 * math.pi * 10 * k / 128))]
    return make_frame(seq, 0x32, struct.pack("<HH", 2, 128) + struct.pack("<32h", *samples))


def block(sef, bis, totpow, emg, sqi, imped=10):
    return struct.pack("<8hhHI", 0, sef, 0x00db, bis, 0, 0, totpow, emg, sqi, imped, 0)


def values_frame(seq, bis=895):
    empty = struct.pack("<8hhHI", *([-32768] * 8), 0, 0, 0)
    data = bytes(48) + block(1980, bis, 6390, 4640, 214) + empty + block(1980, bis, 6390, 4640, 214, 0)
    return make_frame(seq, 0x34, data)


def stream(seconds=2):
    """8 EEG frames and 1 values frame per second, as the monitor sends them."""
    frames = []
    for s in range(seconds):
        frames += [eeg_frame(100 + s * 8 + k, (s * 8 + k) * 16) for k in range(8)]
        frames.append(values_frame(10 + s, 895 + s))
    return frames


def corrupt(raw: bytes) -> bytes:
    return raw[:20] + bytes([raw[20] ^ 0xFF]) + raw[21:]


class FakeSerial:
    def __init__(self, chunks=(), fail_reads=0):
        self.chunks = list(chunks)
        self.fail_reads = fail_reads
        self.written = bytearray()
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.chunks[0]) if self.chunks else 0

    def read(self, n):
        if self.fail_reads:
            self.fail_reads -= 1
            raise serial.SerialException("ClearCommError failed (device unplugged)")
        return self.chunks.pop(0) if self.chunks else b""

    def write(self, data):
        self.written += data

    def close(self):
        self.closed = True


class FakeBis(FakeSerial):
    """Silent until it gets the start request; then acknowledges each host frame
    and streams one second of frames per read."""

    def __init__(self, request=START_REQUEST):
        super().__init__()
        self.request = request
        self.streaming = False

    def write(self, data):
        self.written += data
        if data == self.request:
            self.chunks.append(ack_frame(0) + ack_frame(1))
            self.streaming = True

    def read(self, n):
        if not self.chunks and self.streaming:
            self.chunks.append(b"".join(stream(1)))
        return super().read(n)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def adapter(device, serial_number=None, location=None, vid=0x067B, pid=0x23A3, product="USB-Serial Controller"):
    return SimpleNamespace(device=device, vid=vid, pid=pid, serial_number=serial_number, location=location,
                           product=product, description=product, manufacturer="Prolific")


FTDI_A = dict(serial_number="FT1A2B3C", vid=0x0403, pid=0x6001, product="FT232R USB UART")
PL_1 = dict(location="1-1.2:1.0")
PL_2 = dict(location="1-1.3:1.0")


class Desk:
    """The adapters connected now, and a script of answers; an answer can plug
    an adapter in just before it is given, as a person would."""

    def __init__(self, connected=(), script=()):
        self.connected = list(connected)
        self.script = list(script)
        self.prompts = []

    def ports(self):
        return list(self.connected)

    def ask(self, prompt):
        self.prompts.append(prompt)
        if not self.script:
            raise AssertionError(f"unexpected question: {prompt}")
        step = self.script.pop(0)
        if isinstance(step, tuple):
            plug, answer = step
            self.connected += plug if isinstance(plug, list) else [plug]
            return answer
        return step


class OpenWatch:
    """An opener that opens real ports (ptys) and tells when each one is open,
    so a test writes to a pty only once the code reads it (pyserial drops what
    arrived before the port was opened)."""

    def __init__(self):
        import threading
        self._events = {}
        self._lock = threading.Lock()
        self._threading = threading

    def event(self, name):
        with self._lock:
            return self._events.setdefault(name, self._threading.Event())

    def __call__(self, spec):
        from bisbridge.ports import open_port
        ser = open_port(spec)
        self.event(spec.name).set()
        return ser

    def wait(self, name, timeout=10.0):
        return self.event(name).wait(timeout)
