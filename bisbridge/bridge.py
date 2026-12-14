"""
The bridge: reads the BIS binary stream on port 1 and serves the other ports.

  port 1 (BIS)      the BIS in binary mode, 57600 8N1, DTR and RTS off as
                    VitalRecorder opens it. After power-on or a change of mode
                    the BIS is silent until a host sends the start request:
                    like VitalRecorder, the bridge sends it when nothing has
                    arrived for 1 s, and again every 5 s while the BIS stays
                    silent. Nothing else is ever sent to it (listen_only: not
                    even that).
  port 2 (Masimo)   the BIS ASCII output, 9600 8N1: one line every 5 s from the
                    latest values. Nothing while the BIS is silent, like a
                    disconnected monitor.
  port 3 (PC)       every data frame with a right checksum, forwarded as it
                    arrives, so VitalRecorder on the research PC sees a BIS. If
                    VitalRecorder sends its start request, each frame is
                    acknowledged as the BIS does; it never reaches the BIS.

Ports 2 and 3 keep DTR and RTS off: the BIS drives none of its handshake lines,
so through the null-modem Masimo and the PC see them all off, as with the BIS.

Each port reopens on its own after an error or an unplug. Ports 2 and 3 are
written from their own threads, so a problem on either never stops port 1. Only
complete frames are forwarded, so after a reconnection VitalRecorder never gets
half a frame.
"""
import csv
import datetime
import json
import os
import queue
import threading
import time
from collections import Counter
from typing import Callable, Dict, Optional

from bisbridge.ascii_out import build_line
from bisbridge.ports import Port, PortSpec, open_port
from bisbridge.protocol import (ROUTING_DATA, TYPE_EEG, TYPE_PROCESSED, Frame, FrameReader, ack_frame,
                                has_values, is_ack, is_bis_data, processed_raw, processed_values)

BIS_BAUD = 57600
ASCII_BAUD = 9600
# A PC adapter plugged into the real BIS reads CTS, DSR, DCD and RI off: the BIS
# drives none of them. With DTR and RTS on, the null-modem would show Masimo and
# the PC DSR, DCD and CTS on, which the BIS never does. VitalRecorder reads the
# real BIS with all of them off, so the PC does not need them either.
OUT_DTR = OUT_RTS = False
STALE_S = 3.0            # without frames for longer than this, the BIS counts as silent
SILENCE_HINT_S = 10.0
SILENCE_HINT = ("port 1: not a single byte from the BIS in {:.0f} s. Check that it is on, with its serial "
                "output set to binary, and the cable (./bridge test bis).")
START_AFTER_S = 1.0      # VitalRecorder sends the start request after 1 s without data
START_RETRY_S = 5.0      # and the bridge repeats it this often while the BIS stays silent

LABELS = {"bis": "port 1 (BIS)", "masimo": "port 2 (Masimo)", "pc": "port 3 (PC)"}


# ---------------------------------------------------------------- recording

class Recorder:
    """Frames from the BIS, one row each, plus a summary with the absolute
    start time (the format of gwi_ma's bis_binary and vital_correlator)."""

    def __init__(self, prefix: str, t0: float, info: dict):
        directory = os.path.dirname(prefix)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self.prefix = prefix
        self.t0 = t0
        self.info = info
        self.count = 0
        self._file = open(f"{prefix}_frames.csv", "w", newline="")
        self._csv = csv.writer(self._file)
        self._csv.writerow(["idx", "t_rel_s", "offset", "seq", "type", "length", "checksum_ok", "hex"])
        self._last_flush = 0.0
        self.write_summary({})

    def add(self, frame: Frame) -> None:
        mtype = frame.msg_type
        self._csv.writerow([self.count, f"{frame.t:.6f}", frame.offset, frame.seq,
                            "" if mtype is None else f"0x{mtype:02x}", len(frame.raw), 1,
                            frame.raw.hex(" ")])
        self.count += 1
        if frame.t - self._last_flush >= 1.0:
            self._file.flush()
            self._last_flush = frame.t

    def write_summary(self, counters: dict) -> None:
        summary = {"t0": self.t0,
                   "start_time": datetime.datetime.fromtimestamp(self.t0).isoformat(timespec="milliseconds"),
                   "tool": "bisbridge", **self.info, "frames": self.count, **counters}
        with open(f"{self.prefix}_summary.json", "w") as f:
            json.dump(summary, f, indent=2)

    def close(self, counters: dict) -> None:
        self._file.close()
        self.write_summary(counters)


# ---------------------------------------------------------------- output ports

class BisAcknowledger:
    """For port 3: acknowledges every host frame VitalRecorder sends, as the BIS
    does (empty frame, routing 2, same seq). Keeps those frames (the start
    request), and counts BIS data frames coming back (an echo: loopback plug)."""

    def __init__(self):
        self.reader = FrameReader()
        self.frames = 0
        self.request = b""
        self.echoed = 0

    def __call__(self, data: bytes) -> bytes:
        replies = b""
        for frame in self.reader.feed(data):
            if is_bis_data(frame):
                self.echoed += 1
            elif frame.routing == ROUTING_DATA:
                self.frames += 1
                self.request += frame.raw
                replies += ack_frame(frame.seq)
        return replies


class Output:
    """An output port served from its own thread, so a slow, stuck or missing
    port never holds up the reading of the BIS. What arrives on it is counted and
    reported once, never forwarded to the BIS. `responder`, if given, gets those
    bytes and returns what to answer on the same port."""

    def __init__(self, port: Port, maxsize: int = 256, report: Callable[[str], None] = print,
                 responder: Optional[Callable[[bytes], bytes]] = None):
        self.port = port
        self.report = report
        self.responder = responder
        self.answered = 0
        self.queue: "queue.Queue[bytes]" = queue.Queue(maxsize)
        self.sent = 0
        self.not_sent = 0
        self.received = 0
        self.received_head = b""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def send(self, data: bytes) -> None:
        try:
            self.queue.put_nowait(data)
        except queue.Full:
            self.not_sent += 1

    def pump(self, wait: float = 0.0) -> None:
        """One pass: write everything queued, then read what has arrived."""
        try:
            data = self.queue.get(timeout=wait) if wait else self.queue.get_nowait()
        except queue.Empty:
            data = None
        while data is not None:
            if self.port.write(data):
                self.sent += 1
            else:
                self.not_sent += 1
            try:
                data = self.queue.get_nowait()
            except queue.Empty:
                data = None
        back = self.port.drain()
        if back:
            if not self.received:
                self.report(f"{self.port.label}: bytes arriving (not forwarded to the BIS): {back[:16].hex(' ')}")
            self.received += len(back)
            self.received_head = (self.received_head + back)[:64]
            reply = self.responder(back) if self.responder is not None else b""
            if reply and self.port.write(reply):
                if not self.answered:
                    self.report(f"{self.port.label}: answered VitalRecorder's start request, as the BIS does")
                self.answered += 1

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.pump(0.05)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name=self.port.label, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self.pump()
        self.port.close()

    def counters(self) -> dict:
        return {"device": self.port.spec.device, "sent": self.sent, "not_sent": self.not_sent,
                "errors": self.port.errors, "reopens": self.port.reopens,
                "bytes_received": self.received, "received_head": self.received_head.hex(" "),
                "answered": self.answered}


# ---------------------------------------------------------------- the bridge

def _value(v, digits: int = 1) -> str:
    return "-" if v is None else f"{v:.{digits}f}"


class Bridge:

    def __init__(self, bis: Port, research: Optional[Output] = None, masimo: Optional[Output] = None,
                 recorder: Optional[Recorder] = None, ascii_period: float = 5.0,
                 clock: Callable[[], float] = time.monotonic, report: Callable[[str], None] = print,
                 wallclock: Callable[[], datetime.datetime] = datetime.datetime.now,
                 start_request: Optional[bytes] = None):
        self.bis = bis
        self.start_request = start_request
        self.research = research
        self.masimo = masimo
        self.recorder = recorder
        self.ascii_period = ascii_period
        self.clock = clock
        self.report = report
        self.wallclock = wallclock
        self.reader = FrameReader()
        self.start = clock()
        self.bytes_in = 0
        self.types: Counter = Counter()
        self.latest: Optional[dict] = None          # combined block of the last values frame
        self.latest_blocks: Optional[list] = None   # the three blocks, scaled
        self.latest_raw: Optional[list] = None      # the three blocks, raw, for the ASCII line
        self.latest_t: Optional[float] = None
        self.last_frame_t: Optional[float] = None
        self.next_line = ascii_period
        self.lines_skipped = 0                      # ASCII lines not sent: no fresh values
        self.silence_hinted = False
        self.start_requests = 0                     # start requests sent to the BIS
        self.acks = 0                               # acknowledgements received from the BIS
        self.quiet_since: Optional[float] = None    # port 1 open and no frame since then
        self.last_request_t: Optional[float] = None
        self._request_reported = False
        self._window = (0.0, 0, Counter())          # for the rates in the status line

    def elapsed(self) -> float:
        return self.clock() - self.start

    def handle(self, frame: Frame) -> None:
        self.quiet_since = frame.t
        if is_ack(frame):
            self.acks += 1
            if self._request_reported:
                self.report(f"port 1: the BIS acknowledged the start request (seq {frame.seq})")
            if self.recorder is not None:
                self.recorder.add(frame)
            return
        mtype = frame.msg_type
        self.types[mtype] += 1
        self.last_frame_t = frame.t
        self._request_reported = False
        if self.research is not None:
            self.research.send(frame.raw)
        if has_values(frame):
            self.latest_raw = processed_raw(frame.data)
            self.latest_blocks = processed_values(frame.data)
            self.latest = self.latest_blocks[2]
            self.latest_t = frame.t
        if self.recorder is not None:
            self.recorder.add(frame)

    def ascii_tick(self) -> None:
        """Port 2: one line every ascii_period from the latest values. Nothing
        while the BIS is silent, as a disconnected monitor."""
        if self.masimo is None:
            return
        now = self.elapsed()
        if now < self.next_line:
            return
        self.next_line += self.ascii_period
        if self.next_line <= now:
            self.next_line = now + self.ascii_period
        if self.latest_raw is not None and now - self.latest_t <= STALE_S:
            self.masimo.send(build_line(self.latest_raw, self.wallclock()))
        else:
            self.lines_skipped += 1

    def wake_tick(self) -> None:
        """Port 1: the start request, as VitalRecorder sends it, when the open
        port has had no frame for START_AFTER_S; again every START_RETRY_S."""
        if not self.bis.is_open:
            self.quiet_since = None
            return
        now = self.elapsed()
        if self.quiet_since is None:
            self.quiet_since = now                  # just opened
        if self.start_request is None or now - self.quiet_since < START_AFTER_S:
            return
        if self.last_request_t is not None and now - self.last_request_t < START_RETRY_S:
            return
        self.last_request_t = now
        if self.bis.write(self.start_request):
            self.start_requests += 1
            if not self._request_reported:
                self.report("port 1: the BIS is silent; sending it the start request, as VitalRecorder does")
                self._request_reported = True

    def step(self) -> None:
        data = self.bis.read()
        if data:
            self.bytes_in += len(data)
            for frame in self.reader.feed(data, self.elapsed()):
                self.handle(frame)
        elif not self.bis.is_open:
            time.sleep(0.05)
        self.wake_tick()
        self.ascii_tick()

    def check_silence(self) -> None:
        if not self.silence_hinted and self.bytes_in == 0 and self.elapsed() >= SILENCE_HINT_S:
            self.silence_hinted = True
            self.report(SILENCE_HINT.format(self.elapsed()))

    def status_line(self) -> str:
        now = self.elapsed()
        t_prev, bytes_prev, types_prev = self._window
        span = max(now - t_prev, 1e-6)
        rate = (self.bytes_in - bytes_prev) / span
        eeg = (self.types[TYPE_EEG] - types_prev[TYPE_EEG]) / span
        values = (self.types[TYPE_PROCESSED] - types_prev[TYPE_PROCESSED]) / span
        self._window = (now, self.bytes_in, Counter(self.types))

        clock = datetime.datetime.now().strftime("%H:%M:%S")
        if not self.bis.is_open:
            head = "BIS port closed"
        elif self.last_frame_t is None:
            head = "nothing from the BIS yet"
        elif now - self.last_frame_t > STALE_S:
            head = f"nothing from the BIS for {now - self.last_frame_t:.0f} s"
        elif self.latest is None:
            head = "EEG only, no values yet"
        else:
            v = self.latest
            head = (f"BIS {_value(v['bis'])}  SQI {_value(v['sqi'])}  EMG {_value(v['emg'])}  "
                    f"SEF {_value(v['sef'])}")
        line = (f"{clock}  {head} | in {rate:.0f} B/s, EEG {eeg:.1f}/s, values {values:.1f}/s, "
                f"bad checksums {self.reader.bad_checksum}")
        if self.masimo is not None:
            state = "open" if self.masimo.port.is_open else "closed"
            line += f" | port 2 {state}: {self.masimo.sent} lines, {self.lines_skipped} without data"
        if self.research is not None:
            state = "open" if self.research.port.is_open else "closed"
            line += f" | port 3 {state}: {self.research.sent} sent, {self.research.not_sent} not sent"
        return line

    def counters(self) -> dict:
        out = {"seconds": round(self.elapsed(), 3), "bytes_in": self.bytes_in,
               "frames": self.reader.frames, "bad_checksum": self.reader.bad_checksum,
               "skipped_bytes": self.reader.skipped,
               "types": {("none" if t is None else f"0x{t:02x}"): n
                         for t, n in sorted(self.types.items(), key=lambda kv: kv[0] or 0)},
               "bis_port": {"device": self.bis.spec.device, "errors": self.bis.errors,
                            "reopens": self.bis.reopens, "start_requests": self.start_requests,
                            "acks": self.acks}}
        if self.masimo is not None:
            out["masimo_port"] = {**self.masimo.counters(), "lines_skipped": self.lines_skipped}
        if self.research is not None:
            out["research_port"] = self.research.counters()
        if self.latest is not None:
            out["latest_values"] = self.latest
        return out

    def run(self, seconds: Optional[float] = None, status_s: float = 5.0,
            stop: Optional[threading.Event] = None) -> dict:
        stop = stop or threading.Event()
        outputs = [o for o in (self.masimo, self.research) if o is not None]
        for o in outputs:
            o.start()
        next_status = self.elapsed() + status_s if status_s else None
        try:
            while not stop.is_set():
                self.step()
                self.check_silence()
                now = self.elapsed()
                if next_status is not None and now >= next_status:
                    self.report(self.status_line())
                    next_status = now + status_s
                if seconds is not None and now >= seconds:
                    break
        except KeyboardInterrupt:
            pass
        finally:
            self.bis.close()
            for o in outputs:
                o.stop()
            if self.recorder is not None:
                self.recorder.close(self.counters())
        return self.counters()


def run_bridge(bis: str, masimo: Optional[str] = None, research: Optional[str] = None, *,
               ascii_period: float = 5.0, record: Optional[str] = None, status: float = 5.0,
               seconds: Optional[float] = None, retry: float = 2.0,
               resolvers: Optional[Dict[str, Callable[[], Optional[str]]]] = None,
               opener: Callable = open_port, stop: Optional[threading.Event] = None,
               report: Optional[Callable[[str], None]] = None,
               start_request: Optional[bytes] = None,
               responder: Optional[BisAcknowledger] = None, quiet: bool = False) -> dict:
    """Run the bridge until Ctrl+C, `stop` or `seconds`. `resolvers` (by role:
    bis, masimo, pc) look each device up again on every reopening."""
    resolvers = resolvers or {}
    if report is None:
        def report(line: str) -> None:
            print(line, flush=True)

    def port(role: str, spec: PortSpec) -> Port:
        return Port(LABELS[role], spec, opener=opener, retry_s=retry, report=report,
                    resolve=resolvers.get(role))

    bis_port = port("bis", PortSpec("BIS", bis, BIS_BAUD, dtr=False, rts=False))
    masimo_out = research_out = None
    if masimo:
        masimo_out = Output(port("masimo", PortSpec("MASIMO", masimo, ASCII_BAUD, dtr=OUT_DTR, rts=OUT_RTS)),
                            report=report)
    if research:
        research_out = Output(port("pc", PortSpec("PC", research, BIS_BAUD, dtr=OUT_DTR, rts=OUT_RTS)),
                              report=report, responder=responder or BisAcknowledger())
    bridge = Bridge(bis_port, research_out, masimo_out, ascii_period=ascii_period, report=report,
                    start_request=start_request)
    recorder = None
    if record:
        recorder = bridge.recorder = Recorder(record, time.time() - bridge.elapsed(),
                                              {"bis_port": bis, "masimo_port": masimo, "research_port": research})
        report(f"Recording to {record}_frames.csv")
    if not quiet:
        if start_request:
            report("Listening to the BIS. If it stays silent, the bridge sends it the start request, "
                   "as VitalRecorder does. Ctrl+C to stop.")
        else:
            report("Listening to the BIS (nothing is sent to it). Ctrl+C to stop.")
        if masimo_out is not None:
            report(f"Port 2: one ASCII line every {ascii_period:g} s with the latest values; "
                   f"none while the BIS is silent.")
    counters = bridge.run(seconds=seconds, status_s=status, stop=stop)
    if quiet:
        return counters

    types = ", ".join(f"{t} {n}" for t, n in counters["types"].items()) or "none"
    report(f"\nStopped after {counters['seconds']:.0f} s: {counters['bytes_in']} bytes, "
           f"{counters['frames']} frames ({types}), {counters['bad_checksum']} with a bad checksum.")
    bp = counters["bis_port"]
    if bp["start_requests"]:
        report(f"Port 1: {bp['start_requests']} start requests sent, {bp['acks']} acknowledged.")
    if masimo_out is not None:
        mp = counters["masimo_port"]
        report(f"Port 2: {mp['sent']} ASCII lines sent, {mp['not_sent']} not sent, "
               f"{mp['lines_skipped']} skipped without BIS data, {mp['bytes_received']} bytes received from Masimo.")
    if research_out is not None:
        rp = counters["research_port"]
        report(f"Port 3: {rp['sent']} frames sent, {rp['not_sent']} not sent, "
               f"{rp['bytes_received']} bytes received from the PC.")
    if recorder is not None:
        report(f"Saved {recorder.prefix}_frames.csv and _summary.json")
    return counters
