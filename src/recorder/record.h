#ifndef SRC_RECORDER_RECORD_H_
#define SRC_RECORDER_RECORD_H_

#include <cstdint>

namespace gpucheck {

constexpr int64_t kPeriod = 100000000;
constexpr int64_t NextDeadline(int64_t now) {
  return (now / kPeriod + 1) * kPeriod;
}
static_assert(NextDeadline(0) == kPeriod &&
              NextDeadline(450000000) == 500000000);
int Record(int argc, char **argv);

}  // namespace gpucheck

#endif  // SRC_RECORDER_RECORD_H_
