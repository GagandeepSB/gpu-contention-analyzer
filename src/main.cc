#include <unistd.h>

#include <filesystem>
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
  const std::string_view command = argc > 1 ? argv[1] : "";
  if (argc == 2 && command == "--version") {
    std::cout << "gpucheck 0.1.0-dev (trace v1)\n";
    return 0;
  }
  if ((argc == 3 && (command == "report" || command == "watch")) ||
      (argc == 2 && command == "processes")) {
    auto script = std::filesystem::canonical("/proc/self/exe").parent_path() /
                  "gpucheck-report.py";
    if (command == "processes") {
      execl(PYTHON, PYTHON, "-I", script.c_str(), "--compute-snapshot", "local",
            nullptr);
    } else if (command == "watch") {
      execl(PYTHON, PYTHON, "-I", script.c_str(), "watch", argv[2], nullptr);
    } else {
      execl(PYTHON, PYTHON, "-I", script.c_str(), argv[2], nullptr);
    }
    perror("report");
    return 1;
  }
  if (argc == 2 && std::string_view(argv[1]) == "doctor") {
    Doctor();
    return 0;
  }
  std::cerr
      << "Usage: gpucheck doctor | record --backend fake|nvml --duration "
         "SECONDS --out DIR | report DIR | processes | watch DIR | --version\n";
  return argc == 2 && command == "--help" ? 0 : 2;
}
