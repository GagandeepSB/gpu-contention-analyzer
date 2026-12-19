#pragma once
#include <cstdlib>
#include <dlfcn.h>
#include <string>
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
  char name[128]{}, driver[128]{};
  unsigned count = 0;
  template <class T> T load(const char *symbol) {
    return reinterpret_cast<T>(dlsym(lib, symbol));
  }
  Gpu([[maybe_unused]] bool enabled) {
#ifdef NVML
    if (!enabled)
      return;
    lib = dlopen("libnvidia-ml.so.1", RTLD_NOW);
    if (!lib) {
      error = "library unavailable";
      return;
    }
    auto init = load<int (*)()>("nvmlInit_v2");
    shutdown = load<decltype(shutdown)>("nvmlShutdown");
    message = load<decltype(message)>("nvmlErrorString");
    auto devices = load<int (*)(unsigned *)>("nvmlDeviceGetCount_v2");
    auto handle =
        load<int (*)(unsigned, Device *)>("nvmlDeviceGetHandleByIndex_v2");
    auto model = load<int (*)(Device, char *, unsigned)>("nvmlDeviceGetName");
    auto version =
        load<int (*)(char *, unsigned)>("nvmlSystemGetDriverVersion");
    memory = load<decltype(memory)>("nvmlDeviceGetMemoryInfo");
    power = load<decltype(power)>("nvmlDeviceGetPowerUsage");
    utilization = load<decltype(utilization)>("nvmlDeviceGetUtilizationRates");
    temperature = load<decltype(temperature)>("nvmlDeviceGetTemperature");
    if (!init || !shutdown || !devices || !handle || !memory || !message) {
      error = "missing driver symbols";
      return;
    }
    int rc = init();
    initialized = !rc;
    if (!rc)
      rc = devices(&count);
    if (!rc && !count) {
      error = "no visible GPUs";
      return;
    }
    if (!rc) {
      if (const char *uuid = std::getenv("GPUCHECK_GPU_UUID")) {
        auto by_uuid =
            load<int (*)(const char *, Device *)>("nvmlDeviceGetHandleByUUID");
        if (!by_uuid || !*uuid) {
          error = "UUID selection unavailable or empty";
          return;
        }
        rc = by_uuid(uuid, &device);
      } else {
        rc = handle(0, &device);
      }
    }
    if (rc) {
      error = message(rc);
      return;
    }
    error.clear();
    if (model && model(device, name, sizeof name))
      name[0] = 0;
    if (version && version(driver, sizeof driver))
      driver[0] = 0;
#endif
  }
  Gpu(const Gpu &) = delete;
  ~Gpu() {
    if (initialized)
      shutdown();
    if (lib)
      dlclose(lib);
  }
};
