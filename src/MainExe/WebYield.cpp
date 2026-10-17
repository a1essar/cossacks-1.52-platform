#ifdef __EMSCRIPTEN__

#include <emscripten.h>
#include <emscripten/atomic.h>
#include <emscripten/threading.h>
#include <stdint.h>

// One waiter: the engine thread. The browser thread only stores and notifies.
// emscripten_futex_wake from the browser thread asserts if the main runtime
// thread is the waiter, so this uses the raw atomic wait/notify pair.
static uint32_t cos_gate;

EMSCRIPTEN_KEEPALIVE
extern "C" void cos_yield_wake(void) {
    emscripten_atomic_store_u32(&cos_gate, 1);
    emscripten_atomic_notify(&cos_gate, EMSCRIPTEN_NOTIFY_ALL_WAITERS);
}

static void cos_wait_ms(int delay_ms, int count_frame) {
    if (delay_ms < 0) delay_ms = 0;
    emscripten_atomic_store_u32(&cos_gate, 0);
    MAIN_THREAD_ASYNC_EM_ASM({
        var hidden = (typeof document !== 'undefined' && document.hidden);
        if ($1 && !hidden && typeof window !== 'undefined' && window.__cosCountFrame) window.__cosCountFrame();
        var delay = $0;
        setTimeout(function () {
            if (Module._cos_yield_wake) Module._cos_yield_wake();
        }, delay);
    }, delay_ms, count_frame);
    while (emscripten_atomic_load_u32(&cos_gate) == 0) {
        emscripten_atomic_wait_u32(&cos_gate, 0, ATOMICS_WAIT_DURATION_INFINITE);
    }
    emscripten_current_thread_process_queued_calls();
}

extern "C" void cos_sleep_ms(int ms) {
    cos_wait_ms(ms, 0);
}

#endif
