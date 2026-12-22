# Key input latency measurement: design

Approved 2026-12-22.

## Intent

Measure how long a key press takes, from closing the photo relay that makes an
NFC tag readable until the key report has been sent over USB, and how that
depends on the number of keys held (1 to 5).

## Goals

- Relays on GPIO 21, 22, 26, 27, 28; HIGH makes the tag readable.
- The latency for N keys is that of the Nth key while N-1 keys are already held.
  The keys are never pressed together.
- Runs unattended, at least 100 valid samples per key count, aggregated on the PC.
- The user edits the tag UIDs.
- The detection-to-press path is the one keyboard mode uses.

Non-goals: changing the reader's speed, measuring key release, OS-side latency.

## Approaches

1. **Time everything on the board (chosen).** One clock for the relay and the USB
   completion callback (`tud_hid_report_complete_cb`), so there is no
   synchronisation error.
2. Timestamp the key event on the PC. Rejected: OS jitter and clock alignment.
3. Logic analyser on D+/D-. Rejected: extra equipment for no useful precision.

## Design

- `Mode::Latency` in `app_config.h`; HID keyboard plus serial, like keyboard mode.
- One cycle turns the five relays on one after another and leaves them on. Each
  step is one sample for N = 1..5. Then all relays go off until every tag is gone.
- The tag that starts the cycle advances by one each cycle, so key count is not
  confounded with tag position.
- A hardware timer closes the relay after a random 50 to 550 ms. The RF loop would
  otherwise always see the relay close at the same phase of its sweep.
- Two times per sample, both from the relay closing: just before
  `Keyboard.press()`, and when the host has taken the report.
- The core runs the USB task every 1 ms, which would delay the second timestamp, so
  the firmware runs the USB task itself until the report completes.
- Keys are F13 to F17, so a run types nothing on the PC.
- A sample with a timeout (2 s) or a held key that dropped out is recorded with its
  status, excluded from the statistics, and ends its cycle.
- `include/latency_config.h` holds the GPIO and UID table.
- `tools/latency.py` starts the run, saves every sample as CSV and prints n, mean,
  SD, median, 95th percentile, min and max per key count.

## Known limits

- The relay's own turn-on time is included.
- The HID poll interval is the core default, 10 ms; it is measured as is.
