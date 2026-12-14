#pragma once
#include "../statistics/trace.hpp"

namespace ntt::vrf {
// One shared register file. Only load/store touch the simulated HBM arrays.
// Registers [0,temporary) are reserved for arithmetic throughout the transform.
class VRF {
    Output &out;
    const unsigned V, capacity, temporary, vectors, slots;
    const Word id;
    Regions regions;
    std::vector<Register> regs;
    std::vector<Word> values;
    std::vector<unsigned> free_ids, resident;
    std::vector<Reuse> reuse;
    unsigned live[object_count]{};
    StepDesc sd{1, 0};
    unsigned j = 0;
    Counters stats;

    unsigned key(unsigned obj, unsigned vec) const { return obj * vectors + vec; }
    Word address(unsigned obj, unsigned vec) const { return regions[obj].base + Word(vec) * V * 8; }
    unsigned occupied() const { return slots - free_ids.size(); }
    Word *lanes(unsigned r) {
        const auto offset = std::size_t(r - temporary) * V;
        if (r < temporary || offset >= values.size())
            fail("unbacked VRF register");
        return values.data() + offset;
    }
    [[noreturn]] void fail(const std::string &why) const {
        throw std::runtime_error(why + " at NTT " + std::to_string(id) + ", stage " +
                                 std::to_string(sd.stage - 1) + ", step " + std::to_string(sd.i()));
    }

    void event(const char *op, unsigned r, unsigned offset = 0, unsigned words = 0,
               unsigned butterflies = 0) {
        ++stats.events;
        stats.peak = std::max<Word>(stats.peak, occupied());
        auto *reg = r == capacity ? nullptr : &regs.at(r);
        out.event({id, sd, j, V}, {live, temporary, occupied(), capacity - occupied()}, op, r, reg,
                  reg ? address(reg->object, reg->vector) : 0, offset, words, butterflies);
    }
    void use(unsigned r, unsigned index, unsigned count, bool write) {
        auto &reg = regs.at(r);
        if (!reg.valid || reg.vector != index / V || index % V + count > V || index + count > N)
            fail("invalid register access");
        if (reg.first == none)
            reg.first = out.serial;
        reg.last = out.serial;
        auto &u = reuse[key(reg.object, reg.vector)];
        if (write) {
            if (!regions[reg.object].destination)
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
    VRF(Output &o, unsigned width, Word ntt, Regions backing, unsigned registers, unsigned temp)
        : out(o), V(width), capacity(registers), temporary(temp), vectors((N + V - 1) / V),
          slots(std::min(capacity, temporary + unsigned(backing.size()) * vectors)), id(ntt),
          regions(backing), regs(slots), values(std::size_t(slots - temporary) * V),
          resident(backing.size() * vectors, capacity), reuse(backing.size() * vectors) {
        // No transform can hold more than all three arrays. Use low IDs first.
        for (unsigned r = slots; r > temporary; --r)
            free_ids.push_back(r - 1);
    }

    void position(StepDesc step, unsigned offset) {
        sd = step;
        j = offset;
    }

    bool contains(Object obj, unsigned index) const {
        return resident.at(key(unsigned(obj), index / V)) != capacity;
    }
    unsigned load(Object object, unsigned index, bool prefetch = false) {
        unsigned obj = unsigned(object);
        if (obj >= regions.size() || index >= N)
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

        const Word *src = regions[obj].source;
        const unsigned start = vec * V, valid = std::min(V, N - start);
        std::copy_n(src + start, valid, lanes(r));
        std::fill(lanes(r) + valid, lanes(r) + V, 0);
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
        if (r == capacity || index >= N)
            fail("access before load");
        return r;
    }
    Region access(Object obj, unsigned index, unsigned count) {
        auto r = lookup(obj, index);
        use(r, index, count, false);
        auto ptr = lanes(r) + index % V;
        return {ptr, regions[unsigned(obj)].destination ? ptr : nullptr, 0};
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
        if (!reg.valid || !regions[reg.object].destination || !reg.dirty)
            fail("invalid HBM store");
        unsigned start = reg.vector * V;
        std::copy_n(lanes(r), std::min(V, N - start), regions[reg.object].destination + start);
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
        out.record_lifetime(id, r, reg, address(reg.object, reg.vector));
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
        for (unsigned obj = coeff; obj < regions.size(); ++obj) {
            for (unsigned vec = 0; vec < vectors; ++vec) {
                auto &u = reuse[key(obj, vec)];
                if (!u.loads)
                    continue;
                out.record_reuse(id, obj, vec, address(obj, vec), u);
            }
        }
    }
};
} // namespace ntt::vrf
