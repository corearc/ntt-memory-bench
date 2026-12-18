#pragma once
#include "hbm.hpp"
#include "../statistics/trace.hpp"
#include "../timing/cycle_model.hpp"

namespace ntt::vrf {
// One shared register file. Only load/store touch the simulated HBM arrays.
// Registers [0,temporary) are reserved for arithmetic throughout the transform.
class VRF {
    Output &out;
    timing::CycleModel *cycles;
    const unsigned V, capacity, temporary, vectors, slots;
    const Word id;
    HBM hbm;
    std::vector<Register> regs;
    std::vector<Word> values;
    std::vector<unsigned> free_ids, resident;
    std::vector<Reuse> reuse;
    unsigned live[object_count]{};
    StepDesc sd{1, 0};
    unsigned j = 0;
    Counters stats;

    unsigned key(unsigned obj, unsigned vec) const { return obj * vectors + vec; }
    unsigned occupied() const { return slots - free_ids.size(); }
    Word *lanes(unsigned r) {
        const auto offset = std::size_t(r - temporary) * V;
        if (r < temporary || offset >= values.size())
            fail("unbacked VRF register");
        return values.data() + offset;
    }
    [[noreturn]] void fail(const std::string &why) const {
        throw std::runtime_error(why + " at NTT " + std::to_string(id) + ", stage " +
                                 std::to_string(sd.stage - 1) + ", step " +
                                 std::to_string(sd.i(N)));
    }

    void event(const char *op, unsigned r, unsigned offset = 0, unsigned words = 0,
               unsigned butterflies = 0) {
        ++stats.events;
        stats.peak = std::max<Word>(stats.peak, occupied());
        auto *reg = r == capacity ? nullptr : &regs.at(r);
        // Observe every event, even when the CSV trace is disabled or truncated.
        if (cycles)
            cycles->event(out.serial, id, sd, j, op, r, reg,
                          reg ? hbm.address(reg->object, reg->vector) + offset * sizeof(Word) : 0,
                          reg ? reg->vector * V + offset : 0, words, butterflies);
        out.event({id, sd, j, V}, {live, temporary, occupied(), capacity - occupied()}, op, r, reg,
                  reg ? hbm.address(reg->object, reg->vector) : 0, offset, words, butterflies);
    }
    void use(unsigned r, unsigned index, unsigned count, bool write) {
        auto &reg = regs.at(r);
        if (!reg.valid || reg.vector != index / V || index % V + count > V ||
            index + count > region_words(reg.object))
            fail("invalid register access");
        if (reg.first == none)
            reg.first = out.serial;
        reg.last = out.serial;
        auto &u = reuse[key(reg.object, reg.vector)];
        if (write) {
            if (!hbm.writable(reg.object))
                fail("write to read-only region");
            reg.dirty = true;
            ++reg.writes;
            ++u.writes;
            u.words_written += count;
            stats.writes += count * 8;
        } else {
            ++reg.reads;
            ++u.reads;
            u.words_read += count;
            stats.reads += count * 8;
        }
        event(write ? "VRF_WRITE" : "VRF_READ", r, index % V, count);
    }

public:
    VRF(Output &o, unsigned width, Word ntt, Regions backing, unsigned registers, unsigned temp,
        timing::CycleModel *model)
        : out(o), cycles(model), V(width), capacity(registers), temporary(temp),
          vectors(((interleaved ? 2 : 1) * N + V - 1) / V),
          slots(std::min(capacity, temporary + logical_objects * ((N + V - 1) / V))), id(ntt),
          hbm(backing, V), regs(slots), values(std::size_t(slots - temporary) * V),
          resident(backing.size() * vectors, capacity), reuse(backing.size() * vectors) {
        // Cap physical backing at the size of the transform. Use low IDs first.
        for (unsigned r = slots; r > temporary; --r)
            free_ids.push_back(r - 1);
    }

    void position(StepDesc step, unsigned offset) {
        sd = step;
        j = offset;
    }

    bool paired() const { return interleaved && V >= 2; }
    bool contains(Object obj, unsigned index) const {
        return resident.at(key(unsigned(obj), index / V)) != capacity;
    }
    unsigned load(Object object, unsigned index, bool prefetch = false) {
        unsigned obj = unsigned(object);
        if (obj >= object_count || index >= region_words(obj))
            fail("invalid HBM address");
        unsigned vec = index / V, k = key(obj, vec);
        if (resident[k] != capacity)
            return resident[k];
        if (free_ids.empty())
            fail("VRF overflow, no implicit spill");
        unsigned r = free_ids.back();
        free_ids.pop_back();
        auto &reg = regs[r];
        if (reg.valid)
            fail("overwrite of live register");
        reg = Register{};
        reg.object = obj;
        reg.vector = vec;
        reg.allocation = out.serial;
        resident[k] = r;
        ++live[obj];
        ++stats.allocations;
        event("ALLOC", r);

        hbm.load(obj, vec, lanes(r));
        reg.valid = true;
        reg.load = out.serial;
        ++reuse[k].loads;
        ++stats.loads[obj];
        if (prefetch)
            ++stats.prefetched;
        event(prefetch ? "PREFETCH" : "LOAD", r, 0, V);
        return r;
    }

    unsigned lookup(Object obj, unsigned index) const {
        auto r = resident.at(key(unsigned(obj), index / V));
        if (r == capacity || index >= region_words(unsigned(obj)))
            fail("access before load");
        return r;
    }
    Region access(Object obj, unsigned index, unsigned count) {
        auto r = lookup(obj, index);
        use(r, index, count, false);
        auto ptr = lanes(r) + index % V;
        return {ptr, hbm.writable(unsigned(obj)) ? ptr : nullptr, 0};
    }
    void write(Object obj, unsigned index, unsigned count) {
        use(lookup(obj, index), index, count, true);
    }
    void computed(unsigned count) {
        stats.butterflies += count;
        event("COMPUTE", capacity, 0, 0, count);
    }
    void store(unsigned r) {
        auto &reg = regs.at(r);
        if (!reg.valid || !hbm.writable(reg.object) || !reg.dirty)
            fail("invalid HBM store");
        hbm.store(reg.object, reg.vector, lanes(r));
        reg.dirty = false;
        reg.store = out.serial;
        ++stats.stores;
        ++reuse[key(reg.object, reg.vector)].stores;
        event("STORE", r, 0, V);
    }

    void release(unsigned r) {
        auto &reg = regs.at(r);
        if (!reg.valid || reg.dirty || reg.first == none)
            fail("invalid or dirty release");
        reg.valid = false;
        resident[key(reg.object, reg.vector)] = capacity;
        free_ids.push_back(r);
        --live[reg.object];
        ++stats.releases;
        out.record_lifetime(id, r, reg, hbm.address(reg.object, reg.vector));
        event("RELEASE", r);
    }

    Counters end_stage() {
        Counters result = stats;
        stats = {};
        return result;
    }
    unsigned occupancy() const { return occupied(); }
    void finish() {
        if (occupied() != temporary)
            fail("leaked register");
        for (unsigned obj = coeff; obj < object_count; ++obj) {
            for (unsigned vec = 0; vec < vectors; ++vec) {
                auto &u = reuse[key(obj, vec)];
                if (!u.loads)
                    continue;
                out.record_reuse(id, obj, vec, hbm.address(obj, vec), u);
            }
        }
    }
};
} // namespace ntt::vrf
