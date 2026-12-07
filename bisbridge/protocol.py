"""
The BIS binary protocol (new Medtronic model), as VitalRecorder talks to it.

Frame:
  offset size  field
  0      2     sync, BA AB
  2      2     seq, u16 little-endian
  4      2     L, payload length
  6      2     routing: 1 data frames and host requests, 2 acknowledgements
  8      L     payload
  8+L    2     checksum: sum of bytes 2 .. 8+L-1, u16 little-endian

Payload: u32 reserved, u32 message type, u16 seq, u16 data length (L - 12), data.
  0x32  EEG, 8 per second: u16 channels (2), u16 rate (128), then 16 int16
        samples per channel, interleaved. uV = 0.05 * counts + 161.7.
  0x34  processed values, 1 per second: three blocks of 24 bytes at data
        offsets 48, 72 and 96 (channel 1, channel 2, combined), the same three
        blocks the ASCII line prints. 0x8000 = no data.

Start: after power-on or a change of mode the BIS is silent until a host sends
the start request: two host frames (routing 1, seq 0 and 1). The BIS
acknowledges each with an empty frame of routing 2 and the same seq, and then
streams on its own, even after the host closes the port.
"""
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional

SYNC = b"\xba\xab"
HEADER = 8
TRAILER = 2
MAX_LENGTH = 1024            # longest payload accepted; the BIS sends 80 and 134 bytes
ROUTING_DATA = 1             # data frames, and the host's requests
ROUTING_ACK = 2              # empty frame, same seq: acknowledgement of a host frame
TYPE_EEG = 0x32
TYPE_PROCESSED = 0x34
NO_DATA = -32768             # 0x8000

# What VitalRecorder sends to a silent BIS, captured with USBPcap: 47 bytes, two
# host frames. Only the first one is known, so this stays None: the PC cable
# test learns the request from VitalRecorder itself, or `./puente peticion` takes it.
START_REQUEST: Optional[bytes] = None

# Type 0x34: (offset in block, name, struct format, scale). Confirmed against
# VitalRecorder: sef, bis, totpow, emg, sqi. The ones with "?" are guesses from
# the ASCII field order.
PROCESSED_BLOCKS = (48, 72, 96)
PROCESSED_FIELDS = (
    (0, "sr?", "<h", 0.1),
    (2, "sef", "<h", 0.01),
    (4, "bisbit?", "<H", None),
    (6, "bis", "<h", 0.1),
    (8, "unk8", "<h", None),
    (10, "unk10", "<h", None),
    (12, "totpow", "<h", 0.01),
    (14, "emg", "<h", 0.01),
    (16, "sqi", "<h", 0.1),
    (18, "imped?", "<H", None),
    (20, "artf?", "<I", None),
)
PROCESSED_MIN_DATA = PROCESSED_BLOCKS[-1] + 24


def sum16(data: bytes) -> int:
    return sum(data) & 0xFFFF


@dataclass
class Frame:
    offset: int
    raw: bytes
    t: Optional[float] = None

    @property
    def seq(self) -> int:
        return struct.unpack_from("<H", self.raw, 2)[0]

    @property
    def length(self) -> int:
        return struct.unpack_from("<H", self.raw, 4)[0]

    @property
    def routing(self) -> int:
        return struct.unpack_from("<H", self.raw, 6)[0]

    @property
    def payload(self) -> bytes:
        return self.raw[HEADER:-TRAILER]

    @property
    def msg_type(self) -> Optional[int]:
        p = self.payload
        if len(p) >= 12 and struct.unpack_from("<H", p, 10)[0] == len(p) - 12:
            return struct.unpack_from("<I", p, 4)[0]
        return None

    @property
    def data(self) -> bytes:
        return self.payload[12:] if self.msg_type is not None else self.payload


def make_frame(seq: int, msg_type: int, data: bytes, routing: int = ROUTING_DATA) -> bytes:
    payload = struct.pack("<IIHH", 0, msg_type, seq & 0xFFFF, len(data)) + data
    body = SYNC + struct.pack("<HHH", seq & 0xFFFF, len(payload), routing) + payload
    return body + struct.pack("<H", sum16(body[2:]))


def is_ack(frame: Frame) -> bool:
    return frame.routing == ROUTING_ACK and frame.length == 0


def ack_frame(seq: int) -> bytes:
    """The acknowledgement the BIS sends for the host frame with this seq."""
    body = SYNC + struct.pack("<HHH", seq & 0xFFFF, 0, ROUTING_ACK)
    return body + struct.pack("<H", sum16(body[2:]))


def is_bis_data(frame: Frame) -> bool:
    """A frame only the BIS sends (EEG or values), never a host request."""
    return frame.routing == ROUTING_DATA and frame.msg_type in (TYPE_EEG, TYPE_PROCESSED)


class FrameReader:
    """Splits the bytes into frames as they arrive. A frame is kept only if its
    checksum is right; otherwise the search for the next sync starts one byte
    further on."""

    def __init__(self, max_length: int = MAX_LENGTH):
        self.max_length = max_length
        self.buf = bytearray()
        self.offset = 0              # stream position of buf[0]
        self.frames = 0
        self.bad_checksum = 0
        self.skipped = 0             # bytes that were not part of a good frame

    def _drop(self, n: int) -> None:
        del self.buf[:n]
        self.offset += n
        self.skipped += n

    def feed(self, data: bytes, t: Optional[float] = None) -> List[Frame]:
        self.buf += data
        out: List[Frame] = []
        while True:
            j = self.buf.find(SYNC)
            if j < 0:
                keep = 1 if self.buf[-1:] == SYNC[:1] else 0
                self._drop(len(self.buf) - keep)
                break
            if j:
                self._drop(j)
            if len(self.buf) < HEADER:
                break
            length = struct.unpack_from("<H", self.buf, 4)[0]
            if length > self.max_length:
                self._drop(1)
                continue
            end = HEADER + length + TRAILER
            if len(self.buf) < end:
                break
            raw = bytes(self.buf[:end])
            if sum16(raw[2:-TRAILER]) != struct.unpack_from("<H", raw, end - TRAILER)[0]:
                self.bad_checksum += 1
                self._drop(1)
                continue
            out.append(Frame(self.offset, raw, t))
            del self.buf[:end]
            self.offset += end
            self.frames += 1
        return out


def parse_start_request(data: bytes) -> bytes:
    """The data if it is a start request: only host frames (routing 1) with a
    right checksum, nothing else. Raises ValueError otherwise."""
    reader = FrameReader()
    frames = reader.feed(data)
    if not frames or reader.skipped or reader.buf or any(f.routing != ROUTING_DATA for f in frames):
        raise ValueError("no es una petición de arranque: tiene que llevar solo tramas del host "
                         "(BA AB, routing 1) con el checksum bien")
    if any(is_bis_data(f) for f in frames):
        raise ValueError("no es una petición de arranque: lleva tramas de datos del BIS (EEG o valores)")
    return bytes(data)


def describe_request(data: bytes) -> str:
    frames = FrameReader().feed(data)
    kinds = ", ".join(f"seq {f.seq} tipo 0x{f.msg_type or 0:x}" for f in frames)
    return f"{len(data)} bytes en {len(frames)} tramas ({kinds})"


def processed_raw(data: bytes) -> List[Dict[str, int]]:
    """The three blocks of a type 0x34 frame as raw integers (0x8000 = -32768 included)."""
    return [{name: struct.unpack_from(fmt, data, base + offset)[0]
             for offset, name, fmt, _ in PROCESSED_FIELDS} for base in PROCESSED_BLOCKS]


def processed_values(data: bytes) -> List[Dict[str, Optional[float]]]:
    """The three blocks scaled; None where the monitor sends 0x8000 (no data).
    Fields without a known scale stay raw integers."""
    blocks = []
    for raw in processed_raw(data):
        block: Dict[str, Optional[float]] = {}
        for _, name, fmt, scale in PROCESSED_FIELDS:
            value = raw[name]
            if fmt == "<h" and value == NO_DATA:
                block[name] = None
            else:
                block[name] = round(value * scale, 3) if scale else value
        blocks.append(block)
    return blocks


def has_values(frame: Frame) -> bool:
    return frame.msg_type == TYPE_PROCESSED and len(frame.data) >= PROCESSED_MIN_DATA
