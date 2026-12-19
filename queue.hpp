#pragma once
#include <condition_variable>
#include <deque>
#include <mutex>
#include <optional>
#include <string>

template <size_t Capacity> class SampleQueue {
  static_assert(Capacity > 0);
  std::mutex mutex;
  std::condition_variable_any ready;
  std::deque<std::string> pending;
  bool closed = false;
  size_t lost = 0;

public:
  void push(std::string line) {
    std::lock_guard lock(mutex);
    if (pending.size() == Capacity) {
      pending.pop_front();
      ++lost;
    }
    pending.push_back(std::move(line));
    ready.notify_one();
  }
  std::optional<std::string> pop(std::stop_token token = {}) {
    std::unique_lock lock(mutex);
    ready.wait(lock, token, [&] { return closed || !pending.empty(); });
    if (pending.empty())
      return {};
    auto line = std::move(pending.front());
    pending.pop_front();
    return line;
  }
  void close() {
    std::lock_guard lock(mutex);
    closed = true;
    ready.notify_all();
  }
  size_t dropped() {
    std::lock_guard lock(mutex);
    return lost;
  }
};
