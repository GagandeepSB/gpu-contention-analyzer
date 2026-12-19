#pragma once
#include <cstdint>
constexpr int64_t period = 100000000;
constexpr int64_t next_deadline(int64_t now) {
  return (now / period + 1) * period;
}
static_assert(next_deadline(0) == period &&
              next_deadline(450000000) == 500000000);
int record(int argc, char **argv);
