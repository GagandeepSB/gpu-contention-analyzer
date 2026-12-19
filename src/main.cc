#include <unistd.h>

#include <iostream>
#include <string_view>

#include "src/recorder/record.h"
#ifdef WAYLAND
#include <wayland-client.h>
#endif
#include "src/recorder/gpu.h"
void Doctor() {
  bool display = false;
#ifdef WAYLAND
  if (auto *connection = wl_display_connect(nullptr)) {
    display = true;
    wl_display_disconnect(connection);
  }
#endif
  std::cout << "Wayland: " << (display ? "connected" : "unavailable") << '\n';
  std::cout << "NVML: ";
  gpucheck::Gpu gpu(true);
  if (gpu.error.empty())
    std::cout << gpu.count << " visible GPU(s) " << gpu.name << '\n';
  else
    std::cout << gpu.error << '\n';
}

int main(int argc, char **argv) {
  if (argc > 1 && std::string_view(argv[1]) == "record")
    return gpucheck::Record(argc, argv);
  if (argc == 3 && std::string_view(argv[1]) == "report") {
    execl(PYTHON, PYTHON, "-I", REPORT, argv[2], nullptr);
    perror("report");
    return 1;
  }
  if (argc == 2 && std::string_view(argv[1]) == "doctor") {
    Doctor();
    return 0;
  }
  std::cerr << "Usage: gpucheck doctor | record --backend fake|nvml --duration "
               "SECONDS --out DIR | report DIR\n";
  return 2;
}
