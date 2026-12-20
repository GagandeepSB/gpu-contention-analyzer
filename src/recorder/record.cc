#include "src/recorder/record.h"

#include <json-c/json.h>

#include <algorithm>
#include <atomic>
#include <charconv>
#include <chrono>
#include <csignal>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>

#include "src/recorder/gpu.h"
#include "src/recorder/host.h"
#include "src/recorder/queue.h"

namespace gpucheck {

namespace fs = std::filesystem;

namespace {
volatile sig_atomic_t stopped = 0;
volatile sig_atomic_t marked = 0;
void Mark(int) { marked = 1; }
void Interrupt(int) { stopped = 1; }
struct Object {
  std::unique_ptr<json_object, decltype(&json_object_put)> obj{
      json_object_new_object(), json_object_put};
  void Put(const char *k, json_object *v) {
    json_object_object_add(obj.get(), k, v);
  }
  void Number(const char *k, int64_t n) { Put(k, json_object_new_int64(n)); }
  void Str(const char *k, const char *s) {
    Put(k, s ? json_object_new_string(s) : nullptr);
  }
  const char *Dump() {
    return json_object_to_json_string_ext(obj.get(), JSON_C_TO_STRING_PLAIN);
  }
};
int Positive(std::string_view s) {
  int n = 0;
  auto [ptr, ec] = std::from_chars(s.begin(), s.end(), n);
  if (ec != std::errc{} || ptr != s.end() || n <= 0)
    throw std::invalid_argument("expected positive integer");
  return n;
}

struct RecordingOptions {
  fs::path root;
  int max_bytes;
  int seconds;
  int threshold;
  bool fake;
};

RecordingOptions ParseOptions(int argc, char **argv) {
  fs::path root;
  int max_bytes = 256 * 1024 * 1024;
  int seconds = 10, threshold = 512;
  std::string backend;
  for (int i = 2; i < argc; i += 2) {
    if (i + 1 >= argc) throw std::invalid_argument("missing option value");
    std::string_view key = argv[i];
    auto value = argv[i + 1];
    if (key == "--max-bytes")
      max_bytes = Positive(value);
    else if (key == "--out")
      root = value;
    else if (key == "--duration")
      seconds = Positive(value);
    else if (key == "--threshold-mib")
      threshold = Positive(value);
    else if (key == "--backend")
      backend = value;
    else
      throw std::invalid_argument("unknown option");
  }
  bool fake = backend == "fake";
  if ((!fake && backend != "nvml") || root.empty() || threshold >= 768 ||
      seconds > 86400)
    throw std::invalid_argument(
        "require --backend fake|nvml --out NEW_DIR, duration "
        "1..86400, threshold 1..767 MiB");
  return {root, max_bytes, seconds, threshold, fake};
}
}  // namespace

int Record(int argc, char **argv) try {
  const auto [root, max_bytes, seconds, threshold, fake] =
      ParseOptions(argc, argv);
  signal(SIGINT, Interrupt);
  signal(SIGUSR1, Mark);
  if (!fs::create_directories(root))
    throw std::runtime_error("output already exists");
  Gpu gpu(!fake);
  std::string prefix = fake ? "synthetic-" : "";
  int64_t seq = 0, skipped = 0, host_at = 0;
  Host previous;
  bool full = false;
  SampleQueue<4096> queue;
  std::atomic<bool> failed = false;
  int64_t written = 0;
  int64_t bytes = 0;
  auto start = std::chrono::steady_clock::now();
  auto manifest = [&](bool incomplete) {
    Object m;
    m.Number("v", 1);
    m.Str("gpu_model", *gpu.name ? gpu.name : nullptr);
    m.Str("gpu_uuid", *gpu.uuid ? gpu.uuid : nullptr);
    m.Str("driver", *gpu.driver ? gpu.driver : nullptr);
    m.Str("gpu_error", fake || gpu.error.empty() ? nullptr : gpu.error.c_str());
    m.Number("samples", written);
    m.Number("dropped", queue.Dropped());
    m.Number("skipped", skipped);
    m.Str("stop", failed            ? "write failure"
                  : queue.Dropped() ? "queue overflow"
                  : full            ? "disk limit"
                  : stopped         ? "signal"
                  : incomplete      ? "unfinished"
                                    : "duration");
    m.Number("threshold_mib", threshold);
    m.Str("clock", "CLOCK_MONOTONIC");
    m.Number("origin_ns",
             fake ? 0
                  : std::chrono::duration_cast<std::chrono::nanoseconds>(
                        start.time_since_epoch())
                        .count());
    m.Put("simulated", json_object_new_boolean(fake));
    m.Put("incomplete", json_object_new_boolean(incomplete));
    std::ofstream out;
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.open(root / "manifest.tmp");
    out << m.Dump() << '\n';
    out.close();
    fs::rename(root / "manifest.tmp", root / (prefix + "manifest.json"));
  };
  manifest(true);
  std::ofstream events;
  events.exceptions(std::ios::badbit | std::ios::failbit);
  events.open(root / (prefix + "events.jsonl"));
  auto write_sample = [&](const std::string &line) {
    try {
      events << line << std::endl;
      ++written;
    } catch (const std::ios_base::failure &) {
      failed = true;
    }
  };
  std::jthread writer;
  if (!fake)
    writer = std::jthread([&](std::stop_token token) {
      while (auto line = queue.Pop(token)) {
        write_sample(*line);
        if (failed) break;
      }
    });
  int64_t deadline = 0;
  auto elapsed = [&]() -> int64_t {
    return fake ? deadline
                : std::chrono::duration_cast<std::chrono::nanoseconds>(
                      std::chrono::steady_clock::now() - start)
                      .count();
  };
  auto limit = seconds * 1000000000LL;
  while (deadline < limit && !stopped && !failed && !queue.Dropped()) {
    if (!fake)
      std::this_thread::sleep_until(start + std::chrono::nanoseconds(deadline));
    auto t = elapsed();
    if (t >= limit || stopped) break;
    Object e;
    e.Number("v", 1);
    if (marked) {
      marked = 0;
      e.Put("marker", json_object_new_boolean(true));
    }
    e.Number("seq", seq);
    e.Number("t_ns", t);
    e.Str("kind", "sample");
    e.Str("source", fake ? "fake" : "nvml");
    if (fake) {
      e.Number("free_bytes", (seq < 11 ? 500 : 900) * 1048576LL);
      e.Str("error", nullptr);
    } else {
      if (t >= host_at) {
        std::ifstream info("/proc/meminfo"), vm("/proc/vmstat");
        auto now = ReadHost(info, vm);
        auto field = [&](const char *k, Counter n) {
          e.Put(k, n ? json_object_new_int64(*n) : nullptr);
        };
        field("available_bytes", now.available);
        auto in = Delta(previous.in, now.in),
             out = Delta(previous.out, now.out);
        field("swap_in_pages", in);
        field("swap_out_pages", out);
        e.Str("host_error", !now.available || !now.in || !now.out
                                ? "missing procfs field"
                            : !in || !out ? "baseline or counter reset"
                                          : nullptr);
        previous = now;
        host_at = (t / 1000000000 + 1) * 1000000000;
      }
      Gpu::Utilization busy{};
      unsigned temp = 0;
      int ur = gpu.error.empty() && gpu.utilization
                   ? gpu.utilization(gpu.device, &busy)
                   : -1;
      e.Put("gpu_busy_pct", ur ? nullptr : json_object_new_int64(busy.gpu));
      e.Put("memory_busy_pct",
            ur ? nullptr : json_object_new_int64(busy.memory));
      e.Str("utilization_error", ur == -1 ? "unavailable"
                                 : ur     ? gpu.message(ur)
                                          : nullptr);
      int tr = gpu.error.empty() && gpu.temperature
                   ? gpu.temperature(gpu.device, 0, &temp)
                   : -1;
      e.Put("temperature_c", tr ? nullptr : json_object_new_int64(temp));
      e.Str("temperature_error", tr == -1 ? "unavailable"
                                 : tr     ? gpu.message(tr)
                                          : nullptr);
      Gpu::Memory mem{};
      unsigned mw = 0;
      int rc = gpu.error.empty() ? gpu.memory(gpu.device, &mem) : -1;
      e.Str("error", rc == -1 ? gpu.error.c_str()
                     : rc     ? gpu.message(rc)
                              : nullptr);
      e.Put("free_bytes", rc ? nullptr : json_object_new_uint64(mem.free));
      e.Put("total_bytes", rc ? nullptr : json_object_new_uint64(mem.total));
      e.Put("used_bytes", rc ? nullptr : json_object_new_uint64(mem.used));
      int pr = gpu.error.empty() && gpu.power ? gpu.power(gpu.device, &mw) : -1;
      e.Put("power_mw", pr ? nullptr : json_object_new_int64(mw));
      e.Str("power_error", pr == -1 ? "unavailable"
                           : pr     ? gpu.message(pr)
                                    : nullptr);
    }
    e.Number("end_ns", elapsed());
    std::string line = e.Dump();
    if (bytes + static_cast<int64_t>(line.size()) + 1 > max_bytes) {
      full = true;
      break;
    }
    bytes += line.size() + 1;
    if (fake)
      write_sample(line);
    else
      queue.Push(std::move(line));
    ++seq;
    auto next = NextDeadline(elapsed());
    skipped += (std::min<int64_t>(limit, next) - deadline) / kPeriod - 1;
    deadline = next;
  }
  queue.Close();
  if (writer.joinable()) writer.join();
  try {
    events.close();
  } catch (const std::ios_base::failure &) {
    failed = true;
  }
  if (failed) {
    std::cerr << "event write failed\n";
    manifest(true);
    return 1;
  }
  manifest(full || stopped || !seq || queue.Dropped());
  if (queue.Dropped()) throw std::runtime_error("queue overflow");
  if (full) throw std::runtime_error("disk limit");
  std::cout << root << ' ' << seq << " samples\n";
  return stopped ? 130 : seq ? 0 : 1;
} catch (const std::exception &e) {
  std::cerr << "record: " << e.what() << '\n';
  return 1;
}

}  // namespace gpucheck
