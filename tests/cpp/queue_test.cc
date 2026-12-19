#include "src/recorder/queue.h"

#include <thread>
int main() {
  gpucheck::SampleQueue<2> q;
  q.Push("old");
  q.Push("middle");
  q.Push("new");
  q.Close();
  if (q.Dropped() != 1 || q.Pop() != "middle" || q.Pop() != "new" || q.Pop())
    return 1;
  gpucheck::SampleQueue<4096> concurrent;
  int n = 0;
  std::jthread reader([&](std::stop_token token) {
    while (auto line = concurrent.Pop(token)) {
      if (*line != std::to_string(n)) return;
      ++n;
    }
  });
  for (int i = 0; i < 4096; ++i) concurrent.Push(std::to_string(i));
  concurrent.Close();
  reader.join();
  if (n != 4096 || concurrent.Dropped()) return 2;
  gpucheck::SampleQueue<1> empty;
  std::jthread blocked([&](std::stop_token token) { empty.Pop(token); });
  blocked.request_stop();
  blocked.join();
  return 0;
}
