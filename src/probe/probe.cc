#include <poll.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>

#include "presentation-time.h"
#include "xdg-shell.h"

namespace {
wl_compositor *compositor;
wl_shm *shm;
xdg_wm_base *shell;
wp_presentation *presentation;
wl_surface *surface;
bool running = true, ready = false;
unsigned outstanding = 0;
unsigned clock_id = ~0u, seq = 0;
long long Now() {
  timespec t{};
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1000000000LL + t.tv_nsec;
}
void Global(void *, wl_registry *r, unsigned id, const char *name, unsigned) {
#define BIND(type, var)     \
  if (!strcmp(name, #type)) \
  var = static_cast<type *>(wl_registry_bind(r, id, &type##_interface, 1))
  BIND(wl_compositor, compositor);
  BIND(wl_shm, shm);
  BIND(xdg_wm_base, shell);
  BIND(wp_presentation, presentation);
  if (!strcmp(name, "wl_output"))
    wl_registry_bind(r, id, &wl_output_interface, 1);
}
using Feedback = struct wp_presentation_feedback;
struct Ticket {
  unsigned id;
  unsigned output = 0;
};
void Finish(void *d, Feedback *f, long long ns, unsigned refresh) {
  auto *t = static_cast<Ticket *>(d);
  printf(
      "{\"id\":%u,\"present_ns\":%lld,\"refresh_ns\":%u,\"output\":%u,"
      "\"received_ns\":%lld}\n",
      t->id, ns, refresh, t->output, Now());
  wp_presentation_feedback_destroy(f);
  delete t;
  --outstanding;
}
const wp_presentation_feedback_listener kFeedback = {
    [](void *d, Feedback *, wl_output *o) {
      static_cast<Ticket *>(d)->output =
          wl_proxy_get_id(reinterpret_cast<wl_proxy *>(o));
    },
    [](void *d, Feedback *f, unsigned hi, unsigned lo, unsigned ns,
       unsigned refresh_period, unsigned, unsigned, unsigned) {
      Finish(d, f,
             ((static_cast<long long>(hi) << 32) | lo) * 1000000000LL + ns,
             refresh_period);
    },
    [](void *d, Feedback *f) { Finish(d, f, 0, 0); }};
constexpr int kWidth = 256, kHeight = 96, kBytes = kWidth * kHeight * 4;
struct Buffer {
  wl_buffer *b;
  unsigned *p;
  bool busy = false;
};
Buffer buffers[3];
void Draw() {
  if (!ready) return;
  for (auto &b : buffers) {
    if (b.busy) continue;
    b.busy = true;
    ready = false;
    std::fill_n(b.p, kWidth * kHeight, 0x122238u);
    for (int y = 12; y < kHeight - 12; y++)
      std::fill_n(b.p + y * kWidth + (seq * 2) % (kWidth - 12), 12, 0x65edc6u);
    wl_surface_attach(surface, b.b, 0, 0);
    wl_surface_damage(surface, 0, 0, kWidth, kHeight);
    static const wl_callback_listener pace = {
        [](void *, wl_callback *c, unsigned) {
          wl_callback_destroy(c);
          ready = true;
        }};
    wl_callback_add_listener(wl_surface_frame(surface), &pace, nullptr);
    ++outstanding;
    wp_presentation_feedback_add_listener(
        wp_presentation_feedback(presentation, surface), &kFeedback,
        new Ticket{seq});
    auto t = Now();
    wl_surface_commit(surface);
    printf("{\"id\":%u,\"commit_ns\":%lld}\n", seq++, t);
    return;
  }
}
}  // namespace
int main(int argc, char **argv) {
  int seconds = argc == 2 ? atoi(argv[1]) : 0;
  if (seconds < 1 || seconds > 86400) return 2;
  setlinebuf(stdout);
  auto *d = wl_display_connect(nullptr);
  if (!d) {
    fprintf(stderr,
            "Wayland unavailable. Use gpucheck record for telemetry only.\n");
    return 3;
  }
  auto *r = wl_display_get_registry(d);
  const wl_registry_listener registry = {
      Global, [](void *, wl_registry *, unsigned) {}};
  wl_registry_add_listener(r, &registry, nullptr);
  if (wl_display_roundtrip(d) < 0 || !shm || !shell || !presentation ||
      !compositor) {
    fprintf(stderr,
            "required Wayland protocols unavailable. Use gpucheck "
            "record for telemetry only.\n");
    return 3;
  }
  const xdg_wm_base_listener ping = {
      [](void *, xdg_wm_base *s, unsigned n) { xdg_wm_base_pong(s, n); }};
  xdg_wm_base_add_listener(shell, &ping, nullptr);
  const wp_presentation_listener clock = {
      [](void *, wp_presentation *, unsigned id) { clock_id = id; }};
  wp_presentation_add_listener(presentation, &clock, nullptr);
  if (wl_display_roundtrip(d) < 0 || clock_id != CLOCK_MONOTONIC) {
    fprintf(stderr,
            "unsupported presentation clock. Use gpucheck record for "
            "telemetry only.\n");
    return 3;
  }
  surface = wl_compositor_create_surface(compositor);
  auto *x = xdg_wm_base_get_xdg_surface(shell, surface);
  auto *top = xdg_surface_get_toplevel(x);
  xdg_toplevel_set_title(top, "GPUCheck · Presentation probe");
  xdg_toplevel_set_app_id(top, "gpucheck");
  xdg_toplevel_set_min_size(top, kWidth, kHeight);
  xdg_toplevel_set_max_size(top, kWidth, kHeight);
  const xdg_toplevel_listener controls = {
      [](void *, xdg_toplevel *, int, int, wl_array *) {},
      [](void *, xdg_toplevel *) { running = false; }};
  xdg_toplevel_add_listener(top, &controls, nullptr);
  const xdg_surface_listener configure = {
      [](void *, xdg_surface *s, unsigned serial) {
        xdg_surface_ack_configure(s, serial);
        if (!seq) ready = true;
      }};
  xdg_surface_add_listener(x, &configure, nullptr);
  const wl_buffer_listener release = {
      [](void *d, wl_buffer *) { static_cast<Buffer *>(d)->busy = false; }};
  for (auto &b : buffers) {
    int fd = memfd_create("gpucheck", MFD_CLOEXEC);
    if (fd < 0 || ftruncate(fd, kBytes)) return 4;
    b.p = static_cast<unsigned *>(
        mmap(nullptr, kBytes, PROT_WRITE, MAP_SHARED, fd, 0));
    if (b.p == MAP_FAILED) return 4;
    auto *pool = wl_shm_create_pool(shm, fd, kBytes);
    b.b = wl_shm_pool_create_buffer(pool, 0, kWidth, kHeight, kWidth * 4,
                                    WL_SHM_FORMAT_XRGB8888);
    wl_buffer_add_listener(b.b, &release, &b);
    wl_shm_pool_destroy(pool);
    close(fd);
  }
  wl_surface_commit(surface);
  auto end = Now() + seconds * 1000000000LL;
  pollfd p{wl_display_get_fd(d), POLLIN, 0};
  while (running && (Now() < end || (outstanding && Now() < end + 250000000))) {
    if (Now() < end) Draw();
    if (wl_display_flush(d) < 0) return 5;
    int status = poll(&p, 1, 50);
    if (status < 0 || (status && wl_display_dispatch(d) < 0)) return 5;
  }
  wl_display_disconnect(d);
  return running && seq ? 0 : 6;
}
