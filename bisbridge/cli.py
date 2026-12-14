"""
./bridge: set up, test and start the BIS bridge from a terminal (SSH on the Pi,
or Windows).

  setup [role...]       assign each USB-serial adapter to its role, plugging
                        them in one at a time when asked, and test its cable
  test [role...]        test the cables again (by default every assigned role)
  start                 start the bridge with the saved configuration
  show                  the configuration, where each adapter is now, the last tests
  request [FILE|HEX]    show or set the start request for a silent BIS

Roles: bis (port 1, binary in), masimo (port 2, ASCII out), pc (port 3, binary
out to VitalRecorder).

The commands and options were Spanish before the English rename. Pis already
installed (and their bis-puente service) still run them, so the Spanish names
remain as aliases: configurar, probar, arrancar, ver, peticion; --sin-prueba,
--puerto, --grabar, --estado, --segundos, --servicio, --borrar, --solo-escuchar.
"""
import argparse
import datetime
import os
import shutil
import subprocess
import sys
import time
from typing import Callable, List, Optional

from bisbridge import cable_tests as ct
from bisbridge import config as cfg
from bisbridge.bridge import run_bridge
from bisbridge.config import LABELS, ROLES
from bisbridge.ports import (HOW, OLD_SERVICE, SERVICE, assigned_devices, describe, find_port, identity,
                             identity_warning, installed_service, list_adapters, open_port)
from bisbridge.protocol import describe_request

# English command -> its Spanish alias (the name used before the English rename)
ALIASES = {"setup": "configurar", "test": "probar", "start": "arrancar", "show": "ver", "request": "peticion"}
COMMANDS = {**{name: name for name in ALIASES}, **{alias: name for name, alias in ALIASES.items()}}
PLUG_WAIT_S = 5.0            # how long to wait for a just-plugged adapter to show up
SHORT = {"bis": "Port 1 (BIS)", "masimo": "Port 2 (Masimo)", "pc": "Port 3 (PC)"}
CONNECT_HINT = {
    "bis": "Connect its adapter to the BIS, directly or with its cable (BIS on, with its serial output set to binary).",
    "masimo": ("Connect it to Masimo with a female-female null-modem and the Masimo cable that went to the BIS. "
               "Without Masimo: to a PC's adapter, also through a null-modem, with a terminal at 9600 8N1 "
               "(PuTTY), or to a loopback plug (pins 2 and 3 joined) to test only the adapter."),
    "pc": "Connect its null-modem cable to the research PC's adapter, with VitalRecorder open on that PC.",
}


def service_running(name: str) -> bool:
    if os.name != "posix" or shutil.which("systemctl") is None:
        return False
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", name], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_running_service() -> Optional[str]:
    """The bridge's systemd service if it is running, under its new or its old name; else None."""
    for name in (SERVICE, OLD_SERVICE):
        if service_running(name):
            return name
    return None


class Session:
    """What every command needs: the configuration and how to talk to the person."""

    def __init__(self, config_path: str, ask: Callable[[str], str], out: Callable[[str], None],
                 ports_fn: Callable[[], list], opener: Callable, listen_only: bool,
                 timings: ct.Timings, sleep: Callable[[float], None] = time.sleep):
        self.config_path = config_path
        self.loaded_from = cfg.source(config_path)       # puente.json while there is no bridge.json
        self.config = cfg.load(config_path)
        self.ask = ask
        self.out = out
        self.ports_fn = ports_fn
        self.opener = opener
        self.listen_only = listen_only
        self.timings = timings
        self.sleep = sleep

    @property
    def roles(self) -> dict:
        return self.config.setdefault("roles", {})

    @property
    def start_request(self) -> Optional[bytes]:
        return None if self.listen_only else cfg.start_request(self.config)

    def save(self) -> None:
        cfg.save(self.config_path, self.config)

    def device(self, role: str) -> Optional[str]:
        saved = self.roles.get(role)
        if saved is None:
            return None
        port, _ = find_port(saved, self.ports_fn())
        return port.device if port is not None else None

    # ------------------------------------------------------------ cable tests

    def test(self, role: str, device: Optional[str] = None) -> ct.Result:
        """Runs the cable test of the role and shows its result. The result is
        saved when it is the assigned adapter, not a port given by hand."""
        assigned = device is None
        device = device or self.device(role)
        if device is None:
            result = ct.Result(ct.FAIL, "the adapter is not connected")
        elif role == "bis":
            self.out(f"  Listening to the BIS on {device}...")
            result = ct.check_bis(device, self.opener, self.start_request, self.timings)
        elif role == "masimo":
            result = ct.check_masimo(device, self.opener, self.bis_blocks(), self.ask, self.out, self.timings)
        else:
            result = ct.check_pc(device, self.opener, self.device("bis"), self.start_request, self.ask,
                                 self.out, self.timings)
        self.out(f"  Result: {result.line()}")
        changed = False
        if assigned:
            self.config.setdefault("tests", {})[role] = {"when": cfg.now_iso(), "status": result.status,
                                                         "detail": result.detail}
            changed = True
        if result.learned_request and not self.config.get("start_request"):
            self.config["start_request"] = result.learned_request.hex(" ")
            self.out(f"  Start request saved in {os.path.basename(self.config_path)}.")
            changed = True
        if changed:
            self.save()
        return result

    def bis_blocks(self) -> Optional[list]:
        """The BIS's latest values, for the Masimo test lines; None if not available."""
        device = self.device("bis")
        if device is None:
            return None
        self.out("  Reading the BIS's values for the test lines...")
        try:
            snap = ct.listen_bis(device, self.opener, self.start_request, self.timings.bis_listen_s)
        except Exception as e:
            self.out(f"  Cannot read the BIS ({e}).")
            return None
        if snap.raw_blocks is None:
            self.out("  The BIS gives no values.")
        return snap.raw_blocks

    def test_with_retries(self, role: str) -> ct.Result:
        while True:
            result = self.test(role)
            if result.ok:
                return result
            if not ct.yes_no(self.ask("  Repeat the test? [y/N] ")):
                return result


# ---------------------------------------------------------------- setup

def owners(s: Session, ports) -> dict:
    """Device -> the role whose saved adapter it is, for the adapters connected now."""
    out = {}
    for role, saved in s.roles.items():
        port, _ = find_port(saved, ports)
        if port is not None:
            out.setdefault(port.device, role)
    return out


def take(s: Session, role: str, port) -> bool:
    """True if the port can be this role. If it is another role's adapter, asks
    to move it here, and that role is left unassigned."""
    other = owners(s, s.ports_fn()).get(port.device)
    if other is None or other == role:
        return True
    name = SHORT.get(other, other)
    if not ct.yes_no(s.ask(f"  {port.device} is {name}. Move it to {SHORT[role]}? "
                           f"{name} will be left unassigned. [y/N] ")):
        return False
    s.roles.pop(other, None)
    s.config.get("tests", {}).pop(other, None)
    s.out(f"  {name}: unassigned.")
    return True


def choose_adapter(s: Session, role: str):
    """The adapter the person plugs in (or picks), or "skip" or "quit". The ones
    assigned to another role are listed apart, and picking one moves it here."""
    while True:
        before = s.ports_fn()
        owner = owners(s, before)
        free = [p for p in before if owner.get(p.device, role) == role]
        taken = [p for p in before if owner.get(p.device, role) != role]
        offered = free + taken
        if free:
            s.out("  Connected and free:")
            for k, p in enumerate(free, 1):
                mark = "   (already this port)" if owner.get(p.device) == role else ""
                s.out(f"    {k}. {describe(p)}{mark}")
        else:
            s.out("  No free adapter is connected.")
        if taken:
            s.out("  Already assigned to another port (picking one moves it here):")
            for k, p in enumerate(taken, len(free) + 1):
                s.out(f"    {k}. {describe(p)}   ({SHORT.get(owner[p.device], owner[p.device])})")
        answer = s.ask("  Plug it in and press Enter, or type a number (s = skip, q = quit): ").strip().lower()
        if answer == "q":
            return "quit"
        if answer == "s":
            return "skip"
        if answer.isdigit():
            n = int(answer)
            if 1 <= n <= len(offered):
                if take(s, role, offered[n - 1]):
                    return offered[n - 1]
                continue
            s.out(f"  There is no {n} in the list.")
            continue
        if answer:
            s.out("  Press Enter, or type a number, s or q.")
            continue
        known = {p.device for p in before}
        waited, new = 0.0, []
        while True:
            new = [p for p in s.ports_fn() if p.device not in known]
            if new or waited >= PLUG_WAIT_S:
                break
            s.sleep(0.5)
            waited += 0.5
        if len(new) == 1:
            if take(s, role, new[0]):
                return new[0]
            continue
        if not new:
            s.out("  No new adapter appeared. Plug it in (or type its number if it was already connected).")
        else:
            s.out(f"  {len(new)} adapters appeared at once: plug them in one at a time, "
                  f"or type the number of the right one.")


def skipped_line(s: Session, role: str) -> str:
    saved = s.roles.get(role)
    if saved is None:
        return "  Skipped: still unassigned."
    port, _ = find_port(saved, s.ports_fn())
    where = describe(port) if port is not None else f"{saved.get('device')} (not connected now)"
    return f"  Skipped: still {where}"


def setup(s: Session, only: Optional[List[str]] = None, test: bool = True) -> bool:
    """Asks for each role in turn, saving after each one. False if the person quit."""
    todo = [r for r, _ in ROLES if not only or r in only]
    s.out("BIS bridge setup. For each port: plug in its USB-serial adapter when asked and press Enter (or type "
          "the number of one already connected)" + (", and its cable is tested." if test else "."))
    s.out("s = skip this port (it stays as it was), q = quit (what is already assigned stays saved).")
    for role in todo:
        s.out(f"\n{LABELS[role]}")
        if test:
            s.out(f"  {CONNECT_HINT[role]}")
        chosen = choose_adapter(s, role)
        if chosen == "quit":
            s.out("Quitting.")
            return False
        if chosen == "skip":
            s.out(skipped_line(s, role))
            continue
        s.out(f"  {SHORT[role]} = {describe(chosen)}")
        warning = identity_warning(chosen, s.ports_fn())
        if warning:
            s.out(f"  Note: {warning}.")
        s.roles[role] = identity(chosen)
        s.config.setdefault("tests", {}).pop(role, None)
        s.save()
        if test:
            s.out("  Cable test:")
            s.test_with_retries(role)
    bis_test = s.config.get("tests", {}).get("bis")
    if test and bis_test and bis_test["status"] != ct.OK and s.start_request and s.device("bis"):
        s.out(f"\n{LABELS['bis']}")
        s.out("  Now that the start request is known, testing the BIS again:")
        s.test("bis")
    s.out(f"\nSaved in {s.config_path}:")
    s.out(format_roles(s))
    if "bis" not in s.roles:
        s.out("Port 1 (BIS) is not assigned: the bridge does not start without it (./bridge setup bis).")
    return True


def format_roles(s: Session) -> str:
    ports = s.ports_fn()
    tests = s.config.get("tests", {})
    lines = []
    for role, label in ROLES:
        saved = s.roles.get(role)
        if saved is None:
            lines.append(f"  {label}: unassigned")
            continue
        port, how = find_port(saved, ports)
        where = f"now on {port.device} ({HOW[how]})" if port else "not connected now"
        lines.append(f"  {label}:")
        lines.append(f"      {saved.get('description') or '?'}, serial {saved.get('serial_number') or '-'}, "
                     f"USB socket {saved.get('location') or '-'}; {where}")
        test = tests.get(role)
        if test:
            lines.append(f"      last test ({test['when'].replace('T', ' ')}): "
                         f"{test['status'].upper()}: {test['detail']}")
        else:
            lines.append("      not tested")
    return "\n".join(lines)


# ---------------------------------------------------------------- start

def start(s: Session, record: Optional[str] = None, status: float = 5.0, seconds: Optional[float] = None,
          stop=None) -> int:
    if "bis" not in s.roles:
        s.out(f"No port 1 (BIS) in {s.loaded_from}. First: ./bridge setup")
        return 2
    ports = s.ports_fn()
    devices, used = {}, set()
    for role, label in ROLES:
        if role not in s.roles:
            s.out(f"{label}: unassigned")
            continue
        port, how = find_port(s.roles[role], ports)
        if port is not None and port.device in used:
            s.out(f"{label}: {port.device} is already used by another port. Run ./bridge setup again")
            return 2
        if port is not None:
            used.add(port.device)
            s.out(f"{label}: {port.device} ({HOW[how]})")
            devices[role] = port.device
        else:
            s.out(f"{label}: adapter not connected now; looking for it every 2 s")
            devices[role] = s.roles[role].get("device") or role

    def resolver(saved: dict) -> Callable[[], Optional[str]]:
        def resolve() -> Optional[str]:
            port, _ = find_port(saved, s.ports_fn())
            return port.device if port is not None else None
        return resolve

    if record == "auto":
        record = os.path.join(cfg.RECORDINGS, datetime.datetime.now().strftime("bridge_%Y%m%d_%H%M%S"))
    run_bridge(devices["bis"], devices.get("masimo"), devices.get("pc"), record=record, status=status,
               seconds=seconds, resolvers={role: resolver(saved) for role, saved in s.roles.items()},
               opener=s.opener, stop=stop, report=s.out, start_request=s.start_request)
    return 0


# ---------------------------------------------------------------- show, request

def show(s: Session) -> int:
    if not s.config:
        s.out(f"No {s.config_path} yet. Start with: ./bridge setup")
        return 1
    s.out(f"{s.loaded_from} (saved {str(s.config.get('saved', '?')).replace('T', ' ')}):")
    s.out(format_roles(s))
    request = cfg.start_request(s.config)
    s.out("Start request: " + (describe_request(request) if request else
                               "not known yet (./bridge test pc learns it, or set it with ./bridge request)"))
    ports = s.ports_fn()
    others = [p for p in ports if p.device not in assigned_devices(s.roles, ports)]
    if others:
        s.out("Other connected adapters:")
        for p in others:
            s.out(f"  {describe(p)}")
    service = installed_service()
    if service:
        s.out(f"Service {service}: " + ("running" if service_running(service) else "stopped"))
    return 0


def request_command(s: Session, value: Optional[str], delete: bool) -> int:
    name = os.path.basename(s.config_path)
    if delete:
        s.config.pop("start_request", None)
        s.save()
        s.out(f"Start request deleted from {name}.")
        return 0
    if value is None:
        request = cfg.start_request(s.config)
        if request is None:
            s.out("No start request yet. ./bridge test pc learns it from VitalRecorder, or give it: "
                  "./bridge request FILE (the _H2D.bin of a capture) or ./bridge request \"ba ab 00 00 ...\"")
            return 1
        s.out(f"Start request ({describe_request(request)}):")
        s.out(request.hex(" "))
        return 0
    try:
        request = cfg.read_request(value)
    except ValueError as e:
        s.out(str(e))
        return 2
    s.config["start_request"] = request.hex(" ")
    s.save()
    s.out(f"Saved in {name}: {describe_request(request)}")
    return 0


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bridge", description="BIS bridge: set up, test and start.")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    # Each Spanish name and option is a second name of the same command or option (see the module docstring).
    p_setup = sub.add_parser("setup", aliases=[ALIASES["setup"]],
                             help="assign each adapter to its port, one at a time, and test its cable")
    p_setup.add_argument("roles", nargs="*", metavar="ROLE", help="only these: bis, masimo, pc (default: all)")
    p_setup.add_argument("--no-test", "--sin-prueba", action="store_true", help="do not test the cables")
    p_test = sub.add_parser("test", aliases=[ALIASES["test"]], help="test the cables (default: every assigned one)")
    p_test.add_argument("roles", nargs="*", metavar="ROLE", help="bis, masimo or pc")
    p_test.add_argument("--port", "--puerto", metavar="DEVICE",
                        help="test this port (COM3, /dev/ttyUSB0) instead of the saved adapter")
    p_start = sub.add_parser("start", aliases=[ALIASES["start"]], help="start the bridge with the saved configuration")
    p_start.add_argument("--record", "--grabar", nargs="?", const="auto", metavar="PREFIX",
                         help="record the BIS frames (default: in recordings/)")
    p_start.add_argument("--status", "--estado", type=float, default=5.0, metavar="SECONDS",
                         help="seconds between status lines (0: none)")
    p_start.add_argument("--seconds", "--segundos", type=float, metavar="SECONDS",
                         help="stop after this many seconds (default: at Ctrl+C)")
    p_start.add_argument("--service", "--servicio", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("show", aliases=[ALIASES["show"]],
                   help="the configuration, where each adapter is and the last tests")
    p_req = sub.add_parser("request", aliases=[ALIASES["request"]],
                           help="show or set the start request for a silent BIS")
    p_req.add_argument("value", nargs="?", metavar="FILE_OR_HEX",
                       help="file with the request (the _H2D.bin of a capture) or its hex")
    p_req.add_argument("--delete", "--borrar", action="store_true", help="delete the saved one")
    for p in {id(p): p for p in sub.choices.values()}.values():          # aliases share a parser
        p.add_argument("--config", default=cfg.CONFIG, metavar="FILE",
                       help=f"configuration file (default {cfg.CONFIG})")
        p.add_argument("--listen-only", "--solo-escuchar", action="store_true",
                       help="send nothing to the BIS, not even the start request")
    return parser


def main(argv=None, ask: Callable[[str], str] = input, ports_fn: Callable[[], list] = list_adapters,
         opener: Callable = open_port, stop=None, timings: Optional[ct.Timings] = None,
         running_service: Callable[[], Optional[str]] = find_running_service,
         sleep: Callable[[float], None] = time.sleep) -> int:
    args = build_parser().parse_args(argv)
    command = COMMANDS[args.command]            # the English name, whichever name was typed

    def out(line: str) -> None:
        print(line, flush=True)

    s = Session(args.config, ask, out, ports_fn, opener, args.listen_only, timings or ct.Timings(), sleep)
    uses_ports = command in ("setup", "test") or (command == "start" and not args.service)
    service = running_service() if uses_ports else None
    if service:
        out(f"The {service} service is running and has the ports open. Stop it first:\n"
            f"  sudo systemctl stop {service}")
        return 2

    if command in ("setup", "test"):
        unknown = [r for r in args.roles if r not in LABELS]
        if unknown:
            out(f"Unknown role: {', '.join(unknown)}. Use bis, masimo or pc.")
            return 2

    try:
        if command == "setup":
            if not setup(s, args.roles, test=not args.no_test):
                return 1
            if "bis" not in s.roles:
                return 0
            service = installed_service()
            if service:
                out(f"\nThe {service} service starts the bridge when the Pi boots. To start it now:\n"
                    f"  sudo systemctl start {service}")
                return 0
            if ct.yes_no(ask("\nStart the bridge now? [Y/n] ") or "y"):
                return start(s, stop=stop)
            out("Start it whenever you like with: ./bridge start")
            return 0
        if command == "test":
            return probe(s, args.roles, args.port)
    except (KeyboardInterrupt, EOFError):
        out("\nInterrupted. What was already assigned and tested stays saved.")
        return 1
    if command == "start":
        return start(s, record=args.record, status=args.status, seconds=args.seconds, stop=stop)
    if command == "show":
        return show(s)
    return request_command(s, args.value, args.delete)


def probe(s: Session, roles: List[str], device: Optional[str]) -> int:
    if device and len(roles) != 1:
        s.out("With --port, say which role it is: ./bridge test bis --port /dev/ttyUSB0")
        return 2
    roles = roles or [r for r, _ in ROLES if r in s.roles]
    if not roles:
        s.out("Nothing is assigned. Start with: ./bridge setup")
        return 2
    results = {}
    for role in roles:
        s.out(f"\n{LABELS[role]}")
        if role not in s.roles and not device:
            s.out(f"  Unassigned (./bridge setup {role}).")
            continue
        results[role] = s.test(role, device)
    if len(results) > 1:
        s.out("\nSummary:")
        for role, result in results.items():
            s.out(f"  {SHORT[role]}: {result.status.upper()}")
    return 0 if results and all(r.ok for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
