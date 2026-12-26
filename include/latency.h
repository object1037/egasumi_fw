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
// taken the report of the measured key, at most a few poll intervals. `coilA`: the
// tag was read on coil A, otherwise on coil B.
void beforePress(uint8_t key, bool coilA);
void afterPress();

// Call for every tag a sweep has read, after the presses.
void onTagRead(const uint8_t *uid, uint8_t len, bool coilA);

// Call at the end of every sweep, after onTagRead(), with its RFAL return code.
void onSweepEnd(bool coilA, uint16_t error);

// Call when a held key is released.
void onRelease(uint8_t key);

// False while a run drives coil A only.
bool coilBEnabled();

// Call once per round of sweeps. `tagDetected`: any measured tag is still tracked.
void poll(bool tagDetected);

}  // namespace latency
