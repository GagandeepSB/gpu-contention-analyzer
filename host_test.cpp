#include "host.hpp"
#include <sstream>
int main() {
  std::istringstream mem("MemTotal: 500 kB\nMemAvailable: 32 kB\n"),
      vm("pswpin 123\npswpout 43\n");
  auto first = host(mem, vm);
  std::istringstream missing(""), reset("pswpin 2\npswpout 45\n");
  auto second = host(missing, reset);
  return !(first.available == 32768 && !second.available &&
           !delta(first.in, second.in) && delta(first.out, second.out) == 2);
}
