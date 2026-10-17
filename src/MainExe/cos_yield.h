#pragma once
#ifdef __EMSCRIPTEN__
#ifdef __cplusplus
extern "C" {
#endif
void cos_sleep_ms(int ms);
void cos_frame_yield(void);
#ifdef __cplusplus
}
#endif
#endif
