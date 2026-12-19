#ifndef SRC_RECORDER_HOST_H_
#define SRC_RECORDER_HOST_H_

#include <limits>
#include <optional>
#include <sstream>

namespace gpucheck {

using Counter = std::optional<int64_t>;
struct Host {
  Counter available, in, out;
};
inline Host ReadHost(std::istream &mem, std::istream &vm) {
  Host result;
  std::string line, key, unit;
  int64_t value;
  while (std::getline(mem, line)) {
    std::istringstream row(line);
    if (row >> key >> value >> unit && key == "MemAvailable:" && unit == "kB" &&
        value >= 0 && value <= std::numeric_limits<int64_t>::max() / 1024)
      result.available = value * 1024;
  }
  while (vm >> key >> value) {
    if (value < 0) continue;
    if (key == "pswpin") result.in = value;
    if (key == "pswpout") result.out = value;
  }
  return result;
}
inline Counter Delta(Counter prev, Counter now) {
  if (!prev || !now || *prev > *now) return {};
  return *now - *prev;
}

}  // namespace gpucheck

#endif  // SRC_RECORDER_HOST_H_
