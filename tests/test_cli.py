import dataclasses
import io
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout

from bisbridge import ascii_out
from bisbridge import cli
from bisbridge import config as cfg
from bisbridge.ports import find_port, identity
from tests.helpers import FTDI_A, PL_1, PL_2, START_REQUEST, Desk, FakeSerial, OpenWatch, adapter, stream
from tests.test_cable_tests import FAST, FakeVitalRecorder, SilentBis
from tests.pty_link import PtyPort


def not_running():
    return False


class Base(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = os.path.join(self.tmp.name, "puente.json")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, args, desk=None, opener=None, stop=None, ports=None, timings=FAST):
        desk = desk or Desk()
        kwargs = {"ask": desk.ask, "ports_fn": ports or desk.ports, "timings": timings,
                  "is_service_running": not_running, "sleep": lambda s: None, "stop": stop}
        if opener is not None:
            kwargs["opener"] = opener
        with redirect_stdout(io.StringIO()) as out:
            rc = cli.main(list(args) + ["--config", self.config], **kwargs)
        return rc, out.getvalue()

    def saved(self):
        with open(self.config, encoding="utf-8") as f:
            return json.load(f)


class TestFindPort(unittest.TestCase):

    def test_serial_number_then_usb_socket(self):
        saved_ftdi = identity(adapter("/dev/ttyUSB0", **FTDI_A))
        saved_pl = identity(adapter("/dev/ttyUSB1", **PL_1))
        after_reboot = [adapter("/dev/ttyUSB0", **PL_2), adapter("/dev/ttyUSB1", **FTDI_A),
                        adapter("/dev/ttyUSB2", **PL_1)]
        self.assertEqual(find_port(saved_ftdi, after_reboot)[0].device, "/dev/ttyUSB1")
        self.assertEqual(find_port(saved_pl, after_reboot)[0].device, "/dev/ttyUSB2")

    def test_adapter_without_serial_in_another_socket_is_not_guessed(self):
        saved = identity(adapter("/dev/ttyUSB0", **PL_1))
        self.assertEqual(find_port(saved, [adapter("/dev/ttyUSB0", location="1-1.4:1.0")]), (None, ""))


class TestSetup(Base):

    def test_plug_one_at_a_time(self):
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""),
                            (adapter("/dev/ttyUSB1", **PL_1), ""),
                            (adapter("/dev/ttyUSB2", **PL_2), ""),
                            "n"])                                       # do not start it now
        rc, text = self.run_cli(["configurar", "--sin-prueba"], desk)
        self.assertEqual(rc, 0, text)
        roles = self.saved()["roles"]
        self.assertEqual({r: v["device"] for r, v in roles.items()},
                         {"bis": "/dev/ttyUSB0", "masimo": "/dev/ttyUSB1", "pc": "/dev/ttyUSB2"})
        self.assertEqual(roles["bis"]["serial_number"], "FT1A2B3C")
        self.assertIn("enchúfalo siempre en la misma", text)              # the Prolific ones
        self.assertIn("ahora en /dev/ttyUSB0 (por su número de serie)", text)
        self.assertIn("ahora en /dev/ttyUSB2 (por su toma USB)", text)
        self.assertIn("./puente arrancar", text)

    def test_number_skip_and_nothing_new(self):
        bis = adapter("/dev/ttyUSB0", **FTDI_A)
        desk = Desk(connected=[bis],
                    script=["1", "", (adapter("/dev/ttyUSB1", **PL_1), ""), "s", "n"])
        rc, text = self.run_cli(["configurar", "--sin-prueba"], desk)
        self.assertEqual(rc, 0, text)
        self.assertEqual(sorted(self.saved()["roles"]), ["bis", "masimo"])
        self.assertIn("No ha aparecido ningún adaptador nuevo", text)
        self.assertIn("Puerto 3: PC de investigación con VitalRecorder (sale el binario): sin asignar", text)
        self.assertNotIn("/dev/ttyUSB0", desk.prompts[1])                    # a taken adapter is not offered

    def test_two_at_once_then_quit_keeps_what_was_assigned(self):
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""),
                            ([adapter("/dev/ttyUSB1", **PL_1), adapter("/dev/ttyUSB2", **PL_2)], ""), "q"])
        rc, text = self.run_cli(["configurar", "--sin-prueba"], desk)
        self.assertEqual(rc, 1)
        self.assertIn("Han aparecido 2 adaptadores a la vez", text)
        self.assertEqual(list(self.saved()["roles"]), ["bis"])

    def test_reassign_one_role(self):
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""), (adapter("/dev/ttyUSB1", **PL_1), ""),
                            "s", "n"])
        self.run_cli(["configurar", "--sin-prueba"], desk)
        desk.connected.pop()                                             # the Masimo adapter is replaced
        desk.script = [(adapter("/dev/ttyUSB1", **PL_2), ""), "n"]
        rc, text = self.run_cli(["configurar", "masimo", "--sin-prueba"], desk)
        roles = self.saved()["roles"]
        self.assertEqual(roles["bis"]["serial_number"], "FT1A2B3C")
        self.assertEqual(roles["masimo"]["location"], "1-1.3:1.0")

    def test_move_an_adapter_from_another_port(self):
        bis, aten = adapter("/dev/ttyUSB0", **FTDI_A), adapter("/dev/ttyUSB1", **PL_1)
        desk = Desk(connected=[bis, aten], script=["1", "1", "s", "n"])           # ATEN as Masimo, no PC
        self.run_cli(["configurar", "--sin-prueba"], desk)
        self.assertEqual(sorted(self.saved()["roles"]), ["bis", "masimo"])
        # Masimo skipped, and the ATEN taken for the PC: it is listed apart, and asked before moving it
        desk.script, desk.prompts = ["s", "s", "2", "s", "n"], []
        rc, text = self.run_cli(["configurar", "--sin-prueba"], desk)
        self.assertEqual(rc, 0, text)
        self.assertIn("Saltado: sigue siendo /dev/ttyUSB0", text)
        self.assertIn("Saltado: sigue siendo /dev/ttyUSB1", text)
        self.assertIn("No hay ningún adaptador libre conectado.", text)
        self.assertIn("Ya asignados a otro puerto (si eliges uno, pasa a este):", text)
        self.assertIn("2. /dev/ttyUSB1", text)
        self.assertIn("(Puerto 2 (Masimo))", text)
        self.assertIn("/dev/ttyUSB1 es el Puerto 2 (Masimo). ¿Pasarlo al Puerto 3 (PC)?", desk.prompts[3])
        self.assertIn("Puerto 2 (Masimo): sin asignar.", text)
        roles = self.saved()["roles"]
        self.assertEqual({r: v["device"] for r, v in roles.items()}, {"bis": "/dev/ttyUSB0", "pc": "/dev/ttyUSB1"})

    def test_moving_needs_a_yes(self):
        desk = Desk(connected=[adapter("/dev/ttyUSB0", **FTDI_A)], script=["1", "1", "", "q"])
        rc, text = self.run_cli(["configurar", "--sin-prueba"], desk)   # the BIS's adapter for Masimo: no
        self.assertEqual(rc, 1)
        self.assertIn("¿Pasarlo al Puerto 2 (Masimo)?", desk.prompts[2])
        self.assertEqual(list(self.saved()["roles"]), ["bis"])

    def test_own_adapter_is_marked(self):
        desk = Desk(connected=[adapter("/dev/ttyUSB0", **FTDI_A)], script=["1", "n"])
        self.run_cli(["configurar", "bis", "--sin-prueba"], desk)
        desk.script, desk.prompts = ["1", "n"], []
        rc, text = self.run_cli(["configurar", "bis", "--sin-prueba"], desk)
        self.assertEqual(rc, 0, text)
        self.assertIn("1. /dev/ttyUSB0", text)
        self.assertIn("(ya es este puerto)", text)
        self.assertEqual(len(desk.prompts), 2)                          # no question about moving it

    def test_each_cable_is_tested_when_added(self):
        frames = b"".join(stream(1))
        masimo_out = []

        def opener(spec):
            if spec.name == "BIS":
                return FakeSerial([frames])
            fake = FakeSerial()
            masimo_out.append(fake)
            return fake
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""),
                            (adapter("/dev/ttyUSB1", **PL_1), ""),
                            "s",                                  # yes, Masimo got the lines
                            "s",                                  # no research PC today
                            "n"])
        rc, text = self.run_cli(["configurar"], desk, opener=opener)
        self.assertEqual(rc, 0, text)
        self.assertIn("Resultado: BIEN: llega el binario del BIS: 9 tramas", text)
        self.assertIn("Envío 2 líneas ASCII a 9600, una cada 0.3 s, como el BIS, con los valores del BIS", text)
        self.assertIn("Resultado: BIEN: la otra punta recibe las líneas ASCII", text)
        line = bytes(masimo_out[0].written[:329])
        self.assertEqual(ascii_out.parse_line(line)["blocks"][2]["bis"], "89.5")
        tests = self.saved()["tests"]
        self.assertEqual((tests["bis"]["status"], tests["masimo"]["status"]), ("bien", "bien"))

    def test_failed_test_can_be_repeated(self):
        answers = iter([b"", b"".join(stream(1))])

        def opener(spec):
            return FakeSerial([next(answers)] if spec.baudrate == 57600 else [])
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""), "s",   # first test fails: repeat
                            "s", "s", "n"])
        rc, text = self.run_cli(["configurar", "--solo-escuchar"], desk, opener=opener)
        self.assertIn("Resultado: SIN CONFIRMAR: no llega nada", text)
        self.assertIn("Resultado: BIEN: llega el binario del BIS", text)


class TestProbe(Base):

    def test_probe_bis_and_show_the_result(self):
        cfg.save(self.config, {"roles": {"bis": identity(adapter("/dev/ttyUSB0", **FTDI_A))}})
        ports = lambda: [adapter("/dev/ttyUSB2", **FTDI_A)]
        rc, text = self.run_cli(["probar"], ports=ports, opener=lambda spec: FakeSerial([b"".join(stream(1))]))
        self.assertEqual(rc, 0, text)
        self.assertIn("Escucho al BIS en /dev/ttyUSB2", text)
        rc, text = self.run_cli(["ver"], ports=ports)
        self.assertIn("última prueba", text)
        self.assertIn("BIEN: llega el binario del BIS", text)
        self.assertIn("Petición de arranque: aún no la tengo", text)

    def test_probe_errors(self):
        rc, text = self.run_cli(["probar"])
        self.assertEqual(rc, 2)
        self.assertIn("No hay nada asignado", text)
        rc, text = self.run_cli(["probar", "--puerto", "COM3"])
        self.assertEqual(rc, 2)
        rc, text = self.run_cli(["probar", "monitor"])
        self.assertIn("Puerto desconocido: monitor", text)

    def test_not_while_the_service_runs(self):
        with redirect_stdout(io.StringIO()) as out:
            rc = cli.main(["probar", "--config", self.config], is_service_running=lambda: True)
        self.assertEqual(rc, 2)
        self.assertIn("sudo systemctl stop bis-puente", out.getvalue())

    def test_pc_test_learns_the_start_request(self):
        pc, bis = PtyPort(), PtyPort()
        try:
            cfg.save(self.config, {"roles": {"bis": identity(adapter(bis.path, **FTDI_A)),
                                             "pc": identity(adapter(pc.path, **PL_1))}})
            ports = lambda: [adapter(bis.path, **FTDI_A), adapter(pc.path, **PL_1)]
            vr, fake_bis = FakeVitalRecorder(pc), SilentBis(bis)
            try:
                rc, text = self.run_cli(["probar", "pc"], Desk(script=["s"]), ports=ports)
            finally:
                vr.stop()
                fake_bis.stop()
        finally:
            pc.close()
            bis.close()
        self.assertEqual(rc, 0, text)
        self.assertEqual(bytes.fromhex(self.saved()["start_request"]), START_REQUEST)
        self.assertIn("Petición de arranque guardada", text)


class TestFullSetup(Base):

    def test_learns_the_request_from_vitalrecorder_and_tests_the_bis_again(self):
        bis, pc = PtyPort(), PtyPort()
        helpers = {}
        desk = Desk(script=[(adapter(bis.path, **FTDI_A), ""), "n",   # the BIS is silent: do not repeat
                            "s",                                      # no Masimo today
                            (adapter(pc.path, **PL_2), ""), "s",      # VitalRecorder shows the BIS
                            "n"])                                     # do not start now
        ask = desk.ask

        def ask_and_plug(prompt):
            answer = ask(prompt)
            if "vr" not in helpers and any(a.device == pc.path for a in desk.connected):
                helpers["vr"] = FakeVitalRecorder(pc)
                helpers["bis"] = SilentBis(bis, seconds=5)
            return answer
        desk.ask = ask_and_plug
        try:
            rc, text = self.run_cli(["configurar"], desk, timings=dataclasses.replace(FAST, bis_listen_s=0.5))
        finally:
            for h in helpers.values():
                h.stop()
            bis.close()
            pc.close()
        self.assertEqual(rc, 0, text)
        self.assertIn("Resultado: SIN CONFIRMAR: no llega nada", text)
        self.assertIn("Resultado: BIEN: en los dos sentidos", text)
        self.assertIn("vuelvo a probar el BIS", text)
        saved = self.saved()
        self.assertEqual(bytes.fromhex(saved["start_request"]), START_REQUEST)
        self.assertEqual(saved["tests"]["bis"]["status"], "bien", text)


class TestRequest(Base):

    def test_set_show_and_delete(self):
        rc, text = self.run_cli(["peticion"])
        self.assertEqual(rc, 1)
        rc, text = self.run_cli(["peticion", START_REQUEST.hex(" ")])
        self.assertEqual(rc, 0, text)
        self.assertIn("2 tramas", text)
        rc, text = self.run_cli(["peticion"])
        self.assertIn(START_REQUEST.hex(" "), text)
        path = os.path.join(self.tmp.name, "vr_arranque_H2D.bin")
        with open(path, "wb") as f:
            f.write(START_REQUEST + b"\x00")
        rc, text = self.run_cli(["peticion", path])
        self.assertEqual(rc, 2)
        rc, text = self.run_cli(["peticion", "--borrar"])
        self.assertNotIn("start_request", self.saved())


class TestStart(Base):

    def setUp(self):
        super().setUp()
        self.ptys = {role: PtyPort() for role in ("bis", "masimo", "pc")}
        self.done = threading.Event()
        self.threads = []

    def tearDown(self):
        self.done.set()                     # no helper may write once the ptys are closed
        for t in self.threads:
            t.join(timeout=3)
        for p in self.ptys.values():
            p.close()
        super().tearDown()

    def helper(self, target):
        t = threading.Thread(target=target, daemon=True)
        self.threads.append(t)
        t.start()

    def test_setup_then_start_serves_all_ports(self):
        desk = Desk(script=[(adapter(self.ptys["bis"].path, **FTDI_A), ""),
                            (adapter(self.ptys["masimo"].path, **PL_1), ""),
                            (adapter(self.ptys["pc"].path, **PL_2), ""),
                            ""])                                        # Enter: start it now
        frames = stream(3)
        watch = OpenWatch()

        def feed():
            watch.wait("BIS")
            time.sleep(0.1)
            for raw in frames:
                if self.done.is_set():
                    return
                self.ptys["bis"].write(raw)
                time.sleep(0.02)
        self.helper(feed)
        stop = threading.Event()
        threading.Thread(target=lambda: (watch.wait("BIS"), time.sleep(2.0), stop.set()), daemon=True).start()
        rc, text = self.run_cli(["configurar", "--sin-prueba"], desk, stop=stop, opener=watch)
        self.assertEqual(rc, 0, text)
        expected = b"".join(frames)
        self.assertEqual(self.ptys["pc"].read_until(len(expected)), expected)
        self.assertEqual(self.ptys["bis"].read(timeout=0.2), b"")        # nothing sent to the BIS
        self.assertIn("Puerto 3: 27 tramas enviadas", text)

    def test_start_sends_ascii(self):
        cfg.save(self.config, {"roles": {"bis": identity(adapter(self.ptys["bis"].path, **FTDI_A)),
                                         "masimo": identity(adapter(self.ptys["masimo"].path, **PL_1))}})
        ports = lambda: [adapter(self.ptys["bis"].path, **FTDI_A), adapter(self.ptys["masimo"].path, **PL_1)]

        def feed():
            time.sleep(0.5)
            while not self.done.wait(0.8):
                self.ptys["bis"].write(b"".join(stream(1)))
        self.helper(feed)
        rc, text = self.run_cli(["arrancar", "--segundos", "5.6", "--estado", "0"], ports=ports)
        self.assertEqual(rc, 0, text)
        line = self.ptys["masimo"].read_until(329)
        self.assertEqual(ascii_out.rebuild(line), line)
        self.assertIn("Puerto 3: PC de investigación con VitalRecorder (sale el binario): sin asignar", text)

    def test_start_without_setup(self):
        rc, text = self.run_cli(["arrancar"])
        self.assertEqual(rc, 2)
        self.assertIn("Primero: ./puente configurar", text)


if __name__ == "__main__":
    unittest.main()
