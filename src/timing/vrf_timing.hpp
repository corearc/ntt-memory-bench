#pragma once
#include "hbm_timing.hpp"

namespace ntt::timing {
struct PortConfig {
    Word latency, count, ii;
};

// An operand consumes one port per beat. Independent operands can issue
// together. Subsequent beats of the same operand issue in successive cycles
// or later if all ports are reserved.
class Ports {
    PortConfig cfg;
    Word width;
    std::vector<Word> available;
public:
    std::vector<Span> busy;
    Ports(PortConfig config, Word bytes) : cfg(config), width(bytes), available(cfg.count) {}

    Span access(Word earliest, Word bytes, bool serial) {
        Span span{};
        for (Word offset = 0; offset < bytes; offset += width) {
            auto port = std::min_element(available.begin(), available.end());
            Word issue = std::max(*port, earliest);
            *port = issue + cfg.ii;
            if (!offset)
                span.issue = issue;
            span.ready = issue + cfg.latency;
            busy.push_back({issue, issue + 1});
            earliest = serial ? span.ready : issue + 1;
        }
        return span;
    }
};
} // namespace ntt::timing
