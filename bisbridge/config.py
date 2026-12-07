"""
The saved configuration, puente.json next to the code (gitignored):

  roles          the adapter of each role (bis, masimo, pc): serial number, USB
                 socket, model, last port name
  start_request  the start request for a silent BIS, in hex, once learned from
                 VitalRecorder (PC cable test) or given with `./puente peticion`
  tests          the last cable test of each role: when, result, detail
"""
import datetime
import json
import os
from typing import Optional

from bisbridge.protocol import START_REQUEST, parse_start_request

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(REPO_DIR, "puente.json")
RECORDINGS = os.path.join(REPO_DIR, "grabaciones")

ROLES = (
    ("bis", "Puerto 1: el BIS (entra el binario)"),
    ("masimo", "Puerto 2: Masimo (sale el ASCII)"),
    ("pc", "Puerto 3: PC de investigación con VitalRecorder (sale el binario)"),
)
LABELS = dict(ROLES)


def now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def load(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        config = json.load(f)
    config.setdefault("roles", {})
    return config


def save(path: str, config: dict) -> None:
    config = dict(config)
    config["saved"] = now_iso()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def start_request(config: dict) -> Optional[bytes]:
    """The learned one, else the one in the code, else None."""
    saved = config.get("start_request")
    if saved:
        try:
            return parse_start_request(bytes.fromhex(saved))
        except ValueError:
            pass
    return START_REQUEST


def read_request(text: str) -> bytes:
    """A start request from a file (raw bytes, like the _H2D.bin of a capture)
    or from hex text ("ba ab 00 00 ..."). Raises ValueError."""
    if os.path.isfile(text):
        with open(text, "rb") as f:
            data = f.read()
        try:
            return parse_start_request(data)
        except ValueError:
            try:                                   # a text file with the hex
                return parse_start_request(bytes.fromhex(data.decode("ascii").replace(":", " ")))
            except (ValueError, UnicodeDecodeError):
                raise ValueError(f"{text} no tiene una petición de arranque (ni en binario ni en hex)")
    try:
        data = bytes.fromhex(text.replace(":", " "))
    except ValueError:
        raise ValueError(f"'{text[:40]}' no es un fichero ni hex")
    return parse_start_request(data)
