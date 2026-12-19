#include "gpu.hpp"
#include <cstdlib>
extern "C" {
int nvmlInit_v2() { return 0; }
int nvmlShutdown() { return 0; }
const char *nvmlErrorString(int code) {
  return code == 4 ? "permission denied" : "GPU lost";
}
int nvmlDeviceGetCount_v2(unsigned *n) {
  *n = 1;
  return 0;
}
int nvmlDeviceGetHandleByIndex_v2(unsigned, Gpu::Device *) {
  return getenv("DENIED") ? 4 : 0;
}
int nvmlDeviceGetHandleByUUID(const char *uuid, Gpu::Device *) {
  return std::string(uuid) == "GPU-test" ? 0 : 4;
}
int nvmlDeviceGetMemoryInfo(Gpu::Device, Gpu::Memory *) { return 15; }
}
