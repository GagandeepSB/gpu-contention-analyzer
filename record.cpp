#include "record.hpp"
#include "gpu.hpp"
#include "host.hpp"
#include "queue.hpp"
#include <atomic>
#include <charconv>
#include <chrono>
#include <csignal>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <json-c/json.h>
#include <memory>
#include <thread>
namespace fs = std::filesystem;
using namespace std;
namespace {
volatile sig_atomic_t stopped = 0;
volatile sig_atomic_t marked = 0;
void mark(int) { marked = 1; }
void interrupt(int) { stopped = 1; }
struct Object {
  unique_ptr<json_object, decltype(&json_object_put)> obj{
      json_object_new_object(), json_object_put};
  void put(const char *k, json_object *v) {
    json_object_object_add(obj.get(), k, v);
  }
  void number(const char *k, int64_t n) { put(k, json_object_new_int64(n)); }
  void str(const char *k, const char *s) {
    put(k, s ? json_object_new_string(s) : nullptr);
  }
  const char *dump() {
    return json_object_to_json_string_ext(obj.get(), JSON_C_TO_STRING_PLAIN);
  }
};
int positive(string_view s) {
  int n = 0;
  auto [ptr, ec] = from_chars(s.begin(), s.end(), n);
  if (ec != errc{} || ptr != s.end() || n <= 0)
    throw invalid_argument("expected positive integer");
  return n;
}
} // namespace
int record(int argc, char **argv) try {
  fs::path root;
  int max_bytes = 256 * 1024 * 1024;
  int seconds = 10, threshold = 512;
  string backend;
  for (int i = 2; i < argc; i += 2) {
    if (i + 1 >= argc)
      throw invalid_argument("missing option value");
    string_view key = argv[i];
    auto value = argv[i + 1];
    if (key == "--max-bytes")
      max_bytes = positive(value);
    else if (key == "--out")
      root = value;
    else if (key == "--duration")
      seconds = positive(value);
    else if (key == "--threshold-mib")
      threshold = positive(value);
    else if (key == "--backend")
      backend = value;
    else
      throw invalid_argument("unknown option");
  }
  bool fake = backend == "fake";
  if ((!fake && backend != "nvml") || root.empty() || threshold >= 768 ||
      seconds > 86400)
    throw invalid_argument(
        "require --backend fake|nvml --out NEW_DIR, duration "
        "1..86400, threshold 1..767 MiB");
  signal(SIGINT, interrupt);
  signal(SIGUSR1, mark);
  if (!fs::create_directories(root))
    throw runtime_error("output already exists");
  Gpu gpu(!fake);
  string prefix = fake ? "synthetic-" : "";
  int64_t seq = 0, skipped = 0, host_at = 0;
  Host previous;
  bool full = false;
  SampleQueue<4096> queue;
  atomic<bool> failed = false;
  int64_t written = 0;
  int64_t bytes = 0;
  auto start = chrono::steady_clock::now();
  auto manifest = [&](bool incomplete) {
    Object m;
    m.number("v", 1);
    m.str("gpu_model", *gpu.name ? gpu.name : nullptr);
    m.str("driver", *gpu.driver ? gpu.driver : nullptr);
    m.str("gpu_error", fake || gpu.error.empty() ? nullptr : gpu.error.c_str());
    m.number("samples", fake ? seq : written);
    m.number("dropped", queue.dropped());
    m.number("skipped", skipped);
    m.str("stop", failed            ? "write failure"
                  : queue.dropped() ? "queue overflow"
                  : full            ? "disk limit"
                  : stopped         ? "signal"
                  : incomplete      ? "unfinished"
                                    : "duration");
    m.number("threshold_mib", threshold);
    m.str("clock", "CLOCK_MONOTONIC");
    m.number("origin_ns", fake ? 0
                               : chrono::duration_cast<chrono::nanoseconds>(
                                     start.time_since_epoch())
                                     .count());
    m.put("simulated", json_object_new_boolean(fake));
    m.put("incomplete", json_object_new_boolean(incomplete));
    ofstream out;
    out.exceptions(ios::badbit | ios::failbit);
    out.open(root / "manifest.tmp");
    out << m.dump() << '\n';
    out.close();
    fs::rename(root / "manifest.tmp", root / (prefix + "manifest.json"));
  };
  manifest(true);
  ofstream events;
  events.exceptions(ios::badbit | ios::failbit);
  events.open(root / (prefix + "events.jsonl"));
  jthread writer;
  if (!fake)
    writer = jthread([&](stop_token token) {
      try {
        while (auto line = queue.pop(token)) {
          events << *line << endl;
          ++written;
        }
      } catch (...) {
        failed = true;
      }
    });
  int64_t deadline = 0;
  auto elapsed = [&]() -> int64_t {
    return fake ? deadline
                : chrono::duration_cast<chrono::nanoseconds>(
                      chrono::steady_clock::now() - start)
                      .count();
  };
  auto limit = seconds * 1000000000LL;
  while (deadline < limit && !stopped && !failed && !queue.dropped()) {
    if (!fake)
      this_thread::sleep_until(start + chrono::nanoseconds(deadline));
    auto t = elapsed();
    if (t >= limit || stopped)
      break;
    Object e;
    e.number("v", 1);
    if (marked) {
      marked = 0;
      e.put("marker", json_object_new_boolean(true));
    }
    e.number("seq", seq);
    e.number("t_ns", t);
    e.str("kind", "sample");
    e.str("source", fake ? "fake" : "nvml");
    if (fake) {
      e.number("free_bytes", (seq < 11 ? 500 : 900) * 1048576LL);
      e.str("error", nullptr);
    } else {
      if (t >= host_at) {
        ifstream info("/proc/meminfo"), vm("/proc/vmstat");
        auto now = host(info, vm);
        auto field = [&](const char *k, Counter n) {
          e.put(k, n ? json_object_new_int64(*n) : nullptr);
        };
        field("available_bytes", now.available);
        auto in = delta(previous.in, now.in),
             out = delta(previous.out, now.out);
        field("swap_in_pages", in);
        field("swap_out_pages", out);
        e.str("host_error", !now.available || !now.in || !now.out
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
      e.put("gpu_busy_pct", ur ? nullptr : json_object_new_int64(busy.gpu));
      e.put("memory_busy_pct",
            ur ? nullptr : json_object_new_int64(busy.memory));
      e.str("utilization_error", ur == -1 ? "unavailable"
                                 : ur     ? gpu.message(ur)
                                          : nullptr);
      int tr = gpu.error.empty() && gpu.temperature
                   ? gpu.temperature(gpu.device, 0, &temp)
                   : -1;
      e.put("temperature_c", tr ? nullptr : json_object_new_int64(temp));
      e.str("temperature_error", tr == -1 ? "unavailable"
                                 : tr     ? gpu.message(tr)
                                          : nullptr);
      Gpu::Memory mem{};
      unsigned mw = 0;
      int rc = gpu.error.empty() ? gpu.memory(gpu.device, &mem) : -1;
      e.str("error", rc == -1 ? gpu.error.c_str()
                     : rc     ? gpu.message(rc)
                              : nullptr);
      e.put("free_bytes", rc ? nullptr : json_object_new_uint64(mem.free));
      e.put("total_bytes", rc ? nullptr : json_object_new_uint64(mem.total));
      e.put("used_bytes", rc ? nullptr : json_object_new_uint64(mem.used));
      int pr = gpu.error.empty() && gpu.power ? gpu.power(gpu.device, &mw) : -1;
      e.put("power_mw", pr ? nullptr : json_object_new_int64(mw));
      e.str("power_error", pr == -1 ? "unavailable"
                           : pr     ? gpu.message(pr)
                                    : nullptr);
    }
    e.number("end_ns", elapsed());
    string line = e.dump();
    if (bytes + static_cast<int64_t>(line.size()) + 1 > max_bytes) {
      full = true;
      break;
    }
    bytes += line.size() + 1;
    if (fake)
      events << line << endl;
    else
      queue.push(std::move(line));
    ++seq;
    auto next = next_deadline(elapsed());
    skipped += (min<int64_t>(limit, next) - deadline) / period - 1;
    deadline = next;
  }
  queue.close();
  if (writer.joinable())
    writer.join();
  if (failed) {
    manifest(true);
    throw runtime_error("event write failed");
  }
  events.close();
  manifest(full || stopped || !seq || queue.dropped());
  if (queue.dropped())
    throw runtime_error("queue overflow");
  if (full)
    throw runtime_error("disk limit");
  cout << root << ' ' << seq << " samples\n";
  return stopped ? 130 : seq ? 0 : 1;
} catch (const exception &e) {
  cerr << "record: " << e.what() << '\n';
  return 1;
}
