// Measure parsing separately from procfs I/O on two fixed Linux snapshots.
#include <cstdint>
#include <ctime>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

#include "src/recorder/host.h"

namespace {
std::string Snapshot(const char* path) {
  std::ifstream input(path);
  if (!input) {
    std::cerr << "Cannot open snapshot " << path << '\n';
    return {};
  }
  std::ostringstream data;
  data << input.rdbuf();
  return data.str();
}
}  // namespace

int main(int argc, char** argv) {
  if (argc != 3) {
    std::cerr << "Usage: host_benchmark MEMINFO VMSTAT\n";
    return 1;
  }
  std::istringstream mem(Snapshot(argv[1]));
  std::istringstream vm(Snapshot(argv[2]));
  constexpr int kIterations = 5000;
  uint64_t checksum = 0;
  const auto start = std::clock();
  for (int i = 0; i < kIterations; ++i) {
    mem.clear();
    vm.clear();
    mem.seekg(0);
    vm.seekg(0);
    const auto host = gpucheck::ReadHost(mem, vm);
    if (!host.available || !host.in || !host.out) {
      std::cerr << "Missing memory or swap counters\n";
      return 1;
    }
    checksum += static_cast<uint64_t>(*host.available) + *host.in + *host.out;
  }
  const auto elapsed = std::clock() - start;
  std::cout << 1e6 * elapsed / CLOCKS_PER_SEC / kIterations
            << " CPU us/parse, checksum " << checksum << '\n';
}
