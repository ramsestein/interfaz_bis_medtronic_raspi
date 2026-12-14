import io
import threading
import time
import unittest
from contextlib import redirect_stdout

from bisbridge import ascii_out
from bisbridge import cable_tests as ct
from bisbridge.ports import open_port
from bisbridge.protocol import ack_frame
from tests.helpers import START_REQUEST, FakeBis, FakeSerial, stream
from tests.pty_link import LoopbackPlug, PtyPort

FAST = ct.Timings(bis_listen_s=0.05, ascii_listen_s=0.05, masimo_lines=2, masimo_period_s=0.3,
                  masimo_tail_s=0.3, pc_wait_s=2.0, pc_quiet_s=0.3, pc_forward_s=2.5, status_s=0)


class TestYesNo(unittest.TestCase):

    def test_english_and_spanish_answers(self):
        for answer in ("y", "Y", "yes", "YES", " y ", "s", "S", "si", "sí", "Sí", "SI"):
            self.assertIs(ct.yes_no(answer), True, answer)
        for answer in ("n", "N", "no", "No", " no "):
            self.assertIs(ct.yes_no(answer), False, answer)
        for answer in ("", "  ", "maybe", "q", "1"):
            self.assertIsNone(ct.yes_no(answer), answer)

    def test_spanish_yes_in_a_cable_test(self):
        far = PtyPort()
        try:
            with redirect_stdout(io.StringIO()):
                result = ct.check_masimo(far.path, ask=lambda prompt: "sí", out=print, timings=FAST)
        finally:
            far.close()
        self.assertEqual(result.status, ct.OK, result.detail)


class TestBis(unittest.TestCase):

    def check(self, chunks_by_baud, request=None):
        return ct.check_bis("COM3", opener=lambda spec: FakeSerial(chunks_by_baud.get(spec.baudrate, [])),
                            start_request=request, timings=FAST)

    def test_binary(self):
        result = self.check({57600: [b"".join(stream(1))]})
        self.assertEqual(result.status, ct.OK)
        self.assertIn("9 frames", result.detail)
        self.assertIn("BIS 89.5, SQI 21.4, EMG 46.4", result.detail)

    def test_ascii_bytes_and_silence(self):
        line = b"01/01/2026 00:30:20|      10|      27|On      |\r\n\x00"
        self.assertIn("sending ASCII", self.check({57600: [b"\xf0\x0f" * 20], 9600: [line]}).detail)
        result = self.check({57600: [b"\xf0\x0f" * 20]})
        self.assertEqual(result.status, ct.FAIL)
        self.assertIn("bytes arrive but no BIS frames", result.detail)
        result = self.check({})
        self.assertEqual(result.status, ct.UNSURE)
        self.assertIn("does not have it yet", result.detail)

    def test_wakes_a_silent_bis(self):
        fake = FakeBis()
        result = ct.check_bis("COM3", opener=lambda spec: fake, start_request=START_REQUEST, timings=FAST)
        self.assertEqual(result.status, ct.OK, result.detail)
        self.assertIn("the BIS was silent and started", result.detail)
        self.assertEqual(bytes(fake.written), START_REQUEST)
        deaf = FakeBis(request=b"never")
        result = ct.check_bis("COM3", opener=lambda spec: deaf, start_request=START_REQUEST, timings=FAST)
        self.assertEqual(result.status, ct.FAIL)
        self.assertIn("not even after the start request", result.detail)

    def test_cannot_open(self):
        result = ct.check_bis("/nonexistent/ttyUSB7", timings=FAST)
        self.assertEqual(result.status, ct.FAIL)
        self.assertIn("/nonexistent/ttyUSB7", result.detail)


class TestMasimo(unittest.TestCase):

    def run_check(self, device, answers=(), blocks=None):
        asked = []
        answers = list(answers)

        def ask(prompt):
            asked.append(prompt)
            return answers.pop(0)
        specs = []

        def opener(spec, **kw):
            specs.append(spec)
            return open_port(spec, **kw)
        with redirect_stdout(io.StringIO()):
            result = ct.check_masimo(device, opener=opener, blocks=blocks, ask=ask if answers else None, out=print,
                                     timings=FAST)
        self.assertEqual([(s.dtr, s.rts) for s in specs], [(False, False)])     # like the BIS
        return result, asked

    def test_lines_reach_the_other_end(self):
        far = PtyPort()
        try:
            result, asked = self.run_check(far.path, ["y"])
            data = far.read_until(2 * 329)
        finally:
            far.close()
        self.assertEqual(result.status, ct.OK, result.detail)
        self.assertEqual(len(asked), 1)
        self.assertEqual(len(data), 2 * 329)
        for line in (data[:329], data[329:]):
            self.assertEqual(ascii_out.rebuild(line), line)
            self.assertEqual(ascii_out.parse_line(line)["blocks"][2]["bis"], "0.0")

    def test_echo_means_a_loopback_plug(self):
        plug = LoopbackPlug()
        try:
            result, asked = self.run_check(plug.path, ["y"])
        finally:
            plug.close()
        self.assertEqual(result.status, ct.OK)
        self.assertIn("loopback plug", result.detail)
        self.assertEqual(asked, [])                       # no need to ask

    def test_answers_and_bytes_from_masimo(self):
        far = PtyPort()
        try:
            threading.Timer(0.1, far.write, args=(b"\x06hola",)).start()
            result, _ = self.run_check(far.path, ["n"])
            self.assertEqual(result.status, ct.FAIL)
            self.assertIn("null-modem", result.detail)
            self.assertIn("5 bytes arrived from Masimo", result.detail)
            result, _ = self.run_check(far.path, [""])
            self.assertEqual(result.status, ct.UNSURE)
        finally:
            far.close()

    def test_real_values_when_given(self):
        far = PtyPort()
        try:
            from bisbridge.protocol import FrameReader, processed_raw
            frame = [f for f in FrameReader().feed(b"".join(stream(1))) if f.msg_type == 0x34][0]
            result, _ = self.run_check(far.path, ["y"], blocks=processed_raw(frame.data))
            line = far.read_until(329)
        finally:
            far.close()
        self.assertEqual(ascii_out.parse_line(line)["blocks"][2]["bis"], "89.5")


class FakeVitalRecorder:
    """The research PC end of the pty: after `delay` sends the start request and
    keeps what it receives."""

    def __init__(self, pty, delay=0.3, send=True):
        self.pty = pty
        self.got = bytearray()
        self._stop = threading.Event()
        self.send = send
        self.delay = delay
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        time.sleep(self.delay)
        try:
            next_send = time.monotonic() if self.send else None
            while not self._stop.is_set():
                if next_send is not None and time.monotonic() >= next_send:
                    self.pty.write(START_REQUEST)          # again if it fell before the port was open
                    next_send = time.monotonic() + 1.0
                self.got += self.pty.read(timeout=0.05)
                if self.got:
                    next_send = None
        except (OSError, ValueError):            # the test closed the pty
            pass

    def stop(self):
        self._stop.set()
        self.thread.join(timeout=1)


class SilentBis:
    """The BIS end of a pty: silent until the start request, then streams for
    `seconds`. stop() before the pty is closed: a thread left running would
    write into whatever pty gets the same file descriptor next."""

    def __init__(self, pty, seconds=1.5):
        self.pty = pty
        self.seconds = seconds
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        got = b""
        try:
            while len(got) < len(START_REQUEST) and not self._stop.is_set():
                got += self.pty.read(len(START_REQUEST) - len(got), timeout=0.05)
            if got != START_REQUEST:
                return
            self.pty.write(ack_frame(0) + ack_frame(1))
            end = time.monotonic() + self.seconds
            while time.monotonic() < end and not self._stop.is_set():
                for raw in stream(1):
                    self.pty.write(raw)
                    time.sleep(0.01)
        except (OSError, ValueError):
            pass

    def stop(self):
        self._stop.set()
        self.thread.join(timeout=2)


class TestPc(unittest.TestCase):

    def setUp(self):
        self.pc, self.bis = PtyPort(), PtyPort()
        self.helpers = []

    def tearDown(self):
        for h in self.helpers:
            h.stop()
        self.pc.close()
        self.bis.close()

    def silent_bis(self, pty):
        self.helpers.append(SilentBis(pty))

    def run_check(self, device, bis_device, answers=(), request=None):
        answers = list(answers)
        with redirect_stdout(io.StringIO()) as out:
            result = ct.check_pc(device, bis_device=bis_device, start_request=request,
                                 ask=lambda prompt: answers.pop(0), out=print, timings=FAST)
        return result, out.getvalue()

    def test_both_directions_and_learns_the_request(self):
        vr = FakeVitalRecorder(self.pc)
        self.silent_bis(self.bis)
        try:
            result, text = self.run_check(self.pc.path, self.bis.path, ["y"])
        finally:
            vr.stop()
        self.assertEqual(result.status, ct.OK, text)
        self.assertIn("both directions", result.detail)
        self.assertEqual(result.learned_request, START_REQUEST)
        self.assertTrue(bytes(vr.got).startswith(ack_frame(0) + ack_frame(1)), bytes(vr.got[:30]).hex(" "))
        self.assertIn(b"".join(stream(1)), bytes(vr.got))          # the BIS, woken with the learned request
        self.assertIn("Saving it as the start request", text)

    def test_known_request_is_not_replaced(self):
        vr = FakeVitalRecorder(self.pc)
        try:
            result, text = self.run_check(self.pc.path, None, request=START_REQUEST)
        finally:
            vr.stop()
        self.assertEqual(result.status, ct.UNSURE)
        self.assertIn("PC to Pi works", result.detail)
        self.assertIsNone(result.learned_request)
        self.assertIn("without the BIS assigned", text)

    def test_nothing_from_vitalrecorder(self):
        result, text = self.run_check(self.pc.path, None)
        self.assertEqual(result.status, ct.FAIL)
        self.assertIn("nothing arrives from VitalRecorder", result.detail)
        self.assertIn("null-modem", result.detail)

    def test_vitalrecorder_shows_nothing(self):
        vr = FakeVitalRecorder(self.pc, send=False)
        self.silent_bis(self.bis)
        try:
            result, text = self.run_check(self.pc.path, self.bis.path, ["n"], request=START_REQUEST)
        finally:
            vr.stop()
        self.assertEqual(result.status, ct.FAIL, text)
        self.assertIn("VitalRecorder does not show the BIS", result.detail)

    def test_loopback_plug(self):
        plug = LoopbackPlug()
        self.silent_bis(self.bis)
        try:
            result, text = self.run_check(plug.path, self.bis.path, request=START_REQUEST)
        finally:
            plug.close()
        self.assertEqual(result.status, ct.OK, text)
        self.assertIn("the frames it sends come back", result.detail)


if __name__ == "__main__":
    unittest.main()
