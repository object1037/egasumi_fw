# Latency Measurement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Measure relay-to-key-press latency for 1 to 5 held keys, unattended.

**Architecture:** A hardware-free `Sequencer` decides what to do next and judges each
sample. `latency.cpp` owns the relays, timer, timestamps and serial protocol.
`main.cpp` calls it from the existing press, release and loop paths. A Python script
drives the run and aggregates.

**Tech Stack:** Arduino-pico core, TinyUSB, Python 3 stdlib plus pyserial.

**Spec:** docs/superpowers/specs/2026-12-22-latency-measurement-design.md

## Global Constraints

- Relay GPIOs 21, 22, 26, 27, 28, active HIGH. Keys F13 to F17.
- Random delay 50 to 550 ms, sample timeout 2 s, release timeout 3 s, 120 cycles.
- The other three modes keep their behaviour.

## Review Focus

- Relay interrupt fires between reading the clock and evaluating: no false timeout.
- 32-bit microsecond clock wraps mid-sample: latency stays correct.
- Swapped or wrong UIDs: reported as such, not counted as latency.
- Ctrl-C or unplugging mid-run: relays go off, collected samples are kept.
- Fewer than 100 valid samples: the script says so.

## Serial protocol

PC to board: `s<cycles>\n` starts, `x\n` stops. Board to PC: `# begin ...`, the
header `cycle,keys,tag,gpio,status,press_us,usb_us`, one row per sample, then
`# end` or `# stopped`; `# error: ...` on failure. Status is one of `ok`,
`timeout`, `dropped`, `unexpected`, `early`, `usb_timeout`.

### Task 1: Aggregation script

**Files:** Create `tools/latency.py`; Test `tools/test_latency.py`

**Interfaces:** Produces `parse_row(line) -> Sample | None`,
`summarize(samples, field) -> list[Stats]`, `run(port, cycles, out) -> list[Sample]`.

- [ ] Tests: statistics against hand-computed values, failed rows excluded, noise
  lines ignored, low sample count warned, error line and silence raise, Ctrl-C
  sends `x` and keeps the samples
- [ ] Implement; `python -m unittest discover -s tools` passes

### Task 2: Sequencer

**Files:** Create `include/latency_sequencer.h`; Test `test/host/test_sequencer.cpp`

**Interfaces:** Produces `Sequencer::start(uint16_t)`, `stop()`, `running()`,
`Output update(uint32_t nowUs, const Observation&, bool allReleased)`.

- [ ] Tests: order and rotation, N-1 relays stay on, each failure status ends the
  cycle, clock wrap, late interrupt, stuck tag
- [ ] Implement; the clang-built test passes

### Task 3: Firmware mode

**Files:** Create `include/latency_config.h`, `include/latency.h`, `src/latency.cpp`;
Modify `include/app_config.h`, `src/main.cpp`, `README.md`

**Interfaces:** Consumes Task 2. Produces `latency::begin`, `findKey`, `beforePress`,
`afterPress`, `onRelease`, `poll`.

- [ ] Hook into press, release, lookup, logging, setup and loop
- [ ] All four modes build; a latency build without UIDs fails with a clear message
- [ ] README: mode table, procedure, corrected 10 ms poll interval
