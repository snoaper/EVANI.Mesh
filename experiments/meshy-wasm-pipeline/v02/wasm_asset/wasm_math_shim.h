/* FIX(compile): meshopt 0.7.0's stripped include_wasm32/math.h only defines sqrtf/fabsf, but its newer C++ files
   (opacitymap, quantization, partition, ...) also call the functions below. Map them to clang builtins.
   floor/ceil/sqrt become wasm instructions; the rest are only reached by code the decoder never uses,
   which the linker drops. */
#pragma once
#define floorf(f) __builtin_floorf(f)
#define ceilf(f) __builtin_ceilf(f)
#define log2f(f) __builtin_log2f(f)
#define frexpf(f, e) __builtin_frexpf(f, e)
#define ldexpf(f, e) __builtin_ldexpf(f, e)
#define cosf(f) __builtin_cosf(f)
#define floor(f) __builtin_floor(f)
#define ceil(f) __builtin_ceil(f)
#define sqrt(f) __builtin_sqrt(f)
#define ldexp(f, e) __builtin_ldexp(f, e)
#define sin(f) __builtin_sin(f)
#define cos(f) __builtin_cos(f)
#define acos(f) __builtin_acos(f)
