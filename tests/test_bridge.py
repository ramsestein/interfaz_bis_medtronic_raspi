import csv
import datetime
import io
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

import serial

from bisbridge import ascii_out
from bisbridge import bridge as bb
from bisbridge import ports
from bisbridge.ports import Port, PortSpec
from bisbridge.protocol import ack_frame
from tests.helpers import START_REQUEST, Clock, FakeBis, FakeSerial, OpenWatch, corrupt, stream, values_frame
from tests.pty_link import PtyPort


def quiet(line):
    pass


class TestPort(unittest.TestCase):

    def test_reopens_after_failures_and_reports_once(self):
        clock, lines, opened = Clock(), [], []
        fake = FakeSerial([b"abc"])

        def opener(spec):
            opened.append(clock.now)
            if len(opened) < 3:
                raise serial.SerialException("could not open port 'COM3': FileNotFoundError")
            return fake
        port = Port("port 1", PortSpec("BIS", "COM3", 57600), opener=opener, retry_s=2, clock=clock,
                    report=lines.append)
        for t in (0, 1, 2, 3, 4):
            clock.now = t
            data = port.read()
        self.assertEqual(opened, [0, 2, 4])
        self.assertEqual(data, b"abc")
        self.assertEqual(sum("cannot open" in line for line in lines), 1)
        self.assertEqual(port.reopens, 1)

    def test_unplugged_and_found_again_under_another_name(self):
        clock, lines, opened = Clock(), [], []
        names = iter([None, "/dev/ttyUSB3"])

        def opener(spec):
            opened.append(spec.device)
            return FakeSerial([b"x"])
        port = Port("port 1", PortSpec("BIS", "/dev/ttyUSB0", 57600), opener=opener, retry_s=2,
                    clock=clock, report=lines.append, resolve=lambda: next(names))
        self.assertEqual(port.read(), b"")
        clock.now = 2
        self.assertEqual(port.read(), b"x")
        self.assertEqual(opened, ["/dev/ttyUSB3"])
        self.assertIn("adapter not connected", lines[0])

    def test_write_timeout_keeps_the_port(self):
        fake = FakeSerial()

        def timeout(data):
            raise serial.SerialTimeoutException("Write timeout")
        fake.write = timeout
        port = Port("port 3", PortSpec("PC", "COM4", 57600), opener=lambda spec: fake, report=quiet)
        self.assertFalse(port.write(b"x"))
        self.assertTrue(port.is_open)

    def test_busy_port_message_names_the_installed_service(self):
        def opener(spec):
            raise serial.SerialException(11, "Could not exclusively lock port /dev/ttyUSB0: [Errno 11]")
        for installed, named in ((None, "bis-bridge"), ("bis-bridge", "bis-bridge"), ("bis-puente", "bis-puente")):
            lines = []
            with mock.patch.object(ports, "installed_service", lambda: installed):
                Port("port 1", PortSpec("BIS", "/dev/ttyUSB0", 57600), opener=opener, report=lines.append).read()
            self.assertIn("is open in another program", lines[0])
            self.assertIn(f"sudo systemctl stop {named})", lines[0])


class TestBridge(unittest.TestCase):

    def test_forwards_good_frames_and_keeps_the_latest_values(self):
        clock = Clock()
        frames = stream(2)
        bis_serial = FakeSerial([b"".join(frames[:5]), corrupt(frames[5]), b"".join(frames[6:])])
        out = FakeSerial()
        bis = Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: bis_serial, report=quiet)
        research = bb.Output(Port("3", PortSpec("PC", "COM4", 57600), opener=lambda s: out, report=quiet))
        bridge = bb.Bridge(bis, research, clock=clock, report=quiet)
        for _ in range(3):
            clock.now += 1
            bridge.step()
        research.pump()
        good = frames[:5] + frames[6:]
        self.assertEqual(bytes(out.written), b"".join(good))
        self.assertEqual(bis_serial.written, b"")                  # nothing is sent to the BIS
        self.assertEqual((research.sent, bridge.reader.bad_checksum), (len(good), 1))
        self.assertEqual(bridge.latest["bis"], 89.6)
        line = bridge.status_line()
        self.assertIn("BIS 89.6  SQI 21.4  EMG 46.4  SEF 19.8", line)
        self.assertIn("in 575 B/s, EEG 5.0/s, values 0.7/s, bad checksums 1", line)
        self.assertIn("port 3 open: 17 sent, 0 not sent", line)
        clock.now += 10
        self.assertIn("nothing from the BIS for", bridge.status_line())

    def test_ascii_line_every_period_and_none_while_silent(self):
        clock = Clock()
        bis_serial = FakeSerial([b"".join(stream(1)), values_frame(20, 897)])
        out = FakeSerial()
        bis = Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: bis_serial, report=quiet)
        masimo = bb.Output(Port("2", PortSpec("M", "COM4", 9600), opener=lambda s: out, report=quiet))
        bridge = bb.Bridge(bis, masimo=masimo, clock=clock, report=quiet,
                           wallclock=lambda: datetime.datetime(2026, 1, 1, 0, 30, 20))
        for t in (1, 4.9):
            clock.now = t
            bridge.step()
        masimo.pump()
        self.assertEqual(out.written, b"")         # first line at 5 s
        clock.now = 5.0
        bridge.step()
        masimo.pump()
        line = bytes(out.written)
        self.assertEqual(ascii_out.rebuild(line), line)
        parsed = ascii_out.parse_line(line)
        self.assertEqual([parsed["blocks"][2][k] for k in ("sef", "bis", "emg", "sqi")],
                         ["19.8", "89.7", "46.4", "21.4"])
        clock.now = 10.0                           # nothing since 4.9 s: the BIS is silent
        bridge.step()
        masimo.pump()
        self.assertEqual(len(out.written), 329)
        self.assertIn("port 2 open: 1 lines, 1 without data", bridge.status_line())

    def test_silence_hint_once(self):
        clock, lines = Clock(), []
        bis = Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: FakeSerial(), report=quiet)
        bridge = bb.Bridge(bis, clock=clock, report=lines.append)
        for t in (1, 9, 11, 30):
            clock.now = t
            bridge.step()
            bridge.check_silence()
        self.assertEqual(len(lines), 1)
        self.assertIn("not a single byte from the BIS in 11 s", lines[0])


class TestStartRequest(unittest.TestCase):

    def test_silent_bis_gets_the_request_after_1_s_and_then_streams(self):
        clock, lines = Clock(), []
        fake = FakeBis()
        out = FakeSerial()
        bis = Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: fake, report=quiet)
        research = bb.Output(Port("3", PortSpec("PC", "COM4", 57600), opener=lambda s: out, report=quiet))
        bridge = bb.Bridge(bis, research, clock=clock, report=lines.append, start_request=START_REQUEST)
        for t in (0.0, 0.9):
            clock.now = t
            bridge.step()
        self.assertEqual(fake.written, b"")             # VitalRecorder waits 1 s too
        clock.now = 1.0
        bridge.step()
        self.assertEqual(bytes(fake.written), START_REQUEST)
        for t in (1.1, 2.1, 3.1):
            clock.now = t
            bridge.step()
        research.pump()
        self.assertEqual(bridge.acks, 2)
        self.assertEqual(bytes(out.written), b"".join(stream(1)) * 2)   # data only, no acknowledgements
        self.assertIn("the BIS is silent; sending it the start request", lines[0])
        self.assertIn("the BIS acknowledged the start request (seq 0)", lines[1])
        for t in (7, 12, 20):
            clock.now = t
            bridge.step()
        self.assertEqual(bridge.start_requests, 1)

    def test_repeats_every_5_s_while_silent_and_never_without_a_request(self):
        clock = Clock()
        fake = FakeBis(request=b"never matches")
        bis = Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: fake, report=quiet)
        bridge = bb.Bridge(bis, clock=clock, report=quiet, start_request=START_REQUEST)
        for t in (0, 1, 2, 5.9, 6, 8, 11):
            clock.now = t
            bridge.step()
        self.assertEqual(bridge.start_requests, 3)       # at 1, 6 and 11 s
        silent = FakeBis()
        bis = Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: silent, report=quiet)
        bridge = bb.Bridge(bis, clock=clock, report=quiet, start_request=None)
        for t in range(20):
            clock.now = t
            bridge.step()
        self.assertEqual(silent.written, b"")

    def test_port_3_acknowledges_vitalrecorder_and_keeps_its_request(self):
        vr = FakeSerial([START_REQUEST])
        lines = []
        responder = bb.BisAcknowledger()
        research = bb.Output(Port("port 3 (PC)", PortSpec("PC", "COM4", 57600), opener=lambda s: vr,
                                  report=quiet), report=lines.append, responder=responder)
        research.pump()
        self.assertEqual(bytes(vr.written), ack_frame(0) + ack_frame(1))
        self.assertEqual(responder.request, START_REQUEST)
        self.assertIn("answered VitalRecorder's start request", " ".join(lines))

    def test_echoed_data_frames_are_not_acknowledged(self):
        responder = bb.BisAcknowledger()
        self.assertEqual(responder(b"".join(stream(1))), b"")
        self.assertEqual((responder.echoed, responder.frames), (9, 0))


class TestBridgeOnPty(unittest.TestCase):

    def setUp(self):
        self.bis, self.research, self.masimo = PtyPort(), PtyPort(), PtyPort()
        self.tmp = tempfile.TemporaryDirectory()
        self.threads = []

    def tearDown(self):
        for t in self.threads:              # finished before the ptys close (their fds get reused)
            t.join(timeout=3)
        for p in (self.bis, self.research, self.masimo):
            p.close()
        self.tmp.cleanup()

    def helper(self, target):
        t = threading.Thread(target=target, daemon=True)
        self.threads.append(t)
        t.start()

    def feed(self, frames, gap=0.005):
        """Writes the frames as the BIS once the bridge has opened port 1;
        returns the opener to give run_bridge."""
        watch = OpenWatch()

        def writer():
            watch.wait("BIS")
            time.sleep(0.1)
            for raw in frames:
                self.bis.write(raw)
                time.sleep(gap)
        self.helper(writer)
        return watch

    def test_end_to_end_with_recording(self):
        frames = stream(2)
        opener = self.feed(frames[:3] + [corrupt(frames[3])] + frames[4:])
        good = frames[:3] + frames[4:]
        prefix = os.path.join(self.tmp.name, "rec", "bridge1")
        with redirect_stdout(io.StringIO()) as out:
            counters = bb.run_bridge(self.bis.path, research=self.research.path, record=prefix,
                                     seconds=1.5, status=1, opener=opener)
        text = out.getvalue()
        self.assertEqual(self.research.read_until(len(b"".join(good))), b"".join(good))
        self.assertEqual(self.bis.read(timeout=0.2), b"")
        self.assertIn("BIS 89.6", text)
        self.assertIn("1 with a bad checksum", text)
        self.assertEqual(counters["research_port"]["sent"], len(good))
        with open(prefix + "_frames.csv", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([bytes.fromhex(r["hex"]) for r in rows], good)
        with open(prefix + "_summary.json") as f:
            self.assertEqual(json.load(f)["types"], {"0x32": 15, "0x34": 2})

    def test_ascii_on_port_2(self):
        feed = self.feed(stream(3))
        specs = {}

        def opener(spec, **kw):
            specs[spec.name] = spec
            return feed(spec, **kw)
        with redirect_stdout(io.StringIO()):
            bb.run_bridge(self.bis.path, masimo=self.masimo.path, research=self.research.path, seconds=1.6,
                          ascii_period=0.5, status=0, opener=opener)
        # the BIS drives no handshake line, so ports 2 and 3 do not either
        self.assertEqual({name: (s.dtr, s.rts) for name, s in specs.items()},
                         {"BIS": (False, False), "MASIMO": (False, False), "PC": (False, False)})
        data = self.masimo.read_until(329 * 2)
        self.assertGreaterEqual(len(data), 329 * 2)
        line = data[:329]
        self.assertEqual(ascii_out.rebuild(line), line)

    def test_missing_port_3_does_not_stop_the_bis(self):
        opener = self.feed(stream(1))
        with redirect_stdout(io.StringIO()) as out:
            counters = bb.run_bridge(self.bis.path, research="/nonexistent/ttyUSB9", seconds=1, status=0,
                                     opener=opener)
        self.assertEqual(out.getvalue().count("cannot open /nonexistent/ttyUSB9"), 1)
        self.assertEqual(counters["frames"], 9)

    def test_wakes_a_silent_bis(self):
        def silent_bis():
            if self.bis.read_until(len(START_REQUEST), timeout=3) == START_REQUEST:
                self.bis.write(ack_frame(0) + ack_frame(1))
                for raw in stream(1):
                    self.bis.write(raw)
                    time.sleep(0.01)
        self.helper(silent_bis)
        with redirect_stdout(io.StringIO()):
            counters = bb.run_bridge(self.bis.path, research=self.research.path, seconds=2.5, status=0,
                                     start_request=START_REQUEST)
        self.assertEqual((counters["bis_port"]["start_requests"], counters["bis_port"]["acks"]), (1, 2))
        expected = b"".join(stream(1))
        self.assertEqual(self.research.read_until(len(expected)), expected)


if __name__ == "__main__":
    unittest.main()
