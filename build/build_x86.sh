#!/bin/bash
# Build the x86 plugin-DLL subsystem objects into build/x86obj (linked by build_dmcr.sh):
#   C harness  : cos_cpu/load/shims/bridge/dispatch + the decode-on-demand interpreter
#                (interp + decode_x86 + ops_cache) used to run the NON-baked mission DLLs.
#   C++ glue   : cos_engine (LoadLibrary/GetProcAddress + trampolines) + cos_gameapi_gen (marshalers).
. "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/emenv.sh"
X=$COS_ROOT/x86
OBJ=$COS_ROOT/build/x86obj
mkdir -p "$OBJ"
CF="-O3 -pthread -w -I$X"
fail=0
for c in cos_cpu cos_load cos_shims cos_bridge cos_dispatch interp decode_x86 ops_cache cos_interp_compat; do
  emcc $CF -c "$X/$c.c" -o "$OBJ/$c.o" || { echo "CC FAIL $c"; fail=1; }
done
for c in cos_engine cos_gameapi_gen; do
  em++ $CF -c "$X/$c.cpp" -o "$OBJ/$c.o" || { echo "CXX FAIL $c"; fail=1; }
done
echo "x86 subsystem build $([ $fail = 0 ] && echo OK || echo HAD-FAILURES)"

# Nation AI objects are linked into dmcr.wasm. They must be compiled with the same
# -pthread memory model as the engine or calls back into Gscanf/RBlockRead fault.
for o in "$OBJ"/AI_*.o; do
  [ -e "$o" ] || continue
  base=$(basename "$o" .o)
  nnn=${base##*_}
  folder=${base%_recomp_*}
  src="$COS_ROOT/x86/dll/$folder/recomp_src/recomp_$nnn.c"
  [ -f "$src" ] || { echo "CC FAIL missing $src"; fail=1; continue; }
  emcc $CF -I"$COS_ROOT/x86/dll/$folder/recomp_src" -c "$src" -o "$o" || { echo "CC FAIL $base"; fail=1; }
done
echo "x86 AI objects $([ $fail = 0 ] && echo OK || echo HAD-FAILURES)"
