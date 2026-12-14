"""
The saved configuration, bridge.json next to the code (gitignored):

  roles          the adapter of each role (bis, masimo, pc): serial number, USB
                 socket, model, last port name
  start_request  the start request for a silent BIS, in hex, once learned from
                 VitalRecorder (PC cable test) or given with `./bridge request`
  tests          the last cable test of each role: when, result, detail

Before the English rename the file was puente.json. While there is no
bridge.json, the puente.json beside it is read instead, and the next save writes
bridge.json (puente.json is left as it was), so an installed Pi keeps its
configuration after `git pull`.
"""
import datetime
import json
import os
from typing import Optional

from bisbridge.protocol import START_REQUEST, parse_start_request

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_NAME = "bridge.json"
OLD_CONFIG_NAME = "puente.json"          # its name before the English rename
CONFIG = os.path.join(REPO_DIR, CONFIG_NAME)
RECORDINGS = os.path.join(REPO_DIR, "recordings")
# Cable test results as saved before the English rename -> cable_tests.OK, FAIL, UNSURE
OLD_STATUS = {"bien": "ok", "mal": "fail", "sin confirmar": "unconfirmed"}

ROLES = (
    ("bis", "Port 1: the BIS (binary in)"),
    ("masimo", "Port 2: Masimo (ASCII out)"),
    ("pc", "Port 3: research PC with VitalRecorder (binary out)"),
)
LABELS = dict(ROLES)


def now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def source(path: str) -> str:
    """The file load(path) reads: path itself or, for a bridge.json that does not
    exist yet, the puente.json beside it if there is one."""
    if not os.path.isfile(path) and os.path.basename(path) == CONFIG_NAME:
        old = os.path.join(os.path.dirname(path), OLD_CONFIG_NAME)
        if os.path.isfile(old):
            return old
    return path


def load(path: str) -> dict:
    path = source(path)
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        config = json.load(f)
    config.setdefault("roles", {})
    for test in config.get("tests", {}).values():
        if isinstance(test, dict) and test.get("status") in OLD_STATUS:
            test["status"] = OLD_STATUS[test["status"]]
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
                raise ValueError(f"{text} holds no start request (neither binary nor hex)")
    try:
        data = bytes.fromhex(text.replace(":", " "))
    except ValueError:
        raise ValueError(f"'{text[:40]}' is neither a file nor hex")
    return parse_start_request(data)
