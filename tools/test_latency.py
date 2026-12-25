"""Tests for latency.py. Run with: python -m unittest discover -s tools"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import latency

HEADER = "cycle,keys,tag,gpio,status,press_us,usb_us"


def sample(keys, press_us, usb_us, status="ok"):
    return latency.Sample(0, keys, 1, 21, status, press_us, usb_us)


class FakeBoard:
    """Stands in for serial.Serial: replays lines once the start command arrives."""

    def __init__(self, lines, interrupt_after=None):
        self.lines = [line.encode() + b"\r\n" for line in lines]
        self.interrupt_after = interrupt_after
        self.reads = 0
        self.written = []
        self.started = False

    def write(self, data):
        self.written.append(data)
        self.started = self.started or data.startswith(b"s")

    def reset_input_buffer(self):
        pass

    def readline(self):
        if not self.started or not self.lines:
            return b""
        if self.interrupt_after is not None and self.reads >= self.interrupt_after:
            raise KeyboardInterrupt
        self.reads += 1
        return self.lines.pop(0)


class ParseRow(unittest.TestCase):
    def test_reads_a_data_row(self):
        self.assertEqual(
            latency.parse_row("3,5,2,22,ok,45213,48760"),
            latency.Sample(3, 5, 2, 22, "ok", 45213, 48760),
        )

    def test_missing_times_become_none(self):
        row = latency.parse_row("3,5,2,22,timeout,,")
        self.assertEqual((row.status, row.press_us, row.usb_us), ("timeout", None, None))

    def test_ignores_everything_else(self):
        for line in ("", HEADER, "# begin cycles=2", "ready", "1,2,3", "a,b,c,d,e,f,g"):
            self.assertIsNone(latency.parse_row(line), line)


class Load(unittest.TestCase):
    def test_merged_file_with_a_run_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "merged.csv"
            path.write_text(
                f"run,{HEADER}\n"
                "20261222_174220,0,1,1,21,ok,8220,10194\n"
                "20261222_175231,0,3,4,27,dropped,,\n"
            )
            self.assertEqual(
                latency.load(path),
                [
                    latency.Sample(0, 1, 1, 21, "ok", 8220, 10194),
                    latency.Sample(0, 3, 4, 27, "dropped", None, None),
                ],
            )


class Summarize(unittest.TestCase):
    def test_statistics_in_milliseconds(self):
        samples = [sample(1, us, us + 5000) for us in (10000, 20000, 30000, 40000)]
        (row,) = latency.summarize(samples, "press_us")
        self.assertEqual((row.keys, row.n), (1, 4))
        self.assertAlmostEqual(row.mean, 25.0)
        self.assertAlmostEqual(row.sd, 12.909944, places=5)  # sample SD, n - 1
        self.assertAlmostEqual(row.median, 25.0)
        self.assertAlmostEqual(row.p95, 38.5)  # linear interpolation, as numpy does
        self.assertEqual((row.min, row.max), (10.0, 40.0))
        self.assertAlmostEqual(latency.summarize(samples, "usb_us")[0].mean, 30.0)

    def test_failed_samples_are_excluded(self):
        samples = [
            sample(2, 10000, 11000),
            sample(2, 99000, 99000, "dropped"),
            sample(2, None, None, "timeout"),
        ]
        (row,) = latency.summarize(samples, "press_us")
        self.assertEqual((row.n, row.max), (1, 10.0))

    def test_groups_are_sorted_and_single_sample_has_zero_sd(self):
        rows = latency.summarize([sample(3, 3000, 4000), sample(1, 1000, 2000)], "press_us")
        self.assertEqual([r.keys for r in rows], [1, 3])
        self.assertEqual((rows[0].sd, rows[0].p95), (0.0, 1.0))


class Report(unittest.TestCase):
    def test_counts_failures_and_warns_below_100(self):
        text = latency.report([sample(1, 10000, 11000), sample(1, None, None, "timeout")])
        self.assertIn("timeout", text)
        self.assertIn("fewer than 100", text)

    def test_no_warning_with_enough_samples(self):
        samples = [sample(k, 10000, 11000) for k in range(1, 6) for _ in range(100)]
        self.assertNotIn("fewer than 100", latency.report(samples))

    def test_warns_when_a_key_count_never_succeeded(self):
        samples = [sample(1, 10000, 11000) for _ in range(100)]
        self.assertIn("fewer than 100", latency.report(samples))

    def test_no_valid_samples(self):
        self.assertIn("No valid samples", latency.report([]))


class Run(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "sub" / "out.csv"

    def run_board(self, board, cycles=2, coils="AB"):
        with contextlib.redirect_stdout(io.StringIO()):
            return latency.run(board, cycles, self.out, coils=coils, silence_s=0.05)

    def test_coil_a_only(self):
        board = FakeBoard(["# begin cycles=2 coils=A", "0,1,1,21,ok,10000,12000", "# end"])
        self.assertEqual(len(self.run_board(board, coils="A")), 1)
        self.assertIn(b"s2a\n", board.written)

    def test_firmware_that_ignores_the_coil_selection_is_rejected(self):
        for begin in ("# begin cycles=2", "# begin cycles=2 coils=AB"):
            with self.assertRaisesRegex(latency.BoardError, "coil"):
                self.run_board(FakeBoard([begin, "# end"]), coils="A")

    def test_collects_and_saves_every_row(self):
        rows = ["0,1,1,21,ok,10000,12000", "0,2,2,22,timeout,,"]
        board = FakeBoard(["# begin cycles=2", HEADER, *rows, "# end"])
        samples = self.run_board(board)
        self.assertIn(b"s2\n", board.written)
        self.assertEqual([s.status for s in samples], ["ok", "timeout"])
        self.assertEqual(self.out.read_text().splitlines(), [HEADER, *rows])
        self.assertEqual(latency.load(self.out), samples)

    def test_ctrl_c_stops_the_board_and_keeps_samples(self):
        board = FakeBoard(
            ["# begin cycles=2", HEADER, "0,1,1,21,ok,10000,12000", "# end"],
            interrupt_after=3,
        )
        self.assertEqual(len(self.run_board(board)), 1)
        self.assertEqual(board.written[-1], b"x\n")
        self.assertEqual(len(latency.load(self.out)), 1)

    def test_board_error_is_raised_and_samples_stay_on_disk(self):
        board = FakeBoard(
            ["# begin cycles=2", "0,1,1,21,ok,10000,12000", "# error: tag 3 still detected"]
        )
        with self.assertRaisesRegex(latency.BoardError, "tag 3 still detected"):
            self.run_board(board)
        self.assertEqual(len(latency.load(self.out)), 1)

    def test_silent_board_is_reported(self):
        with self.assertRaisesRegex(latency.BoardError, "Mode::Latency"):
            self.run_board(FakeBoard([]))


if __name__ == "__main__":
    unittest.main()
