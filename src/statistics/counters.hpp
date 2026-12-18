#pragma once
#include "../memory/memory_model.hpp"
#include <limits>

namespace ntt {
namespace vrf {

constexpr unsigned coeff = unsigned(Object::coeff), root = unsigned(Object::root),
                   shoup = unsigned(Object::shoup), twiddle = unsigned(Object::twiddle);
constexpr Word none = std::numeric_limits<Word>::max();

struct Counters {
    Word loads[object_count]{}, stores = 0, reads = 0, writes = 0, butterflies = 0;
    Word prefetched = 0;
    Word allocations = 0, releases = 0, peak = 0, events = 0;
};

struct Reuse {
    Word loads = 0, stores = 0, reads = 0, writes = 0, words_read = 0, words_written = 0;
};

struct Register {
    unsigned object = 0, vector = 0;
    bool valid = false, dirty = false;
    Word allocation = none, load = none, first = none, last = none, store = none;
    Word reads = 0, writes = 0;
};

} // namespace vrf
} // namespace ntt
