import dataclasses
import io
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from bisbridge import ascii_out
from bisbridge import cable_tests as ct
from bisbridge import cli
from bisbridge import config as cfg
from bisbridge.ports import find_port, identity
from tests.helpers import FTDI_A, PL_1, PL_2, START_REQUEST, Desk, FakeSerial, OpenWatch, adapter, stream
from tests.test_cable_tests import FAST, FakeVitalRecorder, SilentBis
from tests.pty_link import PtyPort


def no_service():
    return None


class Base(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = os.path.join(self.tmp.name, "bridge.json")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, args, desk=None, opener=None, stop=None, ports=None, timings=FAST, service=no_service):
        desk = desk or Desk()
        kwargs = {"ask": desk.ask, "ports_fn": ports or desk.ports, "timings": timings,
                  "running_service": service, "sleep": lambda s: None, "stop": stop}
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
        rc, text = self.run_cli(["setup", "--no-test"], desk)
        self.assertEqual(rc, 0, text)
        roles = self.saved()["roles"]
        self.assertEqual({r: v["device"] for r, v in roles.items()},
                         {"bis": "/dev/ttyUSB0", "masimo": "/dev/ttyUSB1", "pc": "/dev/ttyUSB2"})
        self.assertEqual(roles["bis"]["serial_number"], "FT1A2B3C")
        self.assertIn("always plug it into the same one", text)          # the Prolific ones
        self.assertIn("now on /dev/ttyUSB0 (by its serial number)", text)
        self.assertIn("now on /dev/ttyUSB2 (by its USB socket)", text)
        self.assertIn("Start the bridge now? [Y/n]", desk.prompts[-1])
        self.assertIn("Start it whenever you like with: ./bridge start", text)

    def test_number_skip_and_nothing_new(self):
        bis = adapter("/dev/ttyUSB0", **FTDI_A)
        desk = Desk(connected=[bis],
                    script=["1", "", (adapter("/dev/ttyUSB1", **PL_1), ""), "s", "n"])
        rc, text = self.run_cli(["setup", "--no-test"], desk)
        self.assertEqual(rc, 0, text)
        self.assertEqual(sorted(self.saved()["roles"]), ["bis", "masimo"])
        self.assertIn("No new adapter appeared", text)
        self.assertIn("Port 3: research PC with VitalRecorder (binary out): unassigned", text)
        self.assertNotIn("/dev/ttyUSB0", desk.prompts[1])                    # a taken adapter is not offered

    def test_two_at_once_then_quit_keeps_what_was_assigned(self):
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""),
                            ([adapter("/dev/ttyUSB1", **PL_1), adapter("/dev/ttyUSB2", **PL_2)], ""), "q"])
        rc, text = self.run_cli(["setup", "--no-test"], desk)
        self.assertEqual(rc, 1)
        self.assertIn("2 adapters appeared at once", text)
        self.assertEqual(list(self.saved()["roles"]), ["bis"])

    def test_reassign_one_role(self):
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""), (adapter("/dev/ttyUSB1", **PL_1), ""),
                            "s", "n"])
        self.run_cli(["setup", "--no-test"], desk)
        desk.connected.pop()                                             # the Masimo adapter is replaced
        desk.script = [(adapter("/dev/ttyUSB1", **PL_2), ""), "n"]
        rc, text = self.run_cli(["setup", "masimo", "--no-test"], desk)
        roles = self.saved()["roles"]
        self.assertEqual(roles["bis"]["serial_number"], "FT1A2B3C")
        self.assertEqual(roles["masimo"]["location"], "1-1.3:1.0")

    def test_move_an_adapter_from_another_port(self):
        bis, aten = adapter("/dev/ttyUSB0", **FTDI_A), adapter("/dev/ttyUSB1", **PL_1)
        desk = Desk(connected=[bis, aten], script=["1", "1", "s", "n"])           # ATEN as Masimo, no PC
        self.run_cli(["setup", "--no-test"], desk)
        self.assertEqual(sorted(self.saved()["roles"]), ["bis", "masimo"])
        # Masimo skipped, and the ATEN taken for the PC: it is listed apart, and asked before moving it
        desk.script, desk.prompts = ["s", "s", "2", "y", "n"], []
        rc, text = self.run_cli(["setup", "--no-test"], desk)
        self.assertEqual(rc, 0, text)
        self.assertIn("Skipped: still /dev/ttyUSB0", text)
        self.assertIn("Skipped: still /dev/ttyUSB1", text)
        self.assertIn("No free adapter is connected.", text)
        self.assertIn("Already assigned to another port (picking one moves it here):", text)
        self.assertIn("2. /dev/ttyUSB1", text)
        self.assertIn("(Port 2 (Masimo))", text)
        self.assertIn("/dev/ttyUSB1 is Port 2 (Masimo). Move it to Port 3 (PC)?", desk.prompts[3])
        self.assertIn("[y/N]", desk.prompts[3])
        self.assertIn("Port 2 (Masimo): unassigned.", text)
        roles = self.saved()["roles"]
        self.assertEqual({r: v["device"] for r, v in roles.items()}, {"bis": "/dev/ttyUSB0", "pc": "/dev/ttyUSB1"})

    def test_moving_needs_a_yes(self):
        desk = Desk(connected=[adapter("/dev/ttyUSB0", **FTDI_A)], script=["1", "1", "", "q"])
        rc, text = self.run_cli(["setup", "--no-test"], desk)   # the BIS's adapter for Masimo: no
        self.assertEqual(rc, 1)
        self.assertIn("Move it to Port 2 (Masimo)?", desk.prompts[2])
        self.assertEqual(list(self.saved()["roles"]), ["bis"])

    def test_own_adapter_is_marked(self):
        desk = Desk(connected=[adapter("/dev/ttyUSB0", **FTDI_A)], script=["1", "n"])
        self.run_cli(["setup", "bis", "--no-test"], desk)
        desk.script, desk.prompts = ["1", "n"], []
        rc, text = self.run_cli(["setup", "bis", "--no-test"], desk)
        self.assertEqual(rc, 0, text)
        self.assertIn("1. /dev/ttyUSB0", text)
        self.assertIn("(already this port)", text)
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
                            "y",                                  # yes, Masimo got the lines
                            "s",                                  # no research PC today: skip
                            "n"])
        rc, text = self.run_cli(["setup"], desk, opener=opener)
        self.assertEqual(rc, 0, text)
        self.assertIn("Result: OK: the BIS binary arrives: 9 frames", text)
        self.assertIn("Sending 2 ASCII lines at 9600, one every 0.3 s, as the BIS does, with the BIS's values", text)
        self.assertIn("Result: OK: the other end receives the ASCII lines", text)
        line = bytes(masimo_out[0].written[:329])
        self.assertEqual(ascii_out.parse_line(line)["blocks"][2]["bis"], "89.5")
        tests = self.saved()["tests"]
        self.assertEqual((tests["bis"]["status"], tests["masimo"]["status"]), (ct.OK, ct.OK))

    def test_failed_test_can_be_repeated(self):
        answers = iter([b"", b"".join(stream(1))])

        def opener(spec):
            return FakeSerial([next(answers)] if spec.baudrate == 57600 else [])
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""), "y",   # first test fails: repeat
                            "s", "s", "n"])
        rc, text = self.run_cli(["setup", "--listen-only"], desk, opener=opener)
        self.assertIn("Result: UNCONFIRMED: nothing arrives", text)
        self.assertIn("Result: OK: the BIS binary arrives", text)
        self.assertIn("Repeat the test? [y/N]", desk.prompts[1])


class TestProbe(Base):

    def test_probe_bis_and_show_the_result(self):
        cfg.save(self.config, {"roles": {"bis": identity(adapter("/dev/ttyUSB0", **FTDI_A))}})
        ports = lambda: [adapter("/dev/ttyUSB2", **FTDI_A)]
        rc, text = self.run_cli(["test"], ports=ports, opener=lambda spec: FakeSerial([b"".join(stream(1))]))
        self.assertEqual(rc, 0, text)
        self.assertIn("Listening to the BIS on /dev/ttyUSB2", text)
        rc, text = self.run_cli(["show"], ports=ports)
        self.assertIn("last test", text)
        self.assertIn("OK: the BIS binary arrives", text)
        self.assertIn("Start request: not known yet", text)

    def test_probe_errors(self):
        rc, text = self.run_cli(["test"])
        self.assertEqual(rc, 2)
        self.assertIn("Nothing is assigned", text)
        rc, text = self.run_cli(["test", "--port", "COM3"])
        self.assertEqual(rc, 2)
        self.assertIn("With --port, say which role it is", text)
        rc, text = self.run_cli(["test", "monitor"])
        self.assertIn("Unknown role: monitor", text)

    def test_not_while_the_service_runs(self):
        for name in ("bis-bridge", "bis-puente"):              # the old name on Pis not reinstalled yet
            with redirect_stdout(io.StringIO()) as out:
                rc = cli.main(["test", "--config", self.config], running_service=lambda: name)
            self.assertEqual(rc, 2)
            self.assertIn(f"The {name} service is running", out.getvalue())
            self.assertIn(f"sudo systemctl stop {name}", out.getvalue())

    def test_both_service_names_are_checked(self):
        for running, found in (({"bis-puente"}, "bis-puente"), ({"bis-bridge"}, "bis-bridge"),
                               ({"bis-bridge", "bis-puente"}, "bis-bridge"), (set(), None)):
            with mock.patch.object(cli, "service_running", lambda name: name in running):
                self.assertEqual(cli.find_running_service(), found)

    def test_pc_test_learns_the_start_request(self):
        pc, bis = PtyPort(), PtyPort()
        try:
            cfg.save(self.config, {"roles": {"bis": identity(adapter(bis.path, **FTDI_A)),
                                             "pc": identity(adapter(pc.path, **PL_1))}})
            ports = lambda: [adapter(bis.path, **FTDI_A), adapter(pc.path, **PL_1)]
            vr, fake_bis = FakeVitalRecorder(pc), SilentBis(bis)
            try:
                rc, text = self.run_cli(["test", "pc"], Desk(script=["y"]), ports=ports)
            finally:
                vr.stop()
                fake_bis.stop()
        finally:
            pc.close()
            bis.close()
        self.assertEqual(rc, 0, text)
        self.assertEqual(bytes.fromhex(self.saved()["start_request"]), START_REQUEST)
        self.assertIn("Start request saved in bridge.json", text)


class TestFullSetup(Base):

    def test_learns_the_request_from_vitalrecorder_and_tests_the_bis_again(self):
        bis, pc = PtyPort(), PtyPort()
        helpers = {}
        desk = Desk(script=[(adapter(bis.path, **FTDI_A), ""), "n",   # the BIS is silent: do not repeat
                            "s",                                      # no Masimo today
                            (adapter(pc.path, **PL_2), ""), "y",      # VitalRecorder shows the BIS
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
            rc, text = self.run_cli(["setup"], desk, timings=dataclasses.replace(FAST, bis_listen_s=0.5))
        finally:
            for h in helpers.values():
                h.stop()
            bis.close()
            pc.close()
        self.assertEqual(rc, 0, text)
        self.assertIn("Result: UNCONFIRMED: nothing arrives", text)
        self.assertIn("Result: OK: both directions", text)
        self.assertIn("Now that the start request is known, testing the BIS again", text)
        saved = self.saved()
        self.assertEqual(bytes.fromhex(saved["start_request"]), START_REQUEST)
        self.assertEqual(saved["tests"]["bis"]["status"], ct.OK, text)


class TestRequest(Base):

    def test_set_show_and_delete(self):
        rc, text = self.run_cli(["request"])
        self.assertEqual(rc, 1)
        self.assertIn("No start request yet", text)
        rc, text = self.run_cli(["request", START_REQUEST.hex(" ")])
        self.assertEqual(rc, 0, text)
        self.assertIn("Saved in bridge.json: 47 bytes in 2 frames (seq 0 type 0x401, seq 1 type 0x402)", text)
        rc, text = self.run_cli(["request"])
        self.assertIn(START_REQUEST.hex(" "), text)
        path = os.path.join(self.tmp.name, "vr_start_H2D.bin")
        with open(path, "wb") as f:
            f.write(START_REQUEST + b"\x00")
        rc, text = self.run_cli(["request", path])
        self.assertEqual(rc, 2)
        self.assertIn("holds no start request", text)
        rc, text = self.run_cli(["request", "--delete"])
        self.assertIn("Start request deleted from bridge.json", text)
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
        rc, text = self.run_cli(["setup", "--no-test"], desk, stop=stop, opener=watch)
        self.assertEqual(rc, 0, text)
        expected = b"".join(frames)
        self.assertEqual(self.ptys["pc"].read_until(len(expected)), expected)
        self.assertEqual(self.ptys["bis"].read(timeout=0.2), b"")        # nothing sent to the BIS
        self.assertIn("Port 3: 27 frames sent", text)

    def test_start_sends_ascii(self):
        cfg.save(self.config, {"roles": {"bis": identity(adapter(self.ptys["bis"].path, **FTDI_A)),
                                         "masimo": identity(adapter(self.ptys["masimo"].path, **PL_1))}})
        ports = lambda: [adapter(self.ptys["bis"].path, **FTDI_A), adapter(self.ptys["masimo"].path, **PL_1)]

        def feed():
            time.sleep(0.5)
            while not self.done.wait(0.8):
                self.ptys["bis"].write(b"".join(stream(1)))
        self.helper(feed)
        rc, text = self.run_cli(["start", "--seconds", "5.6", "--status", "0"], ports=ports)
        self.assertEqual(rc, 0, text)
        line = self.ptys["masimo"].read_until(329)
        self.assertEqual(ascii_out.rebuild(line), line)
        self.assertIn("Port 3: research PC with VitalRecorder (binary out): unassigned", text)

    def test_start_without_setup(self):
        rc, text = self.run_cli(["start"])
        self.assertEqual(rc, 2)
        self.assertIn("First: ./bridge setup", text)

    def test_old_service_after_git_pull(self):
        """What an installed Pi's bis-puente service runs after `git pull`: the old
        command line, puente.json, and that same service seen as running."""
        cfg.save(os.path.join(self.tmp.name, "puente.json"),
                 {"roles": {"bis": identity(adapter(self.ptys["bis"].path, **FTDI_A))}})
        ports = lambda: [adapter(self.ptys["bis"].path, **FTDI_A)]
        recordings = os.path.join(self.tmp.name, "recordings")
        with mock.patch.object(cfg, "RECORDINGS", recordings):
            rc, text = self.run_cli(["arrancar", "--servicio", "--estado", "0", "--segundos", "0.5", "--grabar"],
                                    ports=ports, service=lambda: "bis-puente")
        self.assertEqual(rc, 0, text)
        self.assertIn(f"Port 1: the BIS (binary in): {self.ptys['bis'].path}", text)
        names = sorted(os.listdir(recordings))
        self.assertEqual(len(names), 2, names)
        self.assertTrue(all(n.startswith("bridge_") for n in names), names)
        self.assertFalse(os.path.exists(self.config))                 # starting saves nothing



class TestSpanishAliases(Base):
    """Installed Pis (and their bis-puente service) still use the Spanish names."""

    def test_every_spanish_command_is_its_english_one(self):
        parser = cli.build_parser()
        self.assertEqual(cli.ALIASES, {"setup": "configurar", "test": "probar", "start": "arrancar", "show": "ver",
                                       "request": "peticion"})
        for english, spanish in cli.ALIASES.items():
            for name in (english, spanish):
                self.assertEqual(cli.COMMANDS[parser.parse_args([name]).command], english)
        help_text = parser.format_help()
        self.assertIn("usage: bridge [-h] COMMAND", help_text)
        for english, spanish in cli.ALIASES.items():
            self.assertIn(f"{english} ({spanish})", help_text)          # the English name comes first

    def test_spanish_options(self):
        parse = cli.build_parser().parse_args
        args = parse(["arrancar", "--servicio", "--estado", "60"])     # the old service's command line
        self.assertEqual((args.service, args.status), (True, 60.0))
        self.assertEqual(vars(parse(["start", "--service", "--status", "60"])), vars(args) | {"command": "start"})
        args = parse(["arrancar", "--grabar", "--segundos", "3", "--solo-escuchar"])
        self.assertEqual((args.record, args.seconds, args.listen_only), ("auto", 3.0, True))
        self.assertEqual(parse(["probar", "bis", "--puerto", "COM3"]).port, "COM3")
        self.assertTrue(parse(["configurar", "--sin-prueba"]).no_test)
        self.assertTrue(parse(["peticion", "--borrar"]).delete)

    def test_a_session_in_spanish(self):
        answers = iter([b"", b"".join(stream(1))])

        def opener(spec):
            return FakeSerial([next(answers)] if spec.baudrate == 57600 else [])
        ports = lambda: [adapter("/dev/ttyUSB0", **FTDI_A)]
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""), "sí",   # first test fails: repeat (Spanish yes)
                            "s", "s", "n"])
        rc, text = self.run_cli(["configurar", "--solo-escuchar"], desk, opener=opener)
        self.assertEqual(rc, 0, text)
        self.assertIn("Repeat the test? [y/N]", desk.prompts[1])
        self.assertIn("Result: OK: the BIS binary arrives", text)
        rc, text = self.run_cli(["probar", "bis", "--puerto", "/dev/ttyUSB0"], ports=ports,
                                opener=lambda spec: FakeSerial([b"".join(stream(1))]))
        self.assertEqual(rc, 0, text)
        rc, text = self.run_cli(["peticion", START_REQUEST.hex(" ")])
        self.assertEqual(rc, 0, text)
        rc, text = self.run_cli(["ver"], ports=ports)
        self.assertIn("Start request: 47 bytes in 2 frames", text)
        rc, text = self.run_cli(["peticion", "--borrar"])
        self.assertNotIn("start_request", self.saved())


class TestOldConfig(Base):
    """puente.json, the configuration's name before the English rename."""

    def setUp(self):
        super().setUp()
        self.old = os.path.join(self.tmp.name, "puente.json")
        self.ports = lambda: [adapter("/dev/ttyUSB0", **FTDI_A)]

    def test_names(self):
        self.assertEqual(os.path.basename(cfg.CONFIG), "bridge.json")
        self.assertEqual(os.path.basename(cfg.RECORDINGS), "recordings")
        self.assertEqual(set(cfg.OLD_STATUS.values()), {ct.OK, ct.FAIL, ct.UNSURE})

    def test_read_while_there_is_no_bridge_json_and_saved_as_bridge_json(self):
        cfg.save(self.old, {"roles": {"bis": identity(adapter("/dev/ttyUSB0", **FTDI_A))},
                            "tests": {"bis": {"when": "2026-12-01T10:00:00", "status": "bien",
                                              "detail": "llega el binario del BIS"}}})
        rc, text = self.run_cli(["show"], ports=self.ports)
        self.assertEqual(rc, 0, text)
        self.assertIn(f"{self.old} (saved ", text)                       # says which file it read
        self.assertIn("now on /dev/ttyUSB0 (by its serial number)", text)
        self.assertIn("last test (2026-12-01 10:00:00): OK: llega el binario del BIS", text)
        self.assertFalse(os.path.exists(self.config))                    # reading changes nothing
        rc, text = self.run_cli(["request", START_REQUEST.hex(" ")])
        self.assertIn("Saved in bridge.json", text)
        saved = self.saved()
        self.assertEqual(saved["roles"]["bis"]["serial_number"], "FT1A2B3C")
        self.assertEqual(saved["tests"]["bis"]["status"], ct.OK)
        self.assertEqual(bytes.fromhex(saved["start_request"]), START_REQUEST)
        with open(self.old, encoding="utf-8") as f:
            self.assertNotIn("start_request", json.load(f))             # puente.json is left as it was
        rc, text = self.run_cli(["show"], ports=self.ports)              # from now on, bridge.json
        self.assertIn(f"{self.config} (saved ", text)

    def test_bridge_json_wins_and_other_names_have_no_fallback(self):
        cfg.save(self.old, {"roles": {"bis": identity(adapter("/dev/ttyUSB0", **FTDI_A))}})
        cfg.save(self.config, {"roles": {}})
        self.assertEqual(cfg.load(self.config)["roles"], {})
        other = os.path.join(self.tmp.name, "other.json")
        self.assertEqual(cfg.source(other), other)
        self.assertEqual(cfg.load(other), {})

    def test_setup_keeps_the_old_assignments(self):
        cfg.save(self.old, {"roles": {"bis": identity(adapter("/dev/ttyUSB0", **FTDI_A))}})
        desk = Desk(connected=[adapter("/dev/ttyUSB0", **FTDI_A)],
                    script=[(adapter("/dev/ttyUSB1", **PL_1), ""), "n"])
        rc, text = self.run_cli(["setup", "masimo", "--no-test"], desk)
        self.assertEqual(rc, 0, text)
        self.assertEqual(sorted(self.saved()["roles"]), ["bis", "masimo"])


if __name__ == "__main__":
    unittest.main()
