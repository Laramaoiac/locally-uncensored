#!/usr/bin/env bash
# UEViewer (umodel) no Linux, em qualquer arquitetura: o projeto só prevê
# x86. As instruções SSE viram NEON pelo sse2neon, e a Oodle é aberta em tempo
# de execução.
#   compilar.sh PASTA_DO_CODIGO SSE2NEON.h CAMINHO_DA_OODLE
set -euo pipefail
porte=$(cd "$(dirname "$0")" && pwd)
src=$1 neon=$2 oodle=$3
mkdir -p "$src/libs/oodle/include" "$src/obj"
cp "$porte/oodle2.h" "$src/libs/oodle/include/"
opts=
if [[ $(uname -m) != x86_64 ]]; then
  mkdir -p "$src/libs/neon"
  cp "$neon" "$src/libs/neon/sse2neon.h"
  for h in xmmintrin emmintrin; do echo '#include "sse2neon.h"' >"$src/libs/neon/$h.h"; done
  # No ARM o char não tem sinal por padrão, e o código conta com o do x86.
  opts='-fsigned-char -I$R/libs/neon'
fi
cd "$src"
python3 -I - "$opts" "$oodle" <<'PY'
import re, sys
opts, oodle = sys.argv[1:]
s = open("common.project", encoding="utf-8").read()
s, n = re.subn(r"(OPTIONS\s*=\s*)-msse2\b", lambda m: m[1] + (opts or "-msse2"), s)
s, k = re.subn(r"^!include \$R/libs/oodle/oodle\.project", lambda m:
               'DEFINES += HAS_OODLE\nLIBINCLUDES += $R/libs/oodle/include', s, flags=re.M)
if n != 1 or k != 1:
    sys.exit("o common.project do UEViewer mudou: não achei o -msse2 ou a Oodle")
open("common.project", "w", encoding="utf-8").write(s)
# A biblioteca de texturas (nvtt) recusa uma CPU que não conhece.
for arq, de, para in (
    ("libs/nvtt/nvcore/poshlib/posh.h", "#if defined ARM || defined __arm__", "#if defined ARM || defined __aarch64__ || defined __arm__"),
    # O pthread_mutex_t do ARM64 tem 48 bytes, não 40.
    ("Core/Parallel.h", "enum { MutexSize = 40 };", "enum { MutexSize = 48 };"),
    ("libs/nvtt/nvcore/nvcore.h", "#elif defined POSH_CPU_PPC\n", "#elif defined POSH_CPU_STRONGARM\n#\tdefine NV_CPU_ARM 1\n#elif defined POSH_CPU_PPC\n"),
):
    t = open(arq, encoding="latin-1").read()
    if de not in t:
        sys.exit(f"{arq} do UEViewer mudou")
    open(arq, "w", encoding="latin-1").write(t.replace(de, para, 1))
h = "libs/oodle/include/oodle2.h"
t = open(h, encoding="utf-8").read()
open(h, "w", encoding="utf-8").write(f'#define OODLE_CAMINHO "{oodle}"\n' + t)
PY
printf '#define GIT_REVISION %s\n' "$(git rev-list --count HEAD 2>/dev/null || echo 0)" >UmodelTool/Version.h
perl Unreal/Shaders/make.pl
perl Tools/genmake UmodelTool/umodel.project TARGET=linux EXE_NAME=umodel >obj/umodel-linux.mak
make -j"$(nproc)" -f obj/umodel-linux.mak
