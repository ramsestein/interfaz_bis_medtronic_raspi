import unittest

from bisbridge import protocol as p
from tests.helpers import FIRST_REQUEST_FRAME, START_REQUEST, corrupt, stream, values_frame


class TestFrameReader(unittest.TestCase):

    def test_any_split_gives_the_same_frames(self):
        frames = stream(2)
        data = b"".join(frames)
        for size in (1, 2, 3, 7, 90, 1000):
            reader = p.FrameReader()
            got = []
            for i in range(0, len(data), size):
                got += reader.feed(data[i:i + size])
            self.assertEqual([f.raw for f in got], frames, f"chunks of {size}")
            self.assertEqual((reader.bad_checksum, reader.skipped), (0, 0))

    def test_starts_mid_frame_and_drops_corrupt_frames(self):
        frames = stream(1)
        data = frames[0][37:] + frames[1] + corrupt(frames[2]) + b"".join(frames[3:])
        reader = p.FrameReader()
        got = reader.feed(data)
        self.assertEqual([f.raw for f in got], [frames[1]] + frames[3:])
        self.assertEqual(reader.bad_checksum, 1)

    def test_false_sync_with_a_huge_length_does_not_hold_frames(self):
        frames = stream(1)
        got = p.FrameReader().feed(b"\xba\xab\x00\x00\xff\xff" + frames[0])
        self.assertEqual([f.raw for f in got], [frames[0]])


class TestFrames(unittest.TestCase):

    def test_acks_as_the_bis_sends_them(self):
        self.assertEqual(p.ack_frame(0).hex(" "), "ba ab 00 00 00 00 02 00 02 00")
        self.assertEqual(p.ack_frame(1).hex(" "), "ba ab 01 00 00 00 02 00 03 00")
        ack = p.FrameReader().feed(p.ack_frame(5))[0]
        self.assertTrue(p.is_ack(ack))
        self.assertFalse(p.is_bis_data(ack))

    def test_captured_request_frame_checks(self):
        frame = p.FrameReader().feed(FIRST_REQUEST_FRAME)[0]
        self.assertEqual((frame.seq, frame.routing, frame.msg_type, frame.data), (0, 1, 0x401, b"\x00"))
        self.assertFalse(p.is_bis_data(frame))

    def test_values(self):
        frame = p.FrameReader().feed(values_frame(3, 456))[0]
        self.assertTrue(p.has_values(frame))
        ch1, ch2, comb = p.processed_values(frame.data)
        self.assertEqual((comb["bis"], comb["sef"], comb["emg"], comb["sqi"], comb["totpow"]),
                         (45.6, 19.8, 46.4, 21.4, 63.9))
        self.assertIsNone(ch2["bis"])
        self.assertEqual(p.processed_raw(frame.data)[1]["bis"], p.NO_DATA)


class TestStartRequest(unittest.TestCase):

    def test_only_host_frames(self):
        self.assertEqual(p.parse_start_request(START_REQUEST), START_REQUEST)
        self.assertIn("23 bytes en 1 tramas (seq 0 tipo 0x401)", p.describe_request(FIRST_REQUEST_FRAME))
        for bad in (START_REQUEST + b"\x00", b"", b"hello", stream(1)[0], p.ack_frame(0)):
            with self.assertRaises(ValueError):
                p.parse_start_request(bad)


if __name__ == "__main__":
    unittest.main()
