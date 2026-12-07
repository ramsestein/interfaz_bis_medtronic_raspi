"""
The BIS ASCII output (the format Masimo reads), built from the binary values.

One line every 5 s at 9600 8N1, 329 bytes:
  "MM/DD/YYYY HH:MM:SS|", then 34 fields of 8 characters, each followed by "|",
  then CR LF NUL. Numbers are right-aligned, words left-aligned.

  fields 1-7    header; on our monitor always 10, 27, On, None, Off, Off, No
  fields 8-16   block for channel 1
  fields 17-25  block for channel 2
  fields 26-34  block for both channels combined (what the screen shows)
  each block:   SR, SEF, BISBIT, BIS, TOTPOW, EMG, SQI, impedance, artifact flags

Each block is the binary block of a type 0x34 frame printed:
  - tenths (SR, BIS, SQI) with one decimal;
  - hundredths (SEF, TOTPOW, EMG) rounded to one decimal, half away from zero;
  - 0x8000 (no data) as 0.0;
  - BISBIT as 4 hex digits, artifact flags as 8, impedance as an integer.
The monitor's real lines are rebuilt byte for byte this way.
"""
import datetime
from typing import Dict, Optional, Sequence

from bisbridge.protocol import NO_DATA, PROCESSED_FIELDS

LINE_END = b"\r\n\x00"
WIDTH = 8
LINE_LENGTH = 329
TIME_FORMAT = "%m/%d/%Y %H:%M:%S"
HEADER_NAMES = ("dsc", "pic", "filters", "alarm", "low_limit", "high_limit", "silenced")
HEADER_DEFAULTS = ("10", "27", "On", "None", "Off", "Off", "No")
# ASCII field, binary field (protocol.PROCESSED_FIELDS), how it is printed
BLOCK_FIELDS = (
    ("sr", "sr?", "tenths"),
    ("sef", "sef", "hundredths"),
    ("bisbit", "bisbit?", "hex4"),
    ("bis", "bis", "tenths"),
    ("totpow", "totpow", "hundredths"),
    ("emg", "emg", "hundredths"),
    ("sqi", "sqi", "tenths"),
    ("imped", "imped?", "int"),
    ("artf", "artf?", "hex8"),
)
FIELDS_PER_LINE = len(HEADER_NAMES) + 3 * len(BLOCK_FIELDS)        # 34


def _tenths(tenths: int) -> str:
    sign = "-" if tenths < 0 else ""
    a = abs(tenths)
    return f"{sign}{a // 10}.{a % 10}"


def format_value(value: int, kind: str) -> str:
    if kind in ("tenths", "hundredths") and value == NO_DATA:
        return "0.0"
    if kind == "tenths":
        return _tenths(value)
    if kind == "hundredths":
        tenths = (abs(value) + 5) // 10
        return _tenths(-tenths if value < 0 else tenths)
    if kind == "hex4":
        return f"{value & 0xFFFF:04x}"
    if kind == "hex8":
        return f"{value & 0xFFFFFFFF:08x}"
    return str(value)


def _cell(text: str, right: bool) -> str:
    return (text.rjust(WIDTH) if right else text.ljust(WIDTH))[:WIDTH] + "|"


def build_line(blocks: Sequence[Dict[str, int]], when: datetime.datetime,
               header: Sequence[str] = HEADER_DEFAULTS) -> bytes:
    """The ASCII line for the three raw binary blocks (protocol.processed_raw)."""
    out = when.strftime(TIME_FORMAT) + "|"
    for value in header:
        out += _cell(value, value.lstrip("-").isdigit())
    for block in blocks:
        for _, binary, kind in BLOCK_FIELDS:
            out += _cell(format_value(block[binary], kind), True)
    return out.encode("ascii") + LINE_END


def empty_blocks():
    """Three blocks without data: every value prints as 0.0 (for the cable test
    when there are no values from the BIS)."""
    block = {name: (NO_DATA if fmt == "<h" else 0) for _, name, fmt, _ in PROCESSED_FIELDS}
    return [dict(block) for _ in range(3)]


def parse_line(line: bytes) -> Optional[Dict]:
    """Time, header and the three blocks of one line, as text; None if it is not one."""
    text = line.rstrip(b"\r\n\x00").lstrip(b"\x00").decode("ascii", "replace")
    parts = text.split("|")
    if len(parts) != FIELDS_PER_LINE + 2 or parts[-1] != "":
        return None
    try:
        datetime.datetime.strptime(parts[0], TIME_FORMAT)
    except ValueError:
        return None
    fields = [p.strip() for p in parts[1:-1]]
    header = dict(zip(HEADER_NAMES, fields[:len(HEADER_NAMES)]))
    blocks = []
    for k in range(3):
        start = len(HEADER_NAMES) + k * len(BLOCK_FIELDS)
        blocks.append(dict(zip((a for a, _, _ in BLOCK_FIELDS), fields[start:start + len(BLOCK_FIELDS)])))
    return {"time": parts[0], "header": header, "blocks": blocks}


def raw_from_text(block: Dict[str, str]) -> Dict[str, int]:
    """Binary raw values that print as this ASCII block (0.0 is taken as 0)."""
    raw = {}
    for ascii_name, binary, kind in BLOCK_FIELDS:
        text = block[ascii_name]
        if kind == "tenths":
            raw[binary] = round(float(text) * 10)
        elif kind == "hundredths":
            raw[binary] = round(float(text) * 100)
        elif kind in ("hex4", "hex8"):
            raw[binary] = int(text, 16)
        else:
            raw[binary] = int(text)
    return raw


def rebuild(line: bytes) -> Optional[bytes]:
    """The line as build_line makes it from the values it carries."""
    parsed = parse_line(line)
    if parsed is None:
        return None
    when = datetime.datetime.strptime(parsed["time"], TIME_FORMAT)
    blocks = [raw_from_text(b) for b in parsed["blocks"]]
    return build_line(blocks, when, tuple(parsed["header"].values()))
