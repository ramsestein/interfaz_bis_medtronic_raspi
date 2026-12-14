"""
A test for each cable, run when its adapter is assigned (`./bridge setup`)
or whenever asked (`./bridge test [bis|masimo|pc]`).

  bis     Listens at 57600: the BIS binary must arrive. If the BIS is silent it
          gets the start request (when known) and is listened to again. If
          nothing arrives, listens at 9600 in case the BIS is in ASCII mode.
  masimo  Sends 3 ASCII lines, one every 5 s, as the BIS does: with the BIS's
          values if it is assigned and talking, else without data (all 0.0).
          The same bytes coming back (an echo) mean a loopback plug: the adapter
          works. Otherwise asks whether the other end got them.
  pc      1) PC -> Pi: waits for VitalRecorder's start request (VitalRecorder
          sends it when it connects to a silent BIS), acknowledges it as the BIS
          does and, if no start request is known yet, learns it.
          2) Pi -> PC: forwards the BIS to the PC for 15 s and asks whether
          VitalRecorder shows the EEG.
"""
import datetime
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

import serial

from bisbridge.ascii_out import build_line, empty_blocks
from bisbridge.bridge import ASCII_BAUD, BIS_BAUD, OUT_DTR, OUT_RTS, BisAcknowledger, run_bridge
from bisbridge.ports import PortSpec, open_error, open_port
from bisbridge.protocol import (TYPE_EEG, Frame, FrameReader, describe_request, has_values, is_ack,
                                parse_start_request, processed_raw, processed_values)

OK, FAIL, UNSURE = "ok", "fail", "unconfirmed"


@dataclass
class Result:
    status: str
    detail: str
    learned_request: Optional[bytes] = None

    @property
    def ok(self) -> bool:
        return self.status == OK

    def line(self) -> str:
        return f"{self.status.upper()}: {self.detail}"


@dataclass
class Timings:
    bis_listen_s: float = 3.0
    ascii_listen_s: float = 6.0
    masimo_lines: int = 3
    masimo_period_s: float = 5.0
    masimo_tail_s: float = 1.5      # listening for an echo after the last line
    pc_wait_s: float = 60.0
    pc_quiet_s: float = 0.5         # the request is complete after this long without bytes
    pc_forward_s: float = 15.0
    status_s: float = 5.0


def yes_no(answer: str) -> Optional[bool]:
    answer = answer.strip().lower()
    # s/si/sí still mean yes: the prompts were Spanish at first, and installed Pis are used by Spanish speakers.
    if answer in ("y", "yes", "s", "si", "sí"):
        return True
    if answer in ("n", "no"):
        return False
    return None


def preview(data: bytes, n: int = 24) -> str:
    text = "".join(chr(b) if 32 <= b < 127 else "." for b in data[:n])
    return f"{data[:n].hex(' ')}  ({text})"


def listen(ser, seconds: float) -> bytes:
    data = bytearray()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        data += ser.read(ser.in_waiting or 1)
    return bytes(data)


# ---------------------------------------------------------------- the BIS

@dataclass
class Snapshot:
    data: bytes
    frames: List[Frame]          # data frames, without acknowledgements
    woke: bool                   # the BIS was silent and got the start request

    @property
    def values_frames(self) -> List[Frame]:
        return [f for f in self.frames if has_values(f)]

    @property
    def raw_blocks(self) -> Optional[list]:
        frames = self.values_frames
        return processed_raw(frames[-1].data) if frames else None

    @property
    def latest(self) -> Optional[dict]:
        frames = self.values_frames
        return processed_values(frames[-1].data)[2] if frames else None


def listen_bis(device: str, opener: Callable = open_port, start_request: Optional[bytes] = None,
               listen_s: float = 3.0) -> Snapshot:
    """What the BIS sends in listen_s at 57600. If it is silent and a start
    request is given, sends it (as VitalRecorder does) and listens again."""
    ser = opener(PortSpec("BIS", device, BIS_BAUD, dtr=False, rts=False))
    woke = False
    try:
        data = listen(ser, listen_s)
        if not data and start_request:
            ser.write(start_request)
            woke = True
            data = listen(ser, listen_s)
    finally:
        ser.close()
    frames = [f for f in FrameReader().feed(data) if not is_ack(f)]
    return Snapshot(data, frames, woke)


def _fmt(v) -> str:
    return "-" if v is None else f"{v:.1f}"


def check_bis(device: str, opener: Callable = open_port, start_request: Optional[bytes] = None,
             timings: Timings = Timings()) -> Result:
    try:
        snap = listen_bis(device, opener, start_request, timings.bis_listen_s)
        if len(snap.frames) >= 3:
            eeg = sum(f.msg_type == TYPE_EEG for f in snap.frames)
            detail = (f"the BIS binary arrives: {len(snap.frames)} frames in {timings.bis_listen_s:g} s "
                      f"(EEG {eeg}, values {len(snap.values_frames)})")
            v = snap.latest
            if v is not None:
                detail += f"; BIS {_fmt(v['bis'])}, SQI {_fmt(v['sqi'])}, EMG {_fmt(v['emg'])}"
                if v["bis"] is None:
                    detail += " (the BIS is not computing yet: is the sensor on and its check finished?)"
            if snap.woke:
                detail = "the BIS was silent and started with the start request; " + detail
            return Result(OK, detail)
        ser = opener(PortSpec("BIS", device, ASCII_BAUD, dtr=False, rts=False))
        try:
            text = listen(ser, timings.ascii_listen_s)
        finally:
            ser.close()
    except (serial.SerialException, OSError, ValueError) as e:
        return Result(FAIL, open_error(device, e))
    if b"|" in text and b"\r\n" in text:
        return Result(FAIL, "the BIS is sending ASCII (9600): set its serial output to Binary in the BIS menu")
    if snap.data:
        return Result(FAIL, f"bytes arrive but no BIS frames at 57600 ({len(snap.data)} bytes: "
                            f"{preview(snap.data, 12)}): is it the BIS, and in binary mode?")
    if snap.woke:
        return Result(FAIL, "nothing arrives, not even after the start request: is the BIS on, with its serial "
                            "output set to binary, and the cable well plugged in at both ends?")
    return Result(UNSURE, "nothing arrives. After power-on or a mode change the BIS stays silent until it gets "
                          "the start request, and the bridge does not have it yet (or runs with --listen-only). "
                          "Test the PC cable, which learns it from VitalRecorder (./bridge test pc), or set it "
                          "with ./bridge request, then repeat: ./bridge test bis")


# ---------------------------------------------------------------- Masimo

def check_masimo(device: str, opener: Callable = open_port, blocks: Optional[list] = None,
                ask: Optional[Callable[[str], str]] = None, out: Callable[[str], None] = print,
                timings: Timings = Timings(),
                wallclock: Callable[[], datetime.datetime] = datetime.datetime.now) -> Result:
    real = blocks is not None
    blocks = blocks if real else empty_blocks()
    n, period = timings.masimo_lines, timings.masimo_period_s
    what = "with the BIS's values" if real else "without data (all 0.0, as with no sensor)"
    out(f"  Sending {n} ASCII lines at 9600, one every {period:g} s, as the BIS does, {what}...")
    try:
        ser = opener(PortSpec("MASIMO", device, ASCII_BAUD, dtr=OUT_DTR, rts=OUT_RTS))
    except (serial.SerialException, OSError, ValueError) as e:
        return Result(FAIL, open_error(device, e))
    sent: List[bytes] = []
    back = bytearray()
    try:
        for k in range(n):
            line = build_line(blocks, wallclock())
            ser.write(line)
            sent.append(line)
            back += listen(ser, period if k < n - 1 else timings.masimo_tail_s)
    except (serial.SerialException, OSError) as e:
        return Result(FAIL, f"writing to {device} failed: {e}")
    finally:
        ser.close()
    back = bytes(back)
    if any(line in back for line in sent):
        return Result(OK, "the adapter sends and receives: what it sends comes back (loopback plug, or pins 2 "
                          "and 3 joined). It still has to be tested connected to Masimo")
    extra = f" Also, {len(back)} bytes arrived from Masimo: {preview(back)}." if back else ""
    if ask is None:
        return Result(UNSURE, f"{n} lines sent; nobody confirmed that they arrive.{extra}")
    answer = yes_no(ask("  Did the other end (Masimo, or a PC with a terminal at 9600 8N1) receive them? "
                        "[y/n, Enter = don't know] "))
    if answer:
        return Result(OK, f"the other end receives the ASCII lines.{extra}")
    if answer is False:
        return Result(FAIL, "the lines do not arrive. A female-female null-modem (it crosses pins 2 and 3) must "
                            "go between the adapter and Masimo's cable: the BIS transmits on pin 2 and the "
                            "adapter on pin 3. To test only the adapter, join pins 2 and 3 of its connector and "
                            f"repeat: there must be an echo.{extra}")
    return Result(UNSURE, f"{n} lines sent; not confirmed that they arrive.{extra}")


# ---------------------------------------------------------------- research PC

def wait_for_request(device: str, opener: Callable, timings: Timings,
                     out: Callable[[str], None]) -> tuple:
    """Phase 1: (acknowledger, bytes received, skipped with Ctrl+C)."""
    ack = BisAcknowledger()
    got = bytearray()
    ser = opener(PortSpec("PC", device, BIS_BAUD, dtr=OUT_DTR, rts=OUT_RTS))
    skipped = False
    try:
        end = time.monotonic() + timings.pc_wait_s
        last = None
        while time.monotonic() < end:
            data = ser.read(ser.in_waiting or 1)
            now = time.monotonic()
            if data:
                got += data
                last = now
                reply = ack(data)
                if reply:
                    ser.write(reply)
            elif ack.frames and now - last >= timings.pc_quiet_s:
                break
    except KeyboardInterrupt:
        skipped = True
        out("     Skipped.")
    finally:
        ser.close()
    return ack, bytes(got), skipped


def check_pc(device: str, opener: Callable = open_port, bis_device: Optional[str] = None,
            start_request: Optional[bytes] = None, ask: Optional[Callable[[str], str]] = None,
            out: Callable[[str], None] = print, timings: Timings = Timings(),
            forward: Callable = run_bridge) -> Result:
    learned = None

    def learn(request: bytes) -> None:
        nonlocal learned
        try:
            parse_start_request(request)
        except ValueError:
            return
        if start_request is None and learned is None:
            learned = request
            out("     Saving it as the start request, to wake the BIS when it is silent.")
        elif start_request is not None and request != start_request:
            out("     It differs from the saved start request, which is kept (./bridge request to change it).")

    # 1) PC -> Pi
    out("  1) PC to Pi. On the research PC, in VitalRecorder, connect the BIS on the COM port of this cable "
        "(if it was already connected, remove it and add it again): hearing nothing, VitalRecorder sends the "
        "start request.")
    out(f"     Waiting up to {timings.pc_wait_s:g} s (Ctrl+C to skip this wait)...")
    try:
        ack, got, skipped = wait_for_request(device, opener, timings, out)
    except (serial.SerialException, OSError, ValueError) as e:
        return Result(FAIL, open_error(device, e))
    if ack.request:
        pc_to_pi = True
        out(f"     VitalRecorder's start request arrived: {describe_request(ack.request)}. "
            f"Answered as the BIS does.")
        learn(ack.request)
    elif got:
        pc_to_pi = None
        out(f"     {len(got)} bytes arrived from the PC, but not the start request: {preview(got, 16)}. "
            f"Is VitalRecorder at 57600?")
    else:
        pc_to_pi = None if skipped else False
        if not skipped:
            out(f"     VitalRecorder sent nothing in {timings.pc_wait_s:g} s.")

    # 2) Pi -> PC
    pi_to_pc = None
    sent = 0
    if bis_device is None:
        out("  2) Pi to PC cannot be tested without the BIS assigned. Once it is: ./bridge test pc")
    else:
        out(f"  2) Pi to PC. Forwarding the BIS to the PC for {timings.pc_forward_s:g} s: check whether "
            f"VitalRecorder shows the EEG wave and the numbers.")
        responder = BisAcknowledger()
        counters = forward(bis_device, None, device, seconds=timings.pc_forward_s, status=timings.status_s,
                           opener=opener, start_request=start_request or learned, responder=responder,
                           report=lambda line: out("     " + line.strip()), quiet=True)
        sent = counters["research_port"]["sent"]
        if responder.echoed:
            return Result(OK, "the adapter sends and receives: the frames it sends come back (loopback plug, "
                              "or pins 2 and 3 joined). It still has to be tested connected to the PC", learned)
        if responder.request:
            pc_to_pi = True
            out(f"     VitalRecorder's start request arrived: {describe_request(responder.request)}.")
            learn(responder.request)
        if sent == 0:
            out("     The BIS sent nothing to forward (./bridge test bis).")
        else:
            out(f"     {sent} frames sent to the PC.")
            if ask is not None:
                pi_to_pc = yes_no(ask("  Does VitalRecorder show the BIS's EEG and numbers? "
                                      "[y/n, Enter = don't know] "))

    cable_hint = ("The cable between the Pi's adapter and the PC's must be a null-modem (it crosses pins 2 "
                  "and 3; female-female if both adapters are male), and in VitalRecorder the BIS must be on the "
                  "COM port of the PC's adapter.")
    if pi_to_pc:
        if pc_to_pi:
            return Result(OK, "both directions: VitalRecorder sends its start request and shows the BIS", learned)
        return Result(OK, "VitalRecorder shows the BIS", learned)
    if pi_to_pc is False:
        if pc_to_pi:
            return Result(FAIL, f"PC to Pi works, but VitalRecorder does not show the BIS although {sent} frames "
                                f"were sent to it: the cable does not carry Pi to PC. {cable_hint}", learned)
        return Result(FAIL, f"VitalRecorder does not show the BIS although {sent} frames were sent to it. "
                            f"{cable_hint}", learned)
    if pc_to_pi:
        return Result(UNSURE, "PC to Pi works; it is still to be seen whether VitalRecorder shows the BIS", learned)
    if pc_to_pi is False and sent == 0:
        return Result(FAIL, f"nothing arrives from VitalRecorder. {cable_hint}", learned)
    return Result(UNSURE, "not confirmed in either direction", learned)
