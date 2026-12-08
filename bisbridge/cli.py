"""
./puente: set up, test and start the BIS bridge from a terminal (SSH on the Pi,
or Windows).

  configurar [papel...]   assign each USB-serial adapter to its role, plugging
                          them in one at a time when asked, and test its cable
  probar [papel...]       test the cables again (by default every assigned role)
  arrancar                start the bridge with the saved configuration
  ver                     the configuration, where each adapter is now, the last tests
  peticion [FICHERO|HEX]  show or set the start request for a silent BIS

Roles: bis (port 1, binary in), masimo (port 2, ASCII out), pc (port 3, binary
out to VitalRecorder). English aliases: setup, test, start, show, request.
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
from bisbridge.ports import (HOW, assigned_devices, describe, find_port, identity, identity_warning,
                             list_adapters, open_port)
from bisbridge.protocol import describe_request

SERVICE = "bis-puente"
SERVICE_FILE = f"/etc/systemd/system/{SERVICE}.service"
PLUG_WAIT_S = 5.0            # how long to wait for a just-plugged adapter to show up
SHORT = {"bis": "Puerto 1 (BIS)", "masimo": "Puerto 2 (Masimo)", "pc": "Puerto 3 (PC)"}
CONNECT_HINT = {
    "bis": "Conecta su adaptador al BIS, directo o con su cable (BIS encendido, con la salida serie en binario).",
    "masimo": ("Conéctalo a Masimo con un null-modem hembra-hembra y el cable de Masimo que iba al BIS. Sin "
               "Masimo: a un adaptador de un PC, también con null-modem, con un terminal a 9600 8N1 (PuTTY), o "
               "un tapón de lazo (patillas 2 y 3 unidas) para probar solo el adaptador."),
    "pc": ("Conecta su cable null-modem al adaptador del PC de investigación, con VitalRecorder abierto en ese "
           "PC."),
}


def service_running() -> bool:
    if os.name != "posix" or shutil.which("systemctl") is None:
        return False
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", SERVICE], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def service_installed() -> bool:
    return os.path.isfile(SERVICE_FILE)


class Session:
    """What every command needs: the configuration and how to talk to the person."""

    def __init__(self, config_path: str, ask: Callable[[str], str], out: Callable[[str], None],
                 ports_fn: Callable[[], list], opener: Callable, listen_only: bool,
                 timings: ct.Timings, sleep: Callable[[float], None] = time.sleep):
        self.config_path = config_path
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
            result = ct.Result(ct.FAIL, "el adaptador no está conectado")
        elif role == "bis":
            self.out(f"  Escucho al BIS en {device}...")
            result = ct.check_bis(device, self.opener, self.start_request, self.timings)
        elif role == "masimo":
            result = ct.check_masimo(device, self.opener, self.bis_blocks(), self.ask, self.out, self.timings)
        else:
            result = ct.check_pc(device, self.opener, self.device("bis"), self.start_request, self.ask,
                                 self.out, self.timings)
        self.out(f"  Resultado: {result.line()}")
        changed = False
        if assigned:
            self.config.setdefault("tests", {})[role] = {"when": cfg.now_iso(), "status": result.status,
                                                         "detail": result.detail}
            changed = True
        if result.learned_request and not self.config.get("start_request"):
            self.config["start_request"] = result.learned_request.hex(" ")
            self.out(f"  Petición de arranque guardada en {os.path.basename(self.config_path)}.")
            changed = True
        if changed:
            self.save()
        return result

    def bis_blocks(self) -> Optional[list]:
        """The BIS's latest values, for the Masimo test lines; None if not available."""
        device = self.device("bis")
        if device is None:
            return None
        self.out("  Leo los valores del BIS para las líneas de prueba...")
        try:
            snap = ct.listen_bis(device, self.opener, self.start_request, self.timings.bis_listen_s)
        except Exception as e:
            self.out(f"  No puedo leer el BIS ({e}).")
            return None
        if snap.raw_blocks is None:
            self.out("  El BIS no da valores.")
        return snap.raw_blocks

    def test_with_retries(self, role: str) -> ct.Result:
        while True:
            result = self.test(role)
            if result.ok:
                return result
            if not ct.yes_no(self.ask("  ¿Repetir la prueba? [s/N] ")):
                return result


# ---------------------------------------------------------------- configurar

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
    if not ct.yes_no(s.ask(f"  {port.device} es el {name}. ¿Pasarlo al {SHORT[role]}? "
                           f"El {name} queda sin asignar. [s/N] ")):
        return False
    s.roles.pop(other, None)
    s.config.get("tests", {}).pop(other, None)
    s.out(f"  {name}: sin asignar.")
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
            s.out("  Conectados y libres:")
            for k, p in enumerate(free, 1):
                mark = "   (ya es este puerto)" if owner.get(p.device) == role else ""
                s.out(f"    {k}. {describe(p)}{mark}")
        else:
            s.out("  No hay ningún adaptador libre conectado.")
        if taken:
            s.out("  Ya asignados a otro puerto (si eliges uno, pasa a este):")
            for k, p in enumerate(taken, len(free) + 1):
                s.out(f"    {k}. {describe(p)}   ({SHORT.get(owner[p.device], owner[p.device])})")
        answer = s.ask("  Enchúfalo y pulsa Enter, o escribe un número (s saltar, q salir): ").strip().lower()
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
            s.out(f"  No hay un {n} en la lista.")
            continue
        if answer:
            s.out("  Pulsa Enter, o escribe un número, s o q.")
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
            s.out("  No ha aparecido ningún adaptador nuevo. Enchúfalo (o escribe su número si ya estaba conectado).")
        else:
            s.out(f"  Han aparecido {len(new)} adaptadores a la vez: enchúfalos de uno en uno, "
                  f"o escribe el número del bueno.")


def skipped_line(s: Session, role: str) -> str:
    saved = s.roles.get(role)
    if saved is None:
        return "  Saltado: sigue sin asignar."
    port, _ = find_port(saved, s.ports_fn())
    where = describe(port) if port is not None else f"{saved.get('device')} (no conectado ahora)"
    return f"  Saltado: sigue siendo {where}"


def setup(s: Session, only: Optional[List[str]] = None, test: bool = True) -> bool:
    """Asks for each role in turn, saving after each one. False if the person quit."""
    todo = [r for r, _ in ROLES if not only or r in only]
    s.out("Configuración del puente BIS. Para cada puerto: enchufa su adaptador USB-serie cuando lo pida y pulsa "
          "Enter (o escribe el número de uno ya conectado)" + (", y se prueba su cable." if test else "."))
    s.out("s = saltar este puerto (queda como estaba), q = salir (lo ya asignado queda guardado).")
    for role in todo:
        s.out(f"\n{LABELS[role]}")
        if test:
            s.out(f"  {CONNECT_HINT[role]}")
        chosen = choose_adapter(s, role)
        if chosen == "quit":
            s.out("Salgo.")
            return False
        if chosen == "skip":
            s.out(skipped_line(s, role))
            continue
        s.out(f"  {SHORT[role]} = {describe(chosen)}")
        warning = identity_warning(chosen, s.ports_fn())
        if warning:
            s.out(f"  Ojo: {warning}.")
        s.roles[role] = identity(chosen)
        s.config.setdefault("tests", {}).pop(role, None)
        s.save()
        if test:
            s.out("  Prueba del cable:")
            s.test_with_retries(role)
    bis_test = s.config.get("tests", {}).get("bis")
    if test and bis_test and bis_test["status"] != ct.OK and s.start_request and s.device("bis"):
        s.out(f"\n{LABELS['bis']}")
        s.out("  Ahora que tengo la petición de arranque, vuelvo a probar el BIS:")
        s.test("bis")
    s.out(f"\nGuardado en {s.config_path}:")
    s.out(format_roles(s))
    if "bis" not in s.roles:
        s.out("El puerto 1 (BIS) no está asignado: el puente no arranca sin él (./puente configurar bis).")
    return True


def format_roles(s: Session) -> str:
    ports = s.ports_fn()
    tests = s.config.get("tests", {})
    lines = []
    for role, label in ROLES:
        saved = s.roles.get(role)
        if saved is None:
            lines.append(f"  {label}: sin asignar")
            continue
        port, how = find_port(saved, ports)
        where = f"ahora en {port.device} ({HOW[how]})" if port else "no conectado ahora"
        lines.append(f"  {label}:")
        lines.append(f"      {saved.get('description') or '?'}, serie {saved.get('serial_number') or '-'}, "
                     f"toma USB {saved.get('location') or '-'}; {where}")
        test = tests.get(role)
        if test:
            lines.append(f"      última prueba ({test['when'].replace('T', ' ')}): "
                         f"{test['status'].upper()}: {test['detail']}")
        else:
            lines.append("      sin probar")
    return "\n".join(lines)


# ---------------------------------------------------------------- arrancar

def start(s: Session, record: Optional[str] = None, status: float = 5.0, seconds: Optional[float] = None,
          stop=None) -> int:
    if "bis" not in s.roles:
        s.out(f"No hay puerto 1 (BIS) en {s.config_path}. Primero: ./puente configurar")
        return 2
    ports = s.ports_fn()
    devices, used = {}, set()
    for role, label in ROLES:
        if role not in s.roles:
            s.out(f"{label}: sin asignar")
            continue
        port, how = find_port(s.roles[role], ports)
        if port is not None and port.device in used:
            s.out(f"{label}: {port.device} ya lo usa otro puerto. Repite ./puente configurar")
            return 2
        if port is not None:
            used.add(port.device)
            s.out(f"{label}: {port.device} ({HOW[how]})")
            devices[role] = port.device
        else:
            s.out(f"{label}: adaptador no conectado ahora; lo busco cada 2 s")
            devices[role] = s.roles[role].get("device") or role

    def resolver(saved: dict) -> Callable[[], Optional[str]]:
        def resolve() -> Optional[str]:
            port, _ = find_port(saved, s.ports_fn())
            return port.device if port is not None else None
        return resolve

    if record == "auto":
        record = os.path.join(cfg.RECORDINGS, datetime.datetime.now().strftime("puente_%Y%m%d_%H%M%S"))
    run_bridge(devices["bis"], devices.get("masimo"), devices.get("pc"), record=record, status=status,
               seconds=seconds, resolvers={role: resolver(saved) for role, saved in s.roles.items()},
               opener=s.opener, stop=stop, report=s.out, start_request=s.start_request)
    return 0


# ---------------------------------------------------------------- ver, peticion

def show(s: Session) -> int:
    if not s.config:
        s.out(f"Aún no hay {s.config_path}. Empieza con: ./puente configurar")
        return 1
    s.out(f"{s.config_path} (guardado {str(s.config.get('saved', '?')).replace('T', ' ')}):")
    s.out(format_roles(s))
    request = cfg.start_request(s.config)
    s.out("Petición de arranque: " + (describe_request(request) if request else
                                       "aún no la tengo (la aprende ./puente probar pc, o ./puente peticion)"))
    ports = s.ports_fn()
    others = [p for p in ports if p.device not in assigned_devices(s.roles, ports)]
    if others:
        s.out("Otros adaptadores conectados:")
        for p in others:
            s.out(f"  {describe(p)}")
    if service_installed():
        s.out(f"Servicio {SERVICE}: " + ("en marcha" if service_running() else "parado"))
    return 0


def request_command(s: Session, value: Optional[str], delete: bool) -> int:
    name = os.path.basename(s.config_path)
    if delete:
        s.config.pop("start_request", None)
        s.save()
        s.out(f"Petición de arranque borrada de {name}.")
        return 0
    if value is None:
        request = cfg.start_request(s.config)
        if request is None:
            s.out("Aún no hay petición de arranque. La aprende ./puente probar pc (de VitalRecorder), o dámela: "
                  "./puente peticion FICHERO (el _H2D.bin de la captura) o ./puente peticion \"ba ab 00 00 ...\"")
            return 1
        s.out(f"Petición de arranque ({describe_request(request)}):")
        s.out(request.hex(" "))
        return 0
    try:
        request = cfg.read_request(value)
    except ValueError as e:
        s.out(str(e))
        return 2
    s.config["start_request"] = request.hex(" ")
    s.save()
    s.out(f"Guardada en {name}: {describe_request(request)}")
    return 0


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="puente", description="Puente BIS: configurar, probar y arrancar.")
    sub = parser.add_subparsers(dest="command", required=True, metavar="ORDEN")
    p_setup = sub.add_parser("configurar", aliases=["setup"],
                             help="asignar cada adaptador a su puerto, de uno en uno, y probar su cable")
    p_setup.add_argument("roles", nargs="*", metavar="PUERTO", help="solo estos: bis, masimo, pc (por defecto, todos)")
    p_setup.add_argument("--sin-prueba", action="store_true", help="no probar los cables")
    p_test = sub.add_parser("probar", aliases=["test"], help="probar los cables (por defecto, todos los asignados)")
    p_test.add_argument("roles", nargs="*", metavar="PUERTO", help="bis, masimo o pc")
    p_test.add_argument("--puerto", metavar="DISPOSITIVO",
                        help="probar este puerto (COM3, /dev/ttyUSB0) en vez del adaptador guardado")
    p_start = sub.add_parser("arrancar", aliases=["start"], help="arrancar el puente con la configuración guardada")
    p_start.add_argument("--grabar", nargs="?", const="auto", metavar="PREFIJO",
                         help="grabar las tramas del BIS (por defecto en grabaciones/)")
    p_start.add_argument("--estado", type=float, default=5.0, help="segundos entre líneas de estado (0: ninguna)")
    p_start.add_argument("--segundos", type=float, help="parar tras estos segundos (por defecto, hasta Ctrl+C)")
    p_start.add_argument("--servicio", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("ver", aliases=["show"], help="la configuración, dónde está cada adaptador y las últimas pruebas")
    p_req = sub.add_parser("peticion", aliases=["request"],
                           help="ver o guardar la petición de arranque para un BIS que calla")
    p_req.add_argument("valor", nargs="?", metavar="FICHERO_O_HEX",
                       help="fichero con la petición (el _H2D.bin de una captura) o el hex")
    p_req.add_argument("--borrar", action="store_true", help="borrar la guardada")
    for p in {id(p): p for p in sub.choices.values()}.values():          # aliases share a parser
        p.add_argument("--config", default=cfg.CONFIG, help=f"fichero de configuración (por defecto {cfg.CONFIG})")
        p.add_argument("--solo-escuchar", action="store_true",
                       help="no enviar nada al BIS, ni la petición de arranque")
    return parser


COMMANDS = {"configurar": "configurar", "setup": "configurar", "probar": "probar", "test": "probar",
            "arrancar": "arrancar", "start": "arrancar", "ver": "ver", "show": "ver",
            "peticion": "peticion", "request": "peticion"}


def main(argv=None, ask: Callable[[str], str] = input, ports_fn: Callable[[], list] = list_adapters,
         opener: Callable = open_port, stop=None, timings: Optional[ct.Timings] = None,
         is_service_running: Callable[[], bool] = service_running,
         sleep: Callable[[float], None] = time.sleep) -> int:
    args = build_parser().parse_args(argv)
    command = COMMANDS[args.command]

    def out(line: str) -> None:
        print(line, flush=True)

    s = Session(args.config, ask, out, ports_fn, opener, args.solo_escuchar, timings or ct.Timings(), sleep)
    uses_ports = command in ("configurar", "probar") or (command == "arrancar" and not args.servicio)
    if uses_ports and is_service_running():
        out(f"El servicio {SERVICE} está en marcha y tiene abiertos los puertos. Páralo antes:\n"
            f"  sudo systemctl stop {SERVICE}")
        return 2

    if command in ("configurar", "probar"):
        unknown = [r for r in args.roles if r not in LABELS]
        if unknown:
            out(f"Puerto desconocido: {', '.join(unknown)}. Usa bis, masimo o pc.")
            return 2

    try:
        if command == "configurar":
            if not setup(s, args.roles, test=not args.sin_prueba):
                return 1
            if "bis" not in s.roles:
                return 0
            if service_installed():
                out(f"\nEl servicio {SERVICE} arranca el puente al encender la Pi. Para arrancarlo ya:\n"
                    f"  sudo systemctl start {SERVICE}")
                return 0
            if ct.yes_no(ask("\n¿Arrancar el puente ahora? [S/n] ") or "s"):
                return start(s, stop=stop)
            out("Arráncalo cuando quieras con: ./puente arrancar")
            return 0
        if command == "probar":
            return probe(s, args.roles, args.puerto)
    except (KeyboardInterrupt, EOFError):
        out("\nInterrumpido. Lo ya asignado y probado queda guardado.")
        return 1
    if command == "arrancar":
        return start(s, record=args.grabar, status=args.estado, seconds=args.segundos, stop=stop)
    if command == "ver":
        return show(s)
    return request_command(s, args.valor, args.borrar)


def probe(s: Session, roles: List[str], device: Optional[str]) -> int:
    if device and len(roles) != 1:
        s.out("Con --puerto, di qué puerto es: ./puente probar bis --puerto /dev/ttyUSB0")
        return 2
    roles = roles or [r for r, _ in ROLES if r in s.roles]
    if not roles:
        s.out("No hay nada asignado. Empieza con: ./puente configurar")
        return 2
    results = {}
    for role in roles:
        s.out(f"\n{LABELS[role]}")
        if role not in s.roles and not device:
            s.out("  Sin asignar (./puente configurar " + role + ").")
            continue
        results[role] = s.test(role, device)
    if len(results) > 1:
        s.out("\nResumen:")
        for role, result in results.items():
            s.out(f"  {SHORT[role]}: {result.status.upper()}")
    return 0 if results and all(r.ok for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
