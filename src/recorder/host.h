#ifndef SRC_RECORDER_HOST_H_
#define SRC_RECORDER_HOST_H_

#include <cstdint>
#include <limits>
#include <optional>
#include <sstream>
#include <string>

namespace gpucheck {

using Counter = std::optional<int64_t>;
struct Host {
  Counter available, in, out;
};
// Use the first valid memory reading and stop once both swap counters are
// known.
inline Host ReadHost(std::istream &mem, std::istream &vm) {
  Host result;
  std::string line, key, unit;
  int64_t value;
  while (std::getline(mem, line)) {
    if (line.find("MemAvailable:") == std::string::npos) continue;
    std::istringstream row(line);
    if (row >> key >> value >> unit && key == "MemAvailable:" && unit == "kB" &&
        value >= 0 && value <= std::numeric_limits<int64_t>::max() / 1024) {
      result.available = value * 1024;
      break;
    }
  }
  while (vm >> key >> value) {
    if (value < 0) continue;
    if (key == "pswpin") result.in = value;
    if (key == "pswpout") result.out = value;
    if (result.in && result.out) break;
  }
  return result;
}
inline Counter Delta(Counter prev, Counter now) {
  if (!prev || !now || *prev > *now) return {};
  return *now - *prev;
}

}  // namespace gpucheck

#endif  // SRC_RECORDER_HOST_H_
