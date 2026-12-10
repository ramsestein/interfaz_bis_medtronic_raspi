"""
A test for each cable, run when its adapter is assigned (`./puente configurar`)
or whenever asked (`./puente probar [bis|masimo|pc]`).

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

OK, FAIL, UNSURE = "bien", "mal", "sin confirmar"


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
    if answer in ("s", "si", "sí", "y", "yes"):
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
            detail = (f"llega el binario del BIS: {len(snap.frames)} tramas en {timings.bis_listen_s:g} s "
                      f"(EEG {eeg}, valores {len(snap.values_frames)})")
            v = snap.latest
            if v is not None:
                detail += f"; BIS {_fmt(v['bis'])}, SQI {_fmt(v['sqi'])}, EMG {_fmt(v['emg'])}"
                if v["bis"] is None:
                    detail += " (el BIS aún no calcula: ¿sensor puesto y chequeo terminado?)"
            if snap.woke:
                detail = "el BIS callaba y ha arrancado con la petición de arranque; " + detail
            return Result(OK, detail)
        ser = opener(PortSpec("BIS", device, ASCII_BAUD, dtr=False, rts=False))
        try:
            text = listen(ser, timings.ascii_listen_s)
        finally:
            ser.close()
    except (serial.SerialException, OSError, ValueError) as e:
        return Result(FAIL, open_error(device, e))
    if b"|" in text and b"\r\n" in text:
        return Result(FAIL, "el BIS está enviando ASCII (9600): pon su salida serie en binario en el menú del BIS")
    if snap.data:
        return Result(FAIL, f"llegan bytes pero no tramas del BIS a 57600 ({len(snap.data)} bytes: "
                            f"{preview(snap.data, 12)}): ¿es el BIS, y en modo binario?")
    if snap.woke:
        return Result(FAIL, "no llega nada, ni tras la petición de arranque: ¿BIS encendido, salida serie en "
                            "binario y cable bien puesto en los dos lados?")
    return Result(UNSURE, "no llega nada. Tras encenderlo o cambiar de modo, el BIS calla hasta que recibe la "
                          "petición de arranque, y aún no la tengo (o va con --solo-escuchar). Prueba el cable "
                          "del PC, que la aprende de VitalRecorder (./puente probar pc), o dámela con "
                          "./puente peticion, y repite: ./puente probar bis")


# ---------------------------------------------------------------- Masimo

def check_masimo(device: str, opener: Callable = open_port, blocks: Optional[list] = None,
                ask: Optional[Callable[[str], str]] = None, out: Callable[[str], None] = print,
                timings: Timings = Timings(),
                wallclock: Callable[[], datetime.datetime] = datetime.datetime.now) -> Result:
    real = blocks is not None
    blocks = blocks if real else empty_blocks()
    n, period = timings.masimo_lines, timings.masimo_period_s
    what = "con los valores del BIS" if real else "sin datos (todo a 0.0, como sin sensor)"
    out(f"  Envío {n} líneas ASCII a 9600, una cada {period:g} s, como el BIS, {what}...")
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
        return Result(FAIL, f"fallo al escribir en {device}: {e}")
    finally:
        ser.close()
    back = bytes(back)
    if any(line in back for line in sent):
        return Result(OK, "el adaptador envía y recibe: vuelve lo mismo que envía (tapón de lazo, o patillas 2 "
                          "y 3 unidas). Falta probarlo conectado a Masimo")
    extra = f" Además llegan {len(back)} bytes desde Masimo: {preview(back)}." if back else ""
    if ask is None:
        return Result(UNSURE, f"{n} líneas enviadas; nadie ha confirmado que lleguen.{extra}")
    answer = yes_no(ask("  ¿Las ha recibido la otra punta (Masimo, o un PC con un terminal a 9600 8N1)? "
                        "[s/n, Enter = no lo sé] "))
    if answer:
        return Result(OK, f"la otra punta recibe las líneas ASCII.{extra}")
    if answer is False:
        return Result(FAIL, "las líneas no llegan. Entre el adaptador y el cable de Masimo tiene que ir un "
                            "null-modem hembra-hembra (cruza las patillas 2 y 3): el BIS transmite por la 2 y el "
                            "adaptador por la 3. Para probar solo el adaptador, une las patillas 2 y 3 de su "
                            f"conector y repite: tiene que salir eco.{extra}")
    return Result(UNSURE, f"{n} líneas enviadas; sin confirmar que lleguen.{extra}")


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
        out("     Saltado.")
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
            out("     La guardo como petición de arranque, para despertar al BIS cuando calle.")
        elif start_request is not None and request != start_request:
            out("     Es distinta de la petición guardada; no la cambio (./puente peticion para cambiarla).")

    # 1) PC -> Pi
    out("  1) Del PC a la Pi. En el PC de investigación, en VitalRecorder, conecta el BIS en el puerto COM de "
        "este cable (si ya estaba conectado, quítalo y vuelve a añadirlo): como no oye nada, VitalRecorder "
        "envía la petición de arranque.")
    out(f"     Espero hasta {timings.pc_wait_s:g} s (Ctrl+C para saltar esta espera)...")
    try:
        ack, got, skipped = wait_for_request(device, opener, timings, out)
    except (serial.SerialException, OSError, ValueError) as e:
        return Result(FAIL, open_error(device, e))
    if ack.request:
        pc_to_pi = True
        out(f"     Llega la petición de arranque de VitalRecorder: {describe_request(ack.request)}. "
            f"Contestada como el BIS.")
        learn(ack.request)
    elif got:
        pc_to_pi = None
        out(f"     Llegan {len(got)} bytes del PC, pero no la petición de arranque: {preview(got, 16)}. "
            f"¿VitalRecorder a 57600?")
    else:
        pc_to_pi = None if skipped else False
        if not skipped:
            out(f"     VitalRecorder no ha enviado nada en {timings.pc_wait_s:g} s.")

    # 2) Pi -> PC
    pi_to_pc = None
    sent = 0
    if bis_device is None:
        out("  2) Sin el BIS asignado no puedo probar de la Pi al PC. Cuando lo esté: ./puente probar pc")
    else:
        out(f"  2) De la Pi al PC. Reenvío el BIS al PC durante {timings.pc_forward_s:g} s: mira si VitalRecorder "
            f"muestra la curva del EEG y los números.")
        responder = BisAcknowledger()
        counters = forward(bis_device, None, device, seconds=timings.pc_forward_s, status=timings.status_s,
                           opener=opener, start_request=start_request or learned, responder=responder,
                           report=lambda line: out("     " + line.strip()), quiet=True)
        sent = counters["research_port"]["sent"]
        if responder.echoed:
            return Result(OK, "el adaptador envía y recibe: vuelven las mismas tramas que envía (tapón de lazo, "
                              "o patillas 2 y 3 unidas). Falta probarlo conectado al PC", learned)
        if responder.request:
            pc_to_pi = True
            out(f"     Llega la petición de arranque de VitalRecorder: {describe_request(responder.request)}.")
            learn(responder.request)
        if sent == 0:
            out("     El BIS no ha mandado nada que reenviar (./puente probar bis).")
        else:
            out(f"     {sent} tramas enviadas al PC.")
            if ask is not None:
                pi_to_pc = yes_no(ask("  ¿VitalRecorder muestra el EEG y los números del BIS? "
                                      "[s/n, Enter = no lo sé] "))

    cable_hint = ("El cable entre el adaptador de la Pi y el del PC tiene que ser null-modem (cruza las patillas "
                  "2 y 3; hembra-hembra si los dos adaptadores son macho), y en VitalRecorder el BIS tiene que "
                  "estar en el puerto COM del adaptador del PC.")
    if pi_to_pc:
        if pc_to_pi:
            return Result(OK, "en los dos sentidos: VitalRecorder envía su petición de arranque y muestra el BIS",
                          learned)
        return Result(OK, "VitalRecorder muestra el BIS", learned)
    if pi_to_pc is False:
        if pc_to_pi:
            return Result(FAIL, f"del PC a la Pi sí llega, pero VitalRecorder no muestra el BIS aunque se le "
                                f"enviaron {sent} tramas: el cable no lleva de la Pi al PC. {cable_hint}", learned)
        return Result(FAIL, f"VitalRecorder no muestra el BIS aunque se le enviaron {sent} tramas. {cable_hint}",
                      learned)
    if pc_to_pi:
        return Result(UNSURE, "del PC a la Pi llega bien; falta ver que VitalRecorder muestre el BIS", learned)
    if pc_to_pi is False and sent == 0:
        return Result(FAIL, f"no llega nada de VitalRecorder. {cable_hint}", learned)
    return Result(UNSURE, "sin confirmar en ningún sentido", learned)
