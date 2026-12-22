#pragma once

#include <cstdint>

// Decides what a latency run does next and judges each sample. Free of hardware
// access so it can be tested on a PC (test/host/test_sequencer.cpp).
//
// One cycle turns the tags on one after another and leaves them on, which gives
// one sample for each key count from 1 to TAG_COUNT. The tag a cycle starts with
// advances by one per cycle, so key count is not confounded with tag position.

namespace latency {

constexpr uint8_t TAG_COUNT = 5;

// Longest wait for a key press after its relay closed.
constexpr uint32_t SAMPLE_TIMEOUT_US = 2000000;

// Longest wait for every tag to disappear after all relays opened.
constexpr uint32_t RELEASE_TIMEOUT_US = 3000000;

enum class Status : uint8_t {
  Ok,
  Timeout,     // no key press within SAMPLE_TIMEOUT_US
  Dropped,     // a held key was released, so fewer keys were down than intended
  Unexpected,  // another tag's key was pressed, e.g. two UIDs are swapped
  Early,       // the key was pressed before the relay closed
  UsbTimeout,  // pressed, but the host did not take the report
};

// What the firmware saw since the sample was armed. Times are time_us_32().
struct Observation {
  bool relayOn = false;
  uint32_t relayUs = 0;
  bool pressed = false;
  uint32_t pressUs = 0;
  bool usbDone = false;
  uint32_t usbUs = 0;
  bool heldReleased = false;
  bool unexpectedKey = false;
};

struct Record {
  uint16_t cycle = 0;
  uint8_t keys = 0;  // keys down including the measured one
  uint8_t tag = 0;   // 0-based index of the measured tag
  Status status = Status::Ok;
  uint32_t pressLatencyUs = 0;  // both only set for Status::Ok
  uint32_t usbLatencyUs = 0;
};

class Sequencer {
 public:
  enum class Command : uint8_t {
    None,
    AllOff,  // open every relay
    Arm,     // clear the observation, then close relay `tag` after a random delay
  };

  struct Output {
    Command command = Command::None;
    uint8_t tag = 0;
    bool hasRecord = false;
    Record record;
    bool finished = false;  // the run ended, normally or because of `stuck`
    bool stuck = false;     // a tag was still detected with every relay open
  };

  void start(uint16_t cycles) {
    cycles_ = cycles;
    cycle_ = 0;
    state_ = State::Starting;
  }

  void stop() { state_ = State::Idle; }

  bool running() const { return state_ != State::Idle; }

  // `allReleased`: no measured tag is detected any more.
  Output update(uint32_t nowUs, const Observation &obs, bool allReleased) {
    Output out;
    switch (state_) {
      case State::Idle:
        break;

      case State::Starting:
        openAll(nowUs, out);
        break;

      case State::Releasing:
        if (allReleased) {
          if (cycle_ >= cycles_) {
            state_ = State::Idle;
            out.finished = true;
          } else {
            held_ = 0;
            arm(out);
          }
        } else if (elapsed(releaseStartUs_, nowUs) >
                   static_cast<int32_t>(RELEASE_TIMEOUT_US)) {
          state_ = State::Idle;
          out.finished = true;
          out.stuck = true;
        }
        break;

      case State::Sampling:
        sample(nowUs, obs, out);
        break;
    }
    return out;
  }

 private:
  enum class State : uint8_t { Idle, Starting, Releasing, Sampling };

  // Signed, so an event slightly later than `toUs` is negative rather than huge,
  // and correct across the wrap of the 32-bit clock.
  static int32_t elapsed(uint32_t fromUs, uint32_t toUs) {
    return static_cast<int32_t>(toUs - fromUs);
  }

  uint8_t currentTag() const {
    return static_cast<uint8_t>((cycle_ + held_) % TAG_COUNT);
  }

  void arm(Output &out) {
    state_ = State::Sampling;
    out.command = Command::Arm;
    out.tag = currentTag();
  }

  void openAll(uint32_t nowUs, Output &out) {
    state_ = State::Releasing;
    releaseStartUs_ = nowUs;
    out.command = Command::AllOff;
  }

  void sample(uint32_t nowUs, const Observation &obs, Output &out) {
    Status status = Status::Ok;
    if (obs.unexpectedKey) {
      status = Status::Unexpected;
    } else if (obs.pressed &&
               (!obs.relayOn || elapsed(obs.relayUs, obs.pressUs) < 0)) {
      status = Status::Early;
    } else if (obs.heldReleased) {
      status = Status::Dropped;
    } else if (obs.pressed) {
      status = obs.usbDone ? Status::Ok : Status::UsbTimeout;
    } else if (obs.relayOn && elapsed(obs.relayUs, nowUs) >
                                  static_cast<int32_t>(SAMPLE_TIMEOUT_US)) {
      status = Status::Timeout;
    } else {
      return;  // Still waiting.
    }

    out.hasRecord = true;
    out.record.cycle = cycle_;
    out.record.keys = held_ + 1;
    out.record.tag = currentTag();
    out.record.status = status;
    if (status == Status::Ok) {
      out.record.pressLatencyUs = obs.pressUs - obs.relayUs;
      out.record.usbLatencyUs = obs.usbUs - obs.relayUs;
    }

    if (status == Status::Ok && held_ + 1 < TAG_COUNT) {
      ++held_;
      arm(out);
    } else {
      // Cycle complete, or the intended number of held keys is lost.
      ++cycle_;
      openAll(nowUs, out);
    }
  }

  State state_ = State::Idle;
  uint16_t cycles_ = 0;
  uint16_t cycle_ = 0;
  uint8_t held_ = 0;  // keys already down
  uint32_t releaseStartUs_ = 0;
};

}  // namespace latency
