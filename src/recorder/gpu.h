#ifndef SRC_RECORDER_GPU_H_
#define SRC_RECORDER_GPU_H_

#include <dlfcn.h>

#include <cstdlib>
#include <string>

namespace gpucheck {

struct Gpu {
  struct Memory {
    unsigned long long total, free, used;
  };
  using Device = struct nvmlDevice_st *;
  void *lib = nullptr;
  Device device = nullptr;
  int (*shutdown)() = nullptr;
  const char *(*message)(int) = nullptr;
  int (*memory)(Device, Memory *) = nullptr;
  int (*power)(Device, unsigned *) = nullptr;
  struct Utilization {
    unsigned gpu, memory;
  };
  int (*utilization)(Device, Utilization *) = nullptr;
  int (*temperature)(Device, int, unsigned *) = nullptr;
  bool initialized = false;
  std::string error = "disabled";
  char name[128]{}, driver[128]{}, uuid[96]{};
  unsigned count = 0;
  template <class T>
  T Load(const char *symbol) {
    return reinterpret_cast<T>(dlsym(lib, symbol));
  }
  explicit Gpu([[maybe_unused]] bool enabled) {
#ifdef NVML
    if (!enabled) return;
    lib = dlopen("libnvidia-ml.so.1", RTLD_NOW);
    if (!lib) {
      error = "library unavailable";
      return;
    }
    auto init = Load<int (*)()>("nvmlInit_v2");
    shutdown = Load<decltype(shutdown)>("nvmlShutdown");
    message = Load<decltype(message)>("nvmlErrorString");
    auto devices = Load<int (*)(unsigned *)>("nvmlDeviceGetCount_v2");
    auto handle =
        Load<int (*)(unsigned, Device *)>("nvmlDeviceGetHandleByIndex_v2");
    auto model = Load<int (*)(Device, char *, unsigned)>("nvmlDeviceGetName");
    auto version =
        Load<int (*)(char *, unsigned)>("nvmlSystemGetDriverVersion");
    memory = Load<decltype(memory)>("nvmlDeviceGetMemoryInfo");
    power = Load<decltype(power)>("nvmlDeviceGetPowerUsage");
    utilization = Load<decltype(utilization)>("nvmlDeviceGetUtilizationRates");
    temperature = Load<decltype(temperature)>("nvmlDeviceGetTemperature");
    if (!init || !shutdown || !devices || !handle || !memory || !message) {
      error = "missing driver symbols";
      return;
    }
    int rc = init();
    initialized = !rc;
    if (!rc) rc = devices(&count);
    if (!rc && !count) {
      error = "no visible GPUs";
      return;
    }
    const char *requested = std::getenv("GPUCHECK_GPU_UUID");
    if (!rc) {
      if (requested) {
        auto by_uuid =
            Load<int (*)(const char *, Device *)>("nvmlDeviceGetHandleByUUID");
        if (!by_uuid || !*requested) {
          error = "UUID selection unavailable or empty";
          return;
        }
        rc = by_uuid(requested, &device);
      } else {
        if (count != 1) {
          error = "select GPUCHECK_GPU_UUID";
          return;
        }
        rc = handle(0, &device);
      }
    }
    if (rc) {
      error = message(rc);
      return;
    }
    error.clear();
    auto identity =
        Load<int (*)(Device, char *, unsigned)>("nvmlDeviceGetUUID");
    if (identity && identity(device, uuid, sizeof(uuid))) uuid[0] = 0;
    if (!*uuid || (requested && std::string(uuid) != requested)) {
      uuid[0] = 0;
      error = "cannot verify selected GPU UUID";
      return;
    }
    if (model && model(device, name, sizeof name)) name[0] = 0;
    if (version && version(driver, sizeof driver)) driver[0] = 0;
#endif
  }
  Gpu(const Gpu &) = delete;
  Gpu &operator=(const Gpu &) = delete;
  ~Gpu() {
    if (initialized) shutdown();
    if (lib) dlclose(lib);
  }
};

}  // namespace gpucheck

#endif  // SRC_RECORDER_GPU_H_
