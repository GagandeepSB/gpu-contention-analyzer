#include <cstdio>
#include <cstdlib>

#include "src/recorder/gpu.h"
extern "C" {
int nvmlInit_v2() { return 0; }
int nvmlShutdown() { return 0; }
const char *nvmlErrorString(int code) {
  return code == 4 ? "permission denied" : "GPU lost";
}
int nvmlDeviceGetCount_v2(unsigned *n) {
  *n = getenv("MOCK_NONE") ? 0 : getenv("MOCK_MULTI") ? 2 : 1;
  return 0;
}
int nvmlDeviceGetHandleByIndex_v2(unsigned, gpucheck::Gpu::Device *) {
  return getenv("DENIED") ? 4 : 0;
}
int nvmlDeviceGetHandleByUUID(const char *uuid, gpucheck::Gpu::Device *) {
  return std::string(uuid) == "GPU-test" ? 0 : 4;
}
int nvmlDeviceGetUUID(gpucheck::Gpu::Device, char *uuid, unsigned size) {
  if (getenv("MOCK_NO_ID")) return 4;
  std::snprintf(uuid, size, "%s",
                getenv("MOCK_WRONG_ID") ? "GPU-other" : "GPU-test");
  return 0;
}
#ifndef OMIT_MEMORY
int nvmlDeviceGetMemoryInfo(gpucheck::Gpu::Device, gpucheck::Gpu::Memory *) {
  return 15;
}
#endif
}
