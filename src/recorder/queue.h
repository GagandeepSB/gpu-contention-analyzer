#ifndef SRC_RECORDER_QUEUE_H_
#define SRC_RECORDER_QUEUE_H_

#include <condition_variable>
#include <cstddef>
#include <deque>
#include <mutex>
#include <optional>
#include <stop_token>
#include <string>
#include <utility>

namespace gpucheck {

template <std::size_t Capacity>
class SampleQueue {
  static_assert(Capacity > 0);

 public:
  void Push(std::string line) {
    std::lock_guard lock(mutex_);
    if (pending_.size() == Capacity) {
      pending_.pop_front();
      ++lost_;
    }
    pending_.push_back(std::move(line));
    ready_.notify_one();
  }
  std::optional<std::string> Pop(std::stop_token token = {}) {
    std::unique_lock lock(mutex_);
    ready_.wait(lock, token, [&] { return closed_ || !pending_.empty(); });
    if (pending_.empty()) return {};
    auto line = std::move(pending_.front());
    pending_.pop_front();
    return line;
  }
  void Close() {
    std::lock_guard lock(mutex_);
    closed_ = true;
    ready_.notify_all();
  }
  std::size_t Dropped() {
    std::lock_guard lock(mutex_);
    return lost_;
  }

 private:
  std::mutex mutex_;
  std::condition_variable_any ready_;
  std::deque<std::string> pending_;
  bool closed_ = false;
  std::size_t lost_ = 0;
};

}  // namespace gpucheck

#endif  // SRC_RECORDER_QUEUE_H_
