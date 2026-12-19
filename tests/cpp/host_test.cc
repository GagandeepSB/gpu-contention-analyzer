#include "src/recorder/host.h"

#include <sstream>
int main() {
  std::istringstream mem("MemTotal: 500 kB\nMemAvailable: 32 kB\n"),
      vm("pswpin 123\npswpout 43\n");
  auto first = gpucheck::ReadHost(mem, vm);
  std::istringstream missing(""), reset("pswpin 2\npswpout 45\n");
  auto second = gpucheck::ReadHost(missing, reset);
  return !(first.available == 32768 && !second.available &&
           !gpucheck::Delta(first.in, second.in) &&
           gpucheck::Delta(first.out, second.out) == 2);
}
