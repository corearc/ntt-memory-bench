#pragma once
#include "memory_model.hpp"
#include <istream>
#include <ostream>
#include <memory>

namespace ntt {
// Requests at each level, not elapsed cycles. Each line retains its prefetch
// origin until a demand uses it, an eviction drops it, or the experiment ends.
enum class Request { read, store, writeback, software, next_line };
struct Prefetch {
    Word requests = 0, fills = 0, useful = 0, evicted_unused = 0;
    Word resident_unused() const { return fills - useful - evicted_unused; }
};
struct LevelStats {
    Word accesses = 0, misses = 0, fills = 0, writebacks = 0, demand = 0, demand_misses = 0;
    Prefetch sw, hw;
};
struct Counters {
    Word read = 0, written = 0, prefetch_issued = 0, memory_read = 0, memory_write = 0;
    std::vector<LevelStats> cache;
};
struct Geometry {
    unsigned capacity, line, ways;
    bool next;
};
struct Level {
    struct Entry {
        Word tag = 0;
        bool dirty = false;
        Prefetch *origin = nullptr;
    };
    Geometry g;
    unsigned sets;
    std::vector<Entry> lines;
    explicit Level(Geometry spec)
        : g(spec), sets(g.capacity / g.line / g.ways), lines(g.capacity / g.line) {}
};

class Cache {
    std::vector<Level> bank;

    // Returns the first serving level of the current request, or depth for memory.
    unsigned transfer(unsigned level, Word address, unsigned size, Request kind, Counters &counts) {
        if (level == bank.size()) {
            if (kind == Request::writeback)
                counts.memory_write += size;
            else
                counts.memory_read += size;
            return level;
        }
        unsigned line = bank[level].g.line, source = level;
        while (size) {
            unsigned part = std::min(size, line - unsigned(address % line));
            source = std::max(source, access(level, address / line, part, kind, counts));
            address += part;
            size -= part;
        }
        return source;
    }

    unsigned access(unsigned l, Word id, unsigned size, Request kind, Counters &counts) {
        auto &b = bank[l];
        auto &c = counts.cache[l];
        const auto g = b.g;
        bool demand = kind == Request::read || kind == Request::store;
        bool write = kind == Request::store || kind == Request::writeback;
        Prefetch *pf = kind == Request::software    ? &c.sw
                       : kind == Request::next_line ? &c.hw
                                                    : nullptr;
        ++c.accesses;
        if (demand)
            ++c.demand;
        if (pf)
            ++pf->requests;
        auto *set = b.lines.data() + (id % b.sets) * g.ways;
        unsigned pos = 0;
        while (pos < g.ways && set[pos].tag && set[pos].tag != id + 1)
            ++pos;
        bool miss = pos == g.ways || !set[pos].tag;
        unsigned source = l;
        if (miss) {
            ++c.misses;
            if (demand)
                ++c.demand_misses;
            if (pos == g.ways)
                --pos;
            auto victim = set[pos];
            if (victim.origin)
                ++victim.origin->evicted_unused;
            if (victim.dirty) {
                ++c.writebacks;
                transfer(l + 1, (victim.tag - 1) * g.line, g.line, Request::writeback, counts);
            }
            if (kind != Request::writeback || size != g.line) {
                ++c.fills;
                if (pf)
                    ++pf->fills;
                source = transfer(l + 1, id * g.line, g.line, pf ? kind : Request::read, counts);
            }
            set[pos] = {id + 1, false, pf};
        } else if (demand && set[pos].origin) {
            ++set[pos].origin->useful;
            set[pos].origin = nullptr;
        }
        if (write)
            set[pos].dirty = true;
        auto touched = set[pos];
        std::move_backward(set, set + pos, set + pos + 1);
        set[0] = touched;
        if (miss && kind == Request::read && g.next)
            access(l, id + 1, g.line, Request::next_line, counts);
        return source;
    }

public:
    explicit Cache(std::istream &in) {
        unsigned depth;
        if (!(in >> depth) || depth > 8)
            throw std::invalid_argument("bad cache depth");
        for (unsigned i = 0; i < depth; ++i) {
            Geometry g{};
            if (!(in >> g.capacity >> g.line >> g.ways >> g.next) || g.line < 8 ||
                (g.line & (g.line - 1)) || !g.ways || !g.capacity ||
                g.capacity % (Word(g.line) * g.ways) || g.capacity / g.line > (1u << 24))
                throw std::invalid_argument("bad geometry");
            bank.emplace_back(g);
        }
    }
    unsigned depth() const { return bank.size(); }
    unsigned line(unsigned i) const { return bank[i].g.line; }
    unsigned request(Word address, Op op, Counters &counts) {
        if (bank.empty())
            return 0;
        Request kind = op == Op::load    ? Request::read
                       : op == Op::store ? Request::store
                                         : Request::software;
        return transfer(0, address, sizeof(Word), kind, counts);
    }
    void reset() {
        for (auto &b : bank) {
            for (auto &e : b.lines) {
                if (e.origin)
                    ++e.origin->evicted_unused;
                e = {};
            }
        }
    }
};
} // namespace ntt
