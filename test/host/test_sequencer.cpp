// Host test for include/latency_sequencer.h. Build and run from the repo root:
//   clang++ -std=c++17 -Wall -Wextra -Iinclude test/host/test_sequencer.cpp -o test_sequencer.exe
//   ./test_sequencer.exe

#include <cstdio>
#include <set>
#include <vector>

#include "latency_sequencer.h"

using namespace latency;
using Command = Sequencer::Command;

static int gFailures = 0;
#define CHECK(cond)                                             \
  do {                                                          \
    if (!(cond)) {                                              \
      printf("FAIL %s:%d: %s\n", __func__, __LINE__, #cond);    \
      ++gFailures;                                              \
    }                                                           \
  } while (0)

// Drives a Sequencer the way latency.cpp does, with a scripted board.
struct Rig {
  Sequencer seq;
  uint32_t now = 0;
  std::set<int> relays;
  std::vector<Record> records;
  bool finished = false;
  bool stuck = false;

  Sequencer::Output step(const Observation &obs, bool released) {
    const Sequencer::Output out = seq.update(now, obs, released);
    if (out.command == Command::AllOff) relays.clear();
    if (out.command == Command::Arm) relays.insert(out.tag);
    if (out.hasRecord) records.push_back(out.record);
    finished = finished || out.finished;
    stuck = stuck || out.stuck;
    return out;
  }

  // Start a run and advance to the first armed sample.
  void begin(uint16_t cycles) {
    seq.start(cycles);
    CHECK(step({}, true).command == Command::AllOff);
    CHECK(step({}, true).command == Command::Arm);
  }
};

static Observation good(uint32_t relayUs, uint32_t press = 40000, uint32_t usb = 45000) {
  Observation o;
  o.relayOn = true;
  o.relayUs = relayUs;
  o.pressed = true;
  o.pressUs = relayUs + press;
  o.usbDone = true;
  o.usbUs = relayUs + usb;
  return o;
}

static void runsEveryKeyCountAndRotatesTheStartingTag() {
  Rig r;
  r.begin(6);
  for (int guard = 0; !r.finished && guard < 1000; ++guard) {
    const bool releasing = r.relays.empty();
    if (!releasing) {
      // N-1 relays stay on while the Nth is measured.
      CHECK(r.relays.size() == r.records.size() % 5 + 1);
    }
    r.step(releasing ? Observation{} : good(r.now), releasing);
    r.now += 100000;
  }
  CHECK(r.finished && !r.stuck && !r.seq.running());
  CHECK(r.relays.empty());
  CHECK(r.records.size() == 30);
  for (size_t i = 0; i < r.records.size(); ++i) {
    const Record &rec = r.records[i];
    CHECK(rec.cycle == i / 5);
    CHECK(rec.keys == i % 5 + 1);
    CHECK(rec.tag == (i / 5 + i % 5) % 5);
    CHECK(rec.status == Status::Ok);
    CHECK(rec.pressLatencyUs == 40000 && rec.usbLatencyUs == 45000);
  }
}

static void waitsForTheSampleAndForRelease() {
  Rig r;
  r.begin(1);
  CHECK(r.step({}, false).command == Command::None);  // relay not on yet
  r.now += 10000000;                                  // no timeout before it is
  CHECK(r.step({}, false).command == Command::None);
  CHECK(r.records.empty());

  Rig s;
  s.seq.start(1);
  CHECK(s.step({}, false).command == Command::AllOff);
  CHECK(s.step({}, false).command == Command::None);
  CHECK(s.step({}, true).command == Command::Arm);
}

static void failureEndsTheCycle(const Observation &obs, uint32_t now, Status expected) {
  Rig r;
  r.begin(2);
  r.now = now;
  CHECK(r.step(obs, false).command == Command::AllOff);
  CHECK(r.records.size() == 1 && r.records[0].status == expected);
  CHECK(r.relays.empty() && !r.finished);
  // The next cycle starts from its own first tag.
  const Sequencer::Output next = r.step({}, true);
  CHECK(next.command == Command::Arm && next.tag == 1);
}

static void everyFailureStatus() {
  Observation timeout;
  timeout.relayOn = true;
  timeout.relayUs = 1000;
  failureEndsTheCycle(timeout, 1000 + SAMPLE_TIMEOUT_US + 1, Status::Timeout);

  Observation dropped = good(1000);
  dropped.heldReleased = true;
  failureEndsTheCycle(dropped, 60000, Status::Dropped);

  Observation unexpected;  // Swapped UIDs: another tag answers instead.
  unexpected.relayOn = true;
  unexpected.relayUs = 1000;
  unexpected.unexpectedKey = true;
  failureEndsTheCycle(unexpected, 60000, Status::Unexpected);

  Observation early;  // Pressed although the relay is still off.
  early.pressed = true;
  early.pressUs = 500;
  failureEndsTheCycle(early, 60000, Status::Early);

  Observation earlyRace = good(1000);  // Relay closed just after the press.
  earlyRace.pressUs = 990;
  failureEndsTheCycle(earlyRace, 60000, Status::Early);

  Observation usb = good(1000);
  usb.usbDone = false;
  failureEndsTheCycle(usb, 60000, Status::UsbTimeout);
}

static void clockEdges() {
  // The relay interrupt fired after `now` was read: must not look like a timeout.
  Rig late;
  late.begin(1);
  Observation o;
  o.relayOn = true;
  o.relayUs = 5010;
  late.now = 5000;
  CHECK(late.step(o, false).command == Command::None);
  CHECK(late.records.empty());

  // The 32-bit microsecond clock wraps between relay and press.
  Rig wrap;
  wrap.begin(1);
  wrap.now = 60000;
  wrap.step(good(0xFFFFF000u), false);
  CHECK(wrap.records.size() == 1 && wrap.records[0].status == Status::Ok);
  CHECK(wrap.records[0].pressLatencyUs == 40000 && wrap.records[0].usbLatencyUs == 45000);
}

static void stuckTagStopsTheRun() {
  Rig r;
  r.seq.start(3);
  r.step({}, false);
  r.now += RELEASE_TIMEOUT_US + 1;
  r.step({}, false);
  CHECK(r.stuck && !r.seq.running());
  CHECK(r.step({}, true).command == Command::None);
}

static void stopAndRestart() {
  Rig r;
  r.begin(5);
  r.seq.stop();
  CHECK(!r.seq.running());
  CHECK(r.step(good(0), true).command == Command::None);
  CHECK(r.records.empty());
  r.begin(1);
  r.step(good(0), false);
  CHECK(r.records.size() == 1 && r.records[0].cycle == 0 && r.records[0].tag == 0);
}

int main() {
  runsEveryKeyCountAndRotatesTheStartingTag();
  waitsForTheSampleAndForRelease();
  everyFailureStatus();
  clockEdges();
  stuckTagStopsTheRun();
  stopAndRestart();
  printf(gFailures ? "%d check(s) failed\n" : "all sequencer tests passed\n", gFailures);
  return gFailures != 0;
}
