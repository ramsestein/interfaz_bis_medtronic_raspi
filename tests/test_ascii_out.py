import datetime
import struct
import unittest

from bisbridge import ascii_out as a
from bisbridge import protocol as p

# Two lines as the monitor sent them (monitor clock changed).
REAL = [
    b"01/01/2026 00:30:20|      10|      27|On      |None    |Off     |Off     |No      |     0.0|    21.4|"
    b"    00a1|    96.9|    59.1|    44.3|    71.8|      12|00000000|     0.0|     0.0|    8000|     0.0|"
    b"     0.0|     0.0|   100.0|       8|00000008|     0.0|    21.4|    00a1|    96.9|    59.1|    44.3|"
    b"    71.8|       0|00000000|\r\n\x00",
    b"01/01/2026 00:30:25|      10|      27|On      |None    |Off     |Off     |No      |     0.0|    21.7|"
    b"    00a1|    97.2|    58.7|    43.6|    73.1|      12|00000080|     0.0|     0.0|    8000|     0.0|"
    b"     0.0|     0.0|   100.0|       8|00000000|     0.0|    21.7|    00a1|    97.2|    58.7|    43.6|"
    b"    73.1|       0|00000080|\r\n\x00",
]
NO = p.NO_DATA


def binary_block(sr, sef, bisbit, bis, totpow, emg, sqi, imped, artf):
    return struct.pack("<hhHhhhhhhHI", sr, sef, bisbit, bis, 0, 0, totpow, emg, sqi, imped, artf)


class TestAsciiLine(unittest.TestCase):

    def test_real_lines_are_rebuilt_byte_for_byte(self):
        for line in REAL:
            self.assertEqual(len(line), a.LINE_LENGTH)
            self.assertEqual(a.rebuild(line), line)

    def test_line_from_the_binary_values(self):
        data = (bytes(48)
                + binary_block(0, 2140, 0x00a1, 969, 5910, 4430, 718, 12, 0)
                + binary_block(NO, NO, 0x8000, NO, NO, NO, 1000, 8, 8)
                + binary_block(0, 2140, 0x00a1, 969, 5910, 4430, 718, 0, 0))
        line = a.build_line(p.processed_raw(data), datetime.datetime(2026, 1, 1, 0, 30, 20))
        self.assertEqual(line, REAL[0])

    def test_rounding_of_hundredths(self):
        self.assertEqual([a.format_value(v, "hundredths") for v in (4435, 4434, -4435, NO)],
                         ["44.4", "44.3", "-44.4", "0.0"])

    def test_empty_blocks_print_as_no_data(self):
        line = a.build_line(a.empty_blocks(), datetime.datetime(2026, 1, 1))
        self.assertEqual(len(line), a.LINE_LENGTH)
        parsed = a.parse_line(line)
        self.assertEqual({parsed["blocks"][2][k] for k in ("sr", "sef", "bis", "totpow", "emg", "sqi")}, {"0.0"})


if __name__ == "__main__":
    unittest.main()
