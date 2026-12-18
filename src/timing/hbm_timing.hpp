#pragma once
#include "../config.hpp"
#include <functional>
#include <queue>

namespace ntt::timing {
struct Span {
    Word issue, ready; // Half-open, ready is the first cycle a consumer can issue.
};

struct HbmConfig {
    Word load, store, bandwidth, outstanding;
};

// Shared, in-order request bus. Latency includes the transfer. The bus can
// start a new transfer before an earlier request has completed.
class HbmTiming {
    HbmConfig cfg;
    Word next = 0;
    std::priority_queue<Word, std::vector<Word>, std::greater<Word>> pending;
public:
    Word service, peak = 0;
    std::vector<Span> bus, flights;

    HbmTiming(HbmConfig config, Word bytes)
        : cfg(config), service((bytes + cfg.bandwidth - 1) / cfg.bandwidth) {
        if (std::min(cfg.load, cfg.store) < service)
            throw std::invalid_argument("HBM latency must include bus service time");
    }
    Span request(Word earliest, bool store) {
        Word issue = std::max(earliest, next);
        if (pending.size() == cfg.outstanding)
            issue = std::max(issue, pending.top());
        while (!pending.empty() && pending.top() <= issue)
            pending.pop();
        next = issue + service;
        Word ready = issue + (store ? cfg.store : cfg.load);
        pending.push(ready);
        peak = std::max<Word>(peak, pending.size());
        bus.push_back({issue, next});
        flights.push_back({issue, ready});
        return flights.back();
    }
};
} // namespace ntt::timing
