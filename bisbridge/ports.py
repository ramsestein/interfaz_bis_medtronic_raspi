"""
Serial ports: opening them, finding each USB adapter again, and a port that
reopens itself after an error or an unplug.

Each adapter is recognised by its serial number when no other connected adapter
shares it (FTDI adapters have one), or else by the USB socket it is plugged into
(many Prolific/CH340 have no serial number of their own: those must always go in
the same socket). So /dev/ttyUSB0, 1 and 2 may swap between reboots without harm.
"""
import os
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

import serial
from serial.tools import list_ports

WRITE_TIMEOUT_S = 0.5


@dataclass
class PortSpec:
    name: str
    device: str
    baudrate: int
    dtr: bool = True
    rts: bool = True

    @property
    def fmt(self) -> str:
        return "8N1"


def open_port(spec: PortSpec, timeout: float = 0.05) -> serial.Serial:
    """Open at 8N1. On Linux the port is locked, so two programs (the service
    and a test, say) never share it without noticing."""
    ser = serial.Serial()
    ser.port = spec.device
    ser.baudrate = spec.baudrate
    ser.bytesize = serial.EIGHTBITS
    ser.parity = serial.PARITY_NONE
    ser.stopbits = serial.STOPBITS_ONE
    ser.timeout = timeout
    ser.dtr = spec.dtr
    ser.rts = spec.rts
    if os.name == "posix":
        ser.exclusive = True
    ser.open()
    return ser


def open_error(device: str, error: Exception) -> str:
    text = str(error)
    if "exclusively lock" in text or "Resource temporarily unavailable" in text:
        return (f"{device} está abierto por otro programa (¿el servicio bis-puente? "
                f"páralo con: sudo systemctl stop bis-puente)")
    if "Permission denied" in text or "Acceso denegado" in text or "Access is denied" in text:
        if os.name == "posix":
            return (f"sin permiso para abrir {device}: el usuario tiene que estar en el grupo dialout "
                    f"(install.sh lo añade; luego hay que salir y volver a entrar por SSH)")
        return f"{device} está abierto por otro programa (¿VitalRecorder? ¿otra ventana?)"
    return f"no se puede abrir {device}: {text}"


# ---------------------------------------------------------------- adapters

def list_adapters(ports=None) -> list:
    """The USB-serial adapters connected now (ports with USB details)."""
    ports = list(list_ports.comports()) if ports is None else list(ports)
    return [p for p in ports if getattr(p, "vid", None) is not None]


def describe(port) -> str:
    serial_number = getattr(port, "serial_number", None) or "-"
    location = getattr(port, "location", None) or "-"
    product = getattr(port, "product", None) or getattr(port, "description", "") or ""
    vid, pid = getattr(port, "vid", None), getattr(port, "pid", None)
    ids = f"{vid:04x}:{pid:04x}" if vid is not None and pid is not None else "-"
    return f"{port.device:<14} {ids}  serie={serial_number:<12} usb={location:<10} {product}"


def identity(port) -> dict:
    return {"device": port.device, "vid": getattr(port, "vid", None), "pid": getattr(port, "pid", None),
            "serial_number": getattr(port, "serial_number", None) or None,
            "location": getattr(port, "location", None) or None,
            "description": getattr(port, "product", None) or getattr(port, "description", None)}


HOW = {"serial": "por su número de serie", "socket": "por su toma USB", "name": "por el nombre del puerto"}


def find_port(saved: dict, ports) -> Tuple[Optional[object], str]:
    """The connected port that is the saved adapter, and how it was recognised
    (a key of HOW), or (None, "")."""
    ports = list(ports)
    same_model = [p for p in ports if (getattr(p, "vid", None), getattr(p, "pid", None))
                  == (saved.get("vid"), saved.get("pid"))]
    serial_number = saved.get("serial_number")
    if serial_number:
        hits = [p for p in same_model if getattr(p, "serial_number", None) == serial_number]
        if len(hits) == 1:
            return hits[0], "serial"
    location = saved.get("location")
    if location:
        hits = [p for p in same_model if getattr(p, "location", None) == location]
        if len(hits) == 1:
            return hits[0], "socket"
    if not serial_number and not location:
        hits = [p for p in ports if p.device == saved.get("device")]
        if hits:
            return hits[0], "name"
    return None, ""


def assigned_devices(roles: Dict[str, dict], ports) -> set:
    found = (find_port(saved, ports)[0] for saved in roles.values())
    return {p.device for p in found if p is not None}


def identity_warning(port, ports) -> Optional[str]:
    serial_number = getattr(port, "serial_number", None)
    twins = [p for p in ports if (getattr(p, "vid", None), getattr(p, "pid", None),
                                  getattr(p, "serial_number", None))
             == (getattr(port, "vid", None), getattr(port, "pid", None), serial_number)]
    if serial_number and len(twins) == 1:
        return None
    if getattr(port, "location", None):
        return ("este adaptador no tiene número de serie propio: se reconoce por la toma USB, "
                "así que enchúfalo siempre en la misma")
    return "este adaptador no tiene número de serie ni toma USB: se reconoce solo por el nombre del puerto"


# ---------------------------------------------------------------- a port that reopens

class Port:
    """A serial port that reopens itself, every `retry_s`, after an error or an
    unplug. Failures are reported once, not on every retry.

    With `resolve`, the device is looked up again before every opening (an
    adapter plugged back in can come back as another /dev/ttyUSBn); it returns
    None while the adapter is not connected."""

    def __init__(self, label: str, spec: PortSpec, opener: Callable = open_port,
                 retry_s: float = 2.0, clock: Callable[[], float] = time.monotonic,
                 report: Callable[[str], None] = print,
                 resolve: Optional[Callable[[], Optional[str]]] = None):
        self.label = label
        self.spec = spec
        self.resolve = resolve
        self.opener = opener
        self.retry_s = retry_s
        self.clock = clock
        self.report = report
        self.ser = None
        self.next_try = 0.0
        self.failing = False
        self.reopens = 0
        self.errors = 0

    @property
    def is_open(self) -> bool:
        return self.ser is not None

    def ensure(self) -> bool:
        if self.ser is not None:
            return True
        if self.clock() < self.next_try:
            return False
        if self.resolve is not None:
            try:
                device = self.resolve()
            except Exception as e:                 # a lookup never stops the bridge
                device, why = None, f"no se puede buscar el adaptador ({e})"
            else:
                why = "adaptador no conectado"
            if device is None:
                self._failed(why)
                return False
            self.spec.device = device
        try:
            ser = self.opener(self.spec)
            try:
                ser.write_timeout = WRITE_TIMEOUT_S
            except (AttributeError, ValueError, serial.SerialException):
                pass
            self.ser = ser
        except (serial.SerialException, OSError, ValueError) as e:
            self._failed(open_error(self.spec.device, e))
            return False
        if self.failing:
            self.reopens += 1
        self.failing = False
        self.report(f"{self.label}: {self.spec.device} abierto a {self.spec.baudrate} {self.spec.fmt}")
        return True

    def _failed(self, why: str) -> None:
        self.errors += 1
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        if not self.failing:
            self.report(f"{self.label}: {why}; lo reintento cada {self.retry_s:g} s")
        self.failing = True
        self.next_try = self.clock() + self.retry_s

    def read(self) -> bytes:
        """What has arrived, waiting at most the port timeout for the first byte."""
        if not self.ensure():
            return b""
        try:
            return self.ser.read(self.ser.in_waiting or 1)
        except (serial.SerialException, OSError) as e:
            self._failed(f"fallo al leer ({e})")
            return b""

    def drain(self) -> bytes:
        """What has arrived, without waiting."""
        if not self.ensure():
            return b""
        try:
            n = self.ser.in_waiting
            return self.ser.read(n) if n else b""
        except (serial.SerialException, OSError) as e:
            self._failed(f"fallo al leer ({e})")
            return b""

    def write(self, data: bytes) -> bool:
        if not self.ensure():
            return False
        try:
            self.ser.write(data)
            return True
        except serial.SerialTimeoutException:
            return False                       # nobody reading: drop it, keep the port
        except (serial.SerialException, OSError) as e:
            self._failed(f"fallo al escribir ({e})")
            return False

    def close(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
