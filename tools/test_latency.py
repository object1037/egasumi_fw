"""Tests for latency.py. Run with: python -m unittest discover -s tools"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import latency

OLD_HEADER = "cycle,keys,tag,gpio,status,press_us,usb_us"
HEADER = OLD_HEADER + ",press_coil,seen_by,lost_tags,last_sweeps"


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
            latency.parse_row("3,5,2,22,ok,45213,48760,B,AB,,"),
            latency.Sample(3, 5, 2, 22, "ok", 45213, 48760, "B", "AB"),
        )

    def test_reads_what_was_lost(self):
        self.assertEqual(
            latency.parse_row("3,3,2,22,dropped,,,,,14,A14/0 B-/4"),
            latency.Sample(3, 3, 2, 22, "dropped", None, None,
                           lost_tags="14", last_sweeps="A14/0 B-/4"),
        )

    def test_reads_a_row_from_before_lost_tags_were_recorded(self):
        self.assertEqual(
            latency.parse_row("3,5,2,22,ok,45213,48760,B,AB"),
            latency.Sample(3, 5, 2, 22, "ok", 45213, 48760, "B", "AB"),
        )

    def test_reads_a_row_from_before_the_coils_were_recorded(self):
        self.assertEqual(
            latency.parse_row("3,5,2,22,ok,45213,48760"),
            latency.Sample(3, 5, 2, 22, "ok", 45213, 48760),
        )

    def test_missing_times_become_none(self):
        row = latency.parse_row("3,5,2,22,timeout,,,,,,")
        self.assertEqual(row, latency.Sample(3, 5, 2, 22, "timeout", None, None))

    def test_ignores_everything_else(self):
        for line in ("", HEADER, "# begin cycles=2", "ready", "1,2,3", "a,b,c,d,e,f,g",
                     "1,2,3,4,ok,5,6,A"):
            self.assertIsNone(latency.parse_row(line), line)


class DescribeFailure(unittest.TestCase):
    def test_names_the_lost_tag_and_the_sweeps_before(self):
        held = latency.Sample(110, 1, 2, 22, "ok", 10000, 11000)
        drop = latency.Sample(110, 5, 5, 28, "dropped", None, None,
                              lost_tags="2", last_sweeps="A134/0 B3/21 A134/0 B-/4")
        text = latency.describe_failure(drop, [held, drop])
        self.assertEqual(text.splitlines(), [
            "cycle 111: dropped at 5 keys, lost tag 2 (GPIO22) while measuring tag 5 (GPIO28)",
            "    coil A read tags 1,3,4: ok",
            "    coil B read tags 3: CRC error",
            "    coil A read tags 1,3,4: ok",
            "    coil B read no tag: timeout",
        ])
        self.assertIn("lost tag 2 (GPIO22)", latency.report([held, drop]))

    def test_old_files_do_not_name_the_lost_tag(self):
        text = latency.describe_failure(sample(5, None, None, "dropped"), [])
        self.assertEqual(
            text, "cycle 1: dropped at 5 keys, a held key was lost while measuring tag 1 (GPIO21)")

    def test_other_failures(self):
        self.assertEqual(latency.describe_failure(sample(2, None, None, "timeout"), []),
                         "cycle 1: timeout at 2 keys, measuring tag 1 (GPIO21)")

    def test_report_limits_the_list(self):
        drops = [latency.Sample(c, 2, 1, 21, "dropped", None, None,
                                lost_tags="3", last_sweeps="A1/0") for c in range(12)]
        text = latency.report(drops)
        self.assertEqual(text.count("lost tag 3"), 10)
        self.assertIn("2 more", text)


class Load(unittest.TestCase):
    def test_merged_file_with_a_run_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "merged.csv"
            path.write_text(
                f"run,{OLD_HEADER}\n"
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

    def test_splits_samples_by_coil(self):
        text = latency.report([
            latency.Sample(0, 1, 1, 21, "ok", 10000, 11000, "A", "AB"),
            latency.Sample(1, 1, 1, 21, "ok", 12000, 13000, "B", "AB"),
            latency.Sample(2, 1, 2, 22, "ok", 30000, 31000, "B", "B"),
            latency.Sample(3, 1, 2, 22, "timeout", None, None),
        ])
        rows = [line.split() for line in text.splitlines()]
        self.assertIn(["1", "0", "0", "2"], rows)  # tag 1: A, B, AB
        self.assertIn(["2", "0", "1", "0"], rows)
        self.assertIn(["all", "0", "1", "2"], rows)
        self.assertIn("coil A: 1, coil B: 2", text)
        self.assertIn(["1", "AB", "2", "11.00", "1.41", "11.00", "10.00", "12.00"], rows)
        self.assertIn(["1", "B", "1", "30.00", "0.00", "30.00", "30.00", "30.00"], rows)

    def test_no_coil_section_for_old_files(self):
        self.assertNotIn("oil", latency.report([sample(1, 10000, 11000)]))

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

    def test_firmware_with_other_columns_is_rejected(self):
        with self.assertRaisesRegex(latency.BoardError, "does not match"):
            self.run_board(FakeBoard(["# begin cycles=2 coils=AB", OLD_HEADER, "# end"]))

    def test_collects_and_saves_every_row(self):
        rows = ["0,1,1,21,ok,10000,12000,A,AB,,", "0,2,2,22,timeout,,,,,,"]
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
