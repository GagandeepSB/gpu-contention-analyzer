#include "queue.hpp"
#include <thread>
int main() {
  SampleQueue<2> q;
  q.push("old");
  q.push("middle");
  q.push("new");
  q.close();
  if (q.dropped() != 1 || q.pop() != "middle" || q.pop() != "new" || q.pop())
    return 1;
  SampleQueue<4096> concurrent;
  int n = 0;
  std::jthread reader([&](std::stop_token token) {
    while (auto line = concurrent.pop(token)) {
      if (*line != std::to_string(n))
        return;
      ++n;
    }
  });
  for (int i = 0; i < 4096; ++i)
    concurrent.push(std::to_string(i));
  concurrent.close();
  reader.join();
  if (n != 4096 || concurrent.dropped())
    return 2;
  SampleQueue<1> empty;
  std::jthread blocked([&](std::stop_token token) { empty.pop(token); });
  blocked.request_stop();
  blocked.join();
  return 0;
}
