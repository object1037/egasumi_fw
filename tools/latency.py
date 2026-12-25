# /// script
# requires-python = ">=3.10"
# dependencies = ["pyserial"]
# ///
"""Run the key input latency measurement and aggregate the result.

    uv run tools/latency.py                      measure with 120 cycles
    uv run tools/latency.py --cycles 200
    uv run tools/latency.py --coils A            drive coil A only
    uv run tools/latency.py --analyze FILE.csv   aggregate a saved run again

The board must run a Mode::Latency build. Close any other serial monitor first.
"""

import argparse
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

HEADER = "cycle,keys,tag,gpio,status,press_us,usb_us"
KEY_COUNTS = range(1, 6)
MIN_SAMPLES = 100
RASPBERRY_PI_VID = 0x2E8A

# The board prints at least one line per sample, and a sample cannot take longer
# than about 6 s including the release that follows a failure.
SILENCE_S = 10.0


class BoardError(Exception):
    pass


@dataclass(frozen=True)
class Sample:
    cycle: int
    keys: int  # keys down including the measured one
    tag: int  # 1-based row of latency_config::TAGS
    gpio: int
    status: str
    press_us: int | None  # relay on -> just before Keyboard.press()
    usb_us: int | None  # relay on -> report received by the host


@dataclass(frozen=True)
class Stats:
    """All times in milliseconds."""

    keys: int
    n: int
    mean: float
    sd: float
    median: float
    p95: float
    min: float
    max: float


def parse_row(line: str) -> Sample | None:
    """Parse one data row; None for comments, the header and anything else."""
    fields = line.strip().split(",")
    if len(fields) != 7:
        return None
    try:
        cycle, keys, tag, gpio = map(int, fields[:4])
        press_us, usb_us = (int(f) if f else None for f in fields[5:])
    except ValueError:
        return None
    return Sample(cycle, keys, tag, gpio, fields[4], press_us, usb_us)


def load(path: Path) -> list[Sample]:
    lines = Path(path).read_text().splitlines()
    if lines and lines[0].startswith("run,"):  # Merged runs: drop the extra first column.
        lines = [line.partition(",")[2] for line in lines]
    rows = map(parse_row, lines)
    return [row for row in rows if row is not None]


def summarize(samples: list[Sample], field: str) -> list[Stats]:
    """Statistics of `field` ("press_us" or "usb_us") per key count, valid rows only."""
    groups: dict[int, list[float]] = {}
    for s in samples:
        if s.status == "ok":
            groups.setdefault(s.keys, []).append(getattr(s, field) / 1000)
    result = []
    for keys, ms in sorted(groups.items()):
        several = len(ms) > 1
        result.append(
            Stats(
                keys=keys,
                n=len(ms),
                mean=statistics.fmean(ms),
                sd=statistics.stdev(ms) if several else 0.0,
                median=statistics.median(ms),
                p95=statistics.quantiles(ms, n=20, method="inclusive")[18] if several else ms[0],
                min=min(ms),
                max=max(ms),
            )
        )
    return result


def report(samples: list[Sample]) -> str:
    valid = Counter(s.keys for s in samples if s.status == "ok")
    failed = Counter((s.keys, s.status) for s in samples if s.status != "ok")
    lines = []

    if valid:
        for title, field in (
            ("Relay on -> Keyboard.press() [ms]", "press_us"),
            ("Relay on -> USB report received by the host [ms]", "usb_us"),
        ):
            lines += ["", title]
            columns = ("keys", "n", "mean", "sd", "median", "p95", "min", "max")
            lines.append("".join(f"{c:>9}" for c in columns))
            for r in summarize(samples, field):
                values = (r.mean, r.sd, r.median, r.p95, r.min, r.max)
                lines.append(f"{r.keys:>9}{r.n:>9}" + "".join(f"{v:>9.2f}" for v in values))
    else:
        lines += ["", "No valid samples."]

    if failed:
        lines += ["", "Excluded samples"]
        lines += [f"  {keys} keys: {status} x{n}" for (keys, status), n in sorted(failed.items())]

    short = [str(k) for k in KEY_COUNTS if valid[k] < MIN_SAMPLES]
    if short:
        lines += ["", f"WARNING: fewer than {MIN_SAMPLES} valid samples for {', '.join(short)} keys"]
    return "\n".join(lines)


def run(port, cycles: int, out: Path, coils: str = "AB",
        silence_s: float = SILENCE_S) -> list[Sample]:
    """Measure on an open serial port, writing each row to `out` as it arrives."""
    samples: list[Sample] = []
    failures = 0
    begun = False
    out.parent.mkdir(parents=True, exist_ok=True)

    with out.open("w", newline="\n") as f:
        f.write(HEADER + "\n")
        port.write(b"x\n")  # Stop a run left over from an earlier session.
        time.sleep(min(0.2, silence_s))
        port.reset_input_buffer()
        port.write(f"s{cycles}{'a' if coils == 'A' else ''}\n".encode())
        last_line = time.monotonic()
        try:
            while True:
                line = port.readline().decode("ascii", "replace").strip()
                if not line:
                    if time.monotonic() - last_line > silence_s:
                        raise BoardError(
                            "the board stopped responding"
                            if begun
                            else "no answer from the board; is it running a Mode::Latency build?"
                        )
                    continue
                last_line = time.monotonic()

                if line.startswith("# error"):
                    raise BoardError(line.removeprefix("# error:").strip())
                if line.startswith("# begin"):
                    # Firmware without coil selection would silently use both coils.
                    if coils != "AB" and f"coils={coils}" not in line.split():
                        raise BoardError("the firmware did not select the coil; upload the current build")
                    begun = True
                elif begun and line in ("# end", "# stopped"):
                    return samples
                elif line.startswith("#"):
                    print(f"\n{line}")

                row = parse_row(line)
                if row is None or not begun:
                    continue
                samples.append(row)
                f.write(line + "\n")
                f.flush()
                if row.status != "ok":
                    failures += 1
                    print(f"\ncycle {row.cycle + 1}: {row.status} at {row.keys} keys "
                          f"(tag {row.tag}, GPIO{row.gpio})")
                print(f"\rcycle {row.cycle + 1}/{cycles}  failed samples: {failures}",
                      end="", flush=True)
        except KeyboardInterrupt:
            print("\nInterrupted; keeping the samples so far.")
            return samples
        finally:
            port.write(b"x\n")  # Harmless after a normal end; opens every relay otherwise.
            print()


def find_port() -> str:
    from serial.tools import list_ports

    ports = [p.device for p in list_ports.comports() if p.vid == RASPBERRY_PI_VID]
    if len(ports) != 1:
        found = ", ".join(ports) or "none"
        raise BoardError(f"cannot pick the Pico's serial port (found: {found}); use --port")
    return ports[0]


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure key input latency for 1 to 5 held keys.")
    parser.add_argument("--port", help="serial port, e.g. COM5 (default: the only Pico found)")
    parser.add_argument("--cycles", type=int, default=120,
                        help="samples per key count (default: %(default)s)")
    parser.add_argument("--coils", choices=("AB", "A"), default="AB",
                        help="coils to drive (default: %(default)s)")
    parser.add_argument("--out", type=Path,
                        help="CSV file to write (default: results/latency_<time>.csv, or _A.csv with --coils A)")
    parser.add_argument("--analyze", type=Path, metavar="CSV", help="aggregate a saved run and exit")
    args = parser.parse_args()

    if args.analyze:
        print(report(load(args.analyze)))
        return 0
    if not 1 <= args.cycles <= 10000:
        parser.error("--cycles must be between 1 and 10000")

    suffix = "_A" if args.coils == "A" else ""
    out = args.out or Path("results") / f"latency_{datetime.now():%Y%m%d_%H%M%S}{suffix}.csv"
    status = 0
    connected = False
    try:
        import serial

        with serial.Serial(args.port or find_port(), 115200, timeout=0.5) as port:
            connected = True
            run(port, args.cycles, out, args.coils)
    except (BoardError, OSError) as e:  # serial.SerialException is an OSError
        print(f"ERROR: {e}", file=sys.stderr)
        status = 1
    if connected:
        print(report(load(out)))
        print(f"\nSamples saved to {out}")
    return status


if __name__ == "__main__":
    sys.exit(main())
