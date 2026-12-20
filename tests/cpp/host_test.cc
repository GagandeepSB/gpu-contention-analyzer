#include "src/recorder/host.h"

#include <sstream>
int main() {
  std::istringstream mem("MemTotal: 500 kB\nMemAvailable: 32 kB\n"),
      vm("pswpin 123\npswpout 43\n");
  auto first = gpucheck::ReadHost(mem, vm);
  std::istringstream missing(""), reset("pswpin 2\npswpout 45\n");
  auto second = gpucheck::ReadHost(missing, reset);
  std::istringstream noisy(
      "OtherMemAvailable: 42 kB\nMemAvailable: 8 MB\n"
      "MemAvailable: -1 kB\n  MemAvailable: 0 kB\nMemAvailable: 123 kB\n");
  std::istringstream reversed("pswpout 0\nother 41\npswpin 5\npswpout 7\n");
  const auto zero = gpucheck::ReadHost(noisy, reversed);
  return !(zero.available == 0 && zero.out == 0 && zero.in == 5 &&
           first.available == 32768 && !second.available &&
           !gpucheck::Delta(first.in, second.in) &&
           gpucheck::Delta(first.out, second.out) == 2);
}
