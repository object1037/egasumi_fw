#include "latency.h"

#include <Arduino.h>
#include <HID_Keyboard.h>
#include <USB.h>
#include <cstdlib>
#include <cstring>
#include <hardware/gpio.h>
#include <pico/time.h>
#include <tusb.h>

#include "app_config.h"
#include "latency_config.h"
#include "latency_sequencer.h"

namespace latency {
namespace {

using latency_config::TAGS;

constexpr long kMaxCycles = 10000;

// Longest wait for the host to take a report. The host polls every 10 ms.
constexpr uint32_t kUsbTimeoutUs = 50000;

constexpr bool sameUid(const latency_config::Tag &a, const latency_config::Tag &b) {
  if (a.len != b.len) {
    return false;
  }
  for (uint8_t i = 0; i < a.len; ++i) {
    if (a.uid[i] != b.uid[i]) {
      return false;
    }
  }
  return true;
}

constexpr bool uidIsSet(const latency_config::Tag &tag) {
  for (uint8_t i = 0; i < tag.len; ++i) {
    if (tag.uid[i] != 0) {
      return true;
    }
  }
  return false;
}

constexpr bool uidsAreUsable() {
  for (uint8_t i = 0; i < TAG_COUNT; ++i) {
    if (!uidIsSet(TAGS[i])) {
      return false;
    }
    for (uint8_t j = i + 1; j < TAG_COUNT; ++j) {
      if (sameUid(TAGS[i], TAGS[j])) {
        return false;
      }
    }
  }
  return true;
}

static_assert(sizeof(TAGS) / sizeof(TAGS[0]) == TAG_COUNT,
              "latency_config.h: TAGS needs exactly five rows");
static_assert(!app::LATENCY_MODE || uidsAreUsable(),
              "latency_config.h: fill in a different UID for each of the five tags");

// F13 to F17 do nothing on an ordinary PC, so a run does not type into it.
constexpr uint8_t keyOf(uint8_t tag) { return KEY_F13 + tag; }

Sequencer gSequencer;
bool gCoilB = true;

// State of the armed sample. The relay fields are written by the timer interrupt,
// the USB fields by whichever context runs the USB task.
bool gArmed = false;
uint8_t gTarget = 0;
alarm_id_t gRelayAlarm = 0;
volatile bool gRelayOn = false;
volatile uint32_t gRelayUs = 0;
bool gPressed = false;
uint32_t gPressUs = 0;
volatile bool gUsbPending = false;
volatile bool gUsbDone = false;
volatile uint32_t gUsbUs = 0;
bool gHeldReleased = false;
bool gUnexpectedKey = false;

int64_t closeRelay(alarm_id_t, void *) {
  gRelayUs = time_us_32();
  gpio_put(TAGS[gTarget].relayGpio, true);
  gRelayOn = true;
  return 0;  // One shot.
}

void openAllRelays() {
  if (gArmed && !gRelayOn) {
    cancel_alarm(gRelayAlarm);
  }
  gArmed = false;
  for (const latency_config::Tag &tag : TAGS) {
    gpio_put(tag.relayGpio, false);
  }
}

void arm(uint8_t tag) {
  gTarget = tag;
  gRelayOn = false;
  gPressed = false;
  gUsbDone = false;
  gHeldReleased = false;
  gUnexpectedKey = false;
  gArmed = true;

  constexpr uint32_t kSpread =
      latency_config::RELAY_DELAY_MAX_US - latency_config::RELAY_DELAY_MIN_US;
  const uint32_t delayUs =
      latency_config::RELAY_DELAY_MIN_US + rp2040.hwrand32() % (kSpread + 1);
  gRelayAlarm = add_alarm_in_us(delayUs, closeRelay, nullptr, true);
}

Observation observe() {
  Observation obs;
  obs.relayOn = gRelayOn;  // Before gRelayUs: the interrupt writes them in reverse.
  obs.relayUs = gRelayUs;
  obs.pressed = gPressed;
  obs.pressUs = gPressUs;
  obs.usbDone = gUsbDone;
  obs.usbUs = gUsbUs;
  obs.heldReleased = gHeldReleased;
  obs.unexpectedKey = gUnexpectedKey;
  return obs;
}

const char *statusName(Status status) {
  switch (status) {
    case Status::Ok:         return "ok";
    case Status::Timeout:    return "timeout";
    case Status::Dropped:    return "dropped";
    case Status::Unexpected: return "unexpected";
    case Status::Early:      return "early";
    case Status::UsbTimeout: return "usb_timeout";
  }
  return "?";
}

void printRecord(const Record &r) {
  Serial.printf("%u,%u,%u,%u,%s,", r.cycle, r.keys, r.tag + 1,
                TAGS[r.tag].relayGpio, statusName(r.status));
  if (r.status == Status::Ok) {
    Serial.printf("%lu,%lu\r\n", static_cast<unsigned long>(r.pressLatencyUs),
                  static_cast<unsigned long>(r.usbLatencyUs));
  } else {
    Serial.print(",\r\n");
  }
}

void stopRun() {
  gSequencer.stop();
  openAllRelays();
}

// "s<cycles>" starts a run with both coils, "s<cycles>a" with coil A only, "x"
// stops it.
void handleCommand(const char *command) {
  if (command[0] == 's') {
    char *end = nullptr;
    const long cycles = strtol(command + 1, &end, 10);
    if (cycles < 1 || cycles > kMaxCycles) {
      Serial.printf("# error: cycles must be 1 to %ld\r\n", kMaxCycles);
      return;
    }
    if (strcmp(end, "") != 0 && strcmp(end, "a") != 0) {
      Serial.print("# error: unknown coil selection\r\n");
      return;
    }
    gCoilB = *end == '\0';
    Serial.printf("# begin cycles=%ld coils=%s\r\n", cycles, gCoilB ? "AB" : "A");
    Serial.print("cycle,keys,tag,gpio,status,press_us,usb_us\r\n");
    gSequencer.start(static_cast<uint16_t>(cycles));
  } else if (command[0] == 'x' && gSequencer.running()) {
    stopRun();
    Serial.print("# stopped\r\n");
  }
}

void readCommands() {
  static char line[12];
  static uint8_t length = 0;
  while (Serial.available() > 0) {
    const char c = static_cast<char>(Serial.read());
    if (c == '\n' || c == '\r') {
      line[length] = '\0';
      length = 0;
      handleCommand(line);
    } else if (length < sizeof(line) - 1) {
      line[length++] = c;
    }
  }
}

}  // namespace

void begin() {
  for (const latency_config::Tag &tag : TAGS) {
    gpio_init(tag.relayGpio);  // Leaves the output latch LOW.
    gpio_set_dir(tag.relayGpio, GPIO_OUT);
  }
}

bool findKey(const uint8_t *uid, uint8_t len, uint8_t &key) {
  for (uint8_t i = 0; i < TAG_COUNT; ++i) {
    if (TAGS[i].len == len && memcmp(TAGS[i].uid, uid, len) == 0) {
      key = keyOf(i);
      return true;
    }
  }
  return false;
}

bool coilBEnabled() { return gCoilB; }

void beforePress(uint8_t key) {
  if (!gArmed) {
    return;
  }
  if (key != keyOf(gTarget)) {
    gUnexpectedKey = true;
    return;
  }
  if (!gPressed) {
    gPressed = true;
    gUsbPending = true;
    gPressUs = time_us_32();
  }
}

void afterPress() {
  if (!gUsbPending) {
    return;
  }
  // The core runs the USB task only once per millisecond, which would delay the
  // completion callback by up to that much. Run it here until the report is out.
  // The sample is over once it is, so blocking the RF loop does not affect it.
  CoreMutex m(&USB.mutex);
  const uint32_t startUs = time_us_32();
  while (gUsbPending && time_us_32() - startUs < kUsbTimeoutUs) {
    tud_task();
  }
  gUsbPending = false;
}

void onRelease() {
  if (gArmed) {
    gHeldReleased = true;
  }
}

void poll(bool tagDetected) {
  readCommands();
  if (!gSequencer.running()) {
    return;
  }
  if (!Serial) {
    stopRun();  // The PC side is gone; do not leave keys held.
    return;
  }

  const Observation obs = observe();
  const Sequencer::Output out =
      gSequencer.update(time_us_32(), obs, !tagDetected);

  if (out.command == Sequencer::Command::AllOff) {
    openAllRelays();
  }
  // Print before arming, so the log traffic is not part of the next sample.
  if (out.hasRecord) {
    printRecord(out.record);
  }
  if (out.command == Sequencer::Command::Arm) {
    arm(out.tag);
  }
  if (out.stuck) {
    Serial.print("# error: a tag is still detected with all relays off\r\n");
  } else if (out.finished) {
    Serial.print("# end\r\n");
  }
}

}  // namespace latency

// Called by TinyUSB when the host has taken an input report. pressKey() only sends
// while no report is in flight, so the first call after it is the measured one.
extern "C" void tud_hid_report_complete_cb(uint8_t, uint8_t const *, uint16_t) {
  if (latency::gUsbPending) {
    latency::gUsbUs = time_us_32();
    latency::gUsbDone = true;
    latency::gUsbPending = false;
  }
}
