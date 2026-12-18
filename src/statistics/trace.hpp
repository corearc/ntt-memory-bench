#pragma once
#include "counters.hpp"
#include "../config.hpp"
#include <fstream>

namespace ntt::vrf {
struct TracePosition {
    Word id;
    StepDesc step;
    unsigned j, width;
};
struct Occupancy {
    const unsigned *live;
    unsigned temporary, used, free;
};
struct Output {
    std::ostream &stages;
    bool prefetch;
    std::ofstream events, occupancy, lifetime, reuse;
    Word limit, serial = 0;

    static void open(std::ofstream &f, const char *path, const char *header) {
        f.exceptions(std::ios::failbit | std::ios::badbit);
        f.open(path);
        f << header << '\n';
    }

    Output(std::ostream &stream, Word trace, bool pf) : stages(stream), prefetch(pf), limit(trace) {
        stages << "ntt,batch,component,limb,stage,half,blocks,twiddle_policy,butterflies,"
                  "coeff_loads,root_loads,shoup_loads,coeff_stores,hbm_read_B,hbm_write_B,"
                  "vrf_read_B,vrf_write_B,allocations,releases,peak_vr,end_vr,events"
               << (prefetch ? ",prefetch_issued" : "") << ",twiddle_loads\n";
        open(lifetime, "vrf_lifetime.csv",
             "ntt,allocation,vr,object,vector,address_B,load_event,first_use_event,last_use_event,"
             "store_event,release_event,read_ops,write_ops");
        open(
            reuse, "reuse.csv",
            "ntt,object,vector,address_B,loads,stores,read_ops,write_ops,words_read,words_written");
        if (limit) {
            open(events, "events.csv",
                 "event,ntt,stage,block,step,j,op,object,vr,allocation,vector,index,address_B,"
                 "bytes,butterflies,occupied_vr");
            open(occupancy, "vrf_occupancy.csv",
                 "event,ntt,stage,step,coeff_vr,root_vr,shoup_vr,temporary_vr,occupied_vr,free_vr,twiddle_vr");
        }
    }

    // IDs are global across NTTs. Allocation IDs are the ALLOC event numbers.
    void event(TracePosition position, Occupancy usage, const char *op, unsigned r,
               const Register *reg, Word address, unsigned offset, unsigned words,
               unsigned butterflies) {
        const auto e = serial++;
        auto [id, sd, j, V] = position;
        auto [live, temporary, occupied, free] = usage;
        if (e >= limit)
            return;
        events << e << ',' << id << ',' << sd.stage - 1 << ',' << sd.block << ',' << sd.i(N) << ','
               << j << ',' << op << ',';
        if (!reg) {
            events << ",,,,,";
        } else {
            events << names[reg->object] << ',' << r << ',' << reg->allocation << ',' << reg->vector
                   << ',' << reg->vector * V + offset << ',' << address + offset * 8;
        }
        events << ',' << words * 8 << ',' << butterflies << ',' << occupied << '\n';
        occupancy << e << ',' << id << ',' << sd.stage - 1 << ',' << sd.i(N) << ',' << live[coeff]
                  << ',' << live[root] << ',' << live[shoup] << ',' << temporary << ',' << occupied
                  << ',' << free << ',' << live[twiddle] << '\n';
    }

    void stage(const Config &cfg, Word id, StepDesc sd, unsigned V, unsigned occupied,
               const Counters &stats, const char *policy) {
        const unsigned blocks = N >> sd.stage;
        const auto loads = stats.loads[coeff] + stats.loads[root] + stats.loads[shoup] +
                           stats.loads[twiddle];
        stages << id << ',' << id % cfg.count() / (cfg.LIMBS * cfg.components) << ','
               << id / cfg.LIMBS % cfg.components << ',' << id % cfg.LIMBS << ',' << sd.stage - 1
               << ',' << sd.half() << ',' << blocks << ',' << policy << ',' << stats.butterflies
               << ',' << stats.loads[coeff] << ',' << stats.loads[root] << ',' << stats.loads[shoup]
               << ',' << stats.stores << ',' << loads * V * 8 << ',' << stats.stores * V * 8 << ','
               << stats.reads << ',' << stats.writes << ',' << stats.allocations << ','
               << stats.releases << ',' << stats.peak << ',' << occupied << ',' << stats.events;
        if (prefetch)
            stages << ',' << stats.prefetched;
        stages << ',' << stats.loads[twiddle] << '\n';
    }
    void record_lifetime(Word id, unsigned r, const Register &reg, Word address) {
        lifetime << id << ',' << reg.allocation << ',' << r << ',' << names[reg.object] << ','
                 << reg.vector << ',' << address << ',' << reg.load << ',' << reg.first << ','
                 << reg.last << ',';
        if (reg.store != none)
            lifetime << reg.store;
        lifetime << ',' << serial << ',' << reg.reads << ',' << reg.writes << '\n';
    }
    void record_reuse(Word id, unsigned obj, unsigned vec, Word address, const Reuse &u) {
        reuse << id << ',' << names[obj] << ',' << vec << ',' << address << ',' << u.loads << ','
              << u.stores << ',' << u.reads << ',' << u.writes << ',' << u.words_read << ','
              << u.words_written << '\n';
    }
    void close() {
        stages.flush();
        if (!stages)
            throw std::runtime_error("stage output failed");
        lifetime.close();
        reuse.close();
        if (limit) {
            events.close();
            occupancy.close();
        }
    }
};

} // namespace ntt::vrf
