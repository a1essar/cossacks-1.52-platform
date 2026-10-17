#ifdef __EMSCRIPTEN__

#include <emscripten.h>

// Browser main thread, ASYNCIFY, no pthreads. emscripten_sleep yields the stack
// back to the page. The atomic wait/notify pair needs -pthread and, on this
// thread, nobody is left to wake it.
extern "C" void cos_sleep_ms(int ms) {
    if (ms < 0) ms = 0;
    emscripten_sleep(ms);
}

#endif
