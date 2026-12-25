#pragma once

#include <cstdint>

// Settings for Mode::Latency. See "Latency mode" in README.md.

namespace latency_config {

struct Tag {
  uint8_t relayGpio;  // HIGH closes the photo relay and makes the tag readable
  uint8_t uid[10];
  uint8_t len;  // UID length in bytes: 4, 7 or 10
};

// EDIT THIS: the UID of the tag behind each photo relay, written as in keymap.h.
// The tags send F13 to F17 in this order. keymap.h is not used in this mode.
constexpr Tag TAGS[] = {
    { 21, {0x02,0x16,0x94,0x8E,0x84,0xE0,0x00}, 7 },
    { 22, {0x02,0x16,0x91,0xFA,0x84,0xC0,0x00}, 7 },
    { 26, {0x02,0x16,0x90,0x81,0x04,0xE0,0x00}, 7 },
    { 27, {0x02,0x16,0x93,0x15,0x04,0xE0,0x00}, 7 },
    { 28, {0x02,0x16,0x8F,0x08,0x84,0xE0,0x00}, 7 },
};

// A relay closes after a random delay in this range, so that it does not stay in
// step with the RF loop. The spread should span several A+B rounds.
constexpr uint32_t RELAY_DELAY_MIN_US = 50000;
constexpr uint32_t RELAY_DELAY_MAX_US = 550000;

// Extra field-off time after each sweep when only coil A is driven. Tags left in
// HALT by one sweep are not all found in the next unless they lose power between
// them. With both coils, A is off while B is read; alone, it would be off for only
// about ANTENNA_SETTLE_US. 5.1 ms is the reset time ISO/IEC 14443-3 guarantees.
constexpr uint32_t SINGLE_COIL_FIELD_OFF_US = 5100;

}  // namespace latency_config
