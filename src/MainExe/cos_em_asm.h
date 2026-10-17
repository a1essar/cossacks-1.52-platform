#pragma once
// Include after <emscripten.h>. The engine main() runs on a pthread, so DOM
// and Module.canvas live on the browser thread. Plain EM_ASM would run in the
// worker, where document does not exist.
#ifdef __EMSCRIPTEN__
#undef EM_ASM
#undef EM_ASM_INT
#undef EM_ASM_DOUBLE
#undef EM_ASM_PTR
#define EM_ASM(...) MAIN_THREAD_EM_ASM(__VA_ARGS__)
#define EM_ASM_INT(...) MAIN_THREAD_EM_ASM_INT(__VA_ARGS__)
#define EM_ASM_DOUBLE(...) MAIN_THREAD_EM_ASM_DOUBLE(__VA_ARGS__)
#define EM_ASM_PTR(...) MAIN_THREAD_EM_ASM_PTR(__VA_ARGS__)
#endif
