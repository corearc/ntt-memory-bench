#include "ntt_kernel.hpp"

// ---- Entry point: one line to run in either mode ----
int main(int argc, char** argv) {
    if (argc > 1 && std::strcmp(argv[1], "report") == 0)
        return Workload<NttKernel, Mode::Report>::run(), 0;
    return Workload<NttKernel, Mode::Timing>::run(), 0;
}
