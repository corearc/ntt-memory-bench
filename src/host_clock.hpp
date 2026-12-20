#pragma once
#include <chrono>
#include <cstdint>

// Only for the native research executable on hosts without an x86 TSC.
// The cycle simulator is independent of the host timestamp.
static inline uint64_t now_cycles() {
    using namespace std::chrono;
    return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
}
