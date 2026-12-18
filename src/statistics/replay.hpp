#pragma once
#include "../rns.hpp"
#include "../memory/cache.hpp"
#include <fstream>

namespace ntt {
template <> struct ExperimentSink<RunMode::Report> {
private:
    Cache cache;
    std::array<std::array<Counters, logical_objects>, LOGN> stats{};
    const Config &cfg;
    std::size_t id = 0;
    Word coeff_base, table_base, serial = 0, trace_limit = 0;
    bool cold;
    std::ofstream trace;

    void record(StepDesc from, StepDesc use, Op op, Object object, unsigned index) {
        if (index >= N || unsigned(object) >= logical_objects)
            throw std::logic_error("access outside polynomial");
        auto &c = stats[from.stage - 1][unsigned(object)];
        if (op == Op::load)
            c.read += 8;
        if (op == Op::store)
            c.written += 8;
        if (op == Op::prefetch)
            ++c.prefetch_issued;
        Word addr = object == Object::coeff
                        ? coeff_base + (id % cfg.count()) * bytes + sizeof(Word) * index
                        : table_base + tw_words * (id % cfg.LIMBS) * bytes +
                              sizeof(Word) * Limb::offset(object, index);
        unsigned hit = cache.request(addr, op, c);
        if (serial < trace_limit) {
            const char *action = op == Op::load ? "LD" : op == Op::store ? "ST" : "PF";
            auto completed = [](StepDesc s) -> Word {
                return Word(s.stage - 1) * (N / 2) + s.block * s.half();
            };
            trace << serial << ',' << id << ',' << from.stage - 1 << ',' << from.block << ','
                  << from.i(N) << ',' << action << ',' << names[unsigned(object)] << ',' << index
                  << ',' << addr << ',' << use.stage - 1 << ',' << use.i(N) << ','
                  << completed(use) - completed(from) << ',';
            if (!cache.depth())
                trace << "NA";
            else if (hit == cache.depth())
                trace << "memory";
            else
                trace << 'L' << hit + 1;
            trace << '\n';
        }
        ++serial;
    }

public:
    ExperimentSink(const Config &conf, std::istream &in) : cache(in), cfg(conf) {
        if (!(in >> coeff_base >> table_base >> cold >> trace_limit))
            throw std::invalid_argument("invalid replay parameters");
        for (auto &stage : stats)
            for (auto &obj : stage)
                obj.cache.resize(cache.depth());
        if (trace_limit) {
            trace.exceptions(std::ios::badbit | std::ios::failbit);
            trace.open("events.csv");
            trace << "event,ntt,stage,group,step,op,object,index,address_B,target_stage,target_"
                     "step,lead_butterflies,model_source\n";
        }
    }
    void event(StepDesc s, Op op, Object obj, unsigned index) { record(s, s, op, obj, index); }
    void hint(StepDesc s, StepDesc use, Object obj, unsigned index, const Word *) {
        record(s, use, Op::prefetch, obj, index);
    }

    void execute(Version v) {
        auto p = policy_for(cfg, v);
        ScheduleReport schedule_report(p.global_prefetch && v == Version::B1, trace_limit, p.V);
        std::ofstream per;
        per.exceptions(std::ios::badbit | std::ios::failbit);
        per.open("ntts.csv");
        per << "batch,component,limb,logical_read_B,logical_write_B,prefetch_issued";
        if (cache.depth())
            per << ",model_memory_read_B,model_memory_write_B";
        per << '\n';
        std::array<Word, 5> previous{};
        Rns::replay(cfg, [&](Word index, Poly &a, const Limb &limb) {
            id = index;
            if (cold && id)
                cache.reset();
            Rns::run_one(a, limb, v, p, *this, nullptr, &schedule_report);
            std::array<Word, 5> total{};
            for (auto &stage : stats)
                for (auto &x : stage) {
                    total[0] += x.read;
                    total[1] += x.written;
                    total[2] += x.prefetch_issued;
                    total[3] += x.memory_read;
                    total[4] += x.memory_write;
                }
            per << id % cfg.count() / (cfg.LIMBS * cfg.components) << ','
                << id / cfg.LIMBS % cfg.components << ',' << id % cfg.LIMBS;
            for (unsigned j = 0; j < (cache.depth() ? 5u : 3u); ++j)
                per << ',' << total[j] - previous[j];
            previous = total;
            per << '\n';
        });
        schedule_report.close();
        per.close();
        if (trace_limit)
            trace.close();
    }

    void report(std::ostream &out) const {
        out << "stage,object,logical_read_B,logical_write_B,prefetch_issued";
        for (unsigned l = 1; l <= cache.depth(); ++l) {
            for (auto name : {"accesses", "misses", "fills", "fill_B", "writebacks", "writeback_B",
                              "demand", "demand_misses"})
                out << ",model_L" << l << '_' << name;
            for (auto kind : {"sw", "next"})
                for (auto name : {"requests", "fills", "useful", "redundant", "unused_evicted",
                                  "unused_resident"})
                    out << ",model_L" << l << '_' << kind << '_' << name;
        }
        if (cache.depth())
            out << ",model_memory_read_B,model_memory_write_B";
        out << '\n';
        for (unsigned s = 0; s < LOGN; ++s)
            for (unsigned obj = 0; obj < logical_objects; ++obj) {
                const auto &x = stats[s][obj];
                out << s << ',' << names[obj] << ',' << x.read << ',' << x.written << ','
                    << x.prefetch_issued;
                for (unsigned l = 0; l < cache.depth(); ++l) {
                    const auto &c = x.cache[l];
                    out << ',' << c.accesses << ',' << c.misses << ',' << c.fills << ','
                        << c.fills * cache.line(l) << ',' << c.writebacks << ','
                        << c.writebacks * cache.line(l) << ',' << c.demand << ','
                        << c.demand_misses;
                    for (const auto &pf : {c.sw, c.hw})
                        out << ',' << pf.requests << ',' << pf.fills << ',' << pf.useful << ','
                            << pf.requests - pf.fills << ',' << pf.evicted_unused << ','
                            << pf.resident_unused();
                }
                if (cache.depth())
                    out << ',' << x.memory_read << ',' << x.memory_write;
                out << '\n';
            }
    }
};
} // namespace ntt
