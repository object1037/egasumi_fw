#pragma once

#include <cstdint>

// Mode::Latency: drives the photo relays and times key presses. Only called when
// app::LATENCY_MODE is true.

namespace latency {

// Configure the relay GPIOs, all open.
void begin();

// Key of a measured tag. Returns false for any other UID.
bool findKey(const uint8_t *uid, uint8_t len, uint8_t &key);

// Call directly around Keyboard.press(). afterPress() blocks until the host has
// taken the report of the measured key, at most a few poll intervals.
void beforePress(uint8_t key);
void afterPress();

// Call when a held key is released.
void onRelease();

// False while a run drives coil A only.
bool coilBEnabled();

// Call once per round of sweeps. `tagDetected`: any measured tag is still tracked.
void poll(bool tagDetected);

}  // namespace latency
