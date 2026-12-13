#!/usr/bin/env bash
# Trecompi Studio: gera o que o APK precisa e o repositório não guarda.
#
#   jniLibs/arm64-v8a/libpbdump.so        pbdump.cpp compilado com o NDK
#   jniLibs/arm64-v8a/libproot.so         proot do Termux (opcional)
#   jniLibs/arm64-v8a/libproot-loader.so
#   jniLibs/arm64-v8a/libtalloc.so
#   assets/rootfs/trecompi.zst.NN         Debian ARM64 (tar | zstd) fatiado
#   assets/rootfs/trecompi.version
#
# Tudo isso é ignorado pelo git (app/.gitignore). Sem rootfs nem proot o APK
# funciona como chat e o pbdump nativo; o Linux embarcado fica "não pronto".
#
# Uso:
#   src-tauri/trecompi/prepare-android-assets.sh [--pbdump-src DIR] [--no-pbdump]
#       [--proot-from PREFIX] [--rootfs debian-trecompi.tar.zst]
#       [--chunk-mb N] [--clean]
#
#   --pbdump-src DIR   checkout do pbdump.cpp; sem ele, clona
#                      https://github.com/Laramaoiac/pbdump.cpp
#   --proot-from DIR   prefixo do Termux com `pkg install proot`
#                      (normalmente $PREFIX = /data/data/com.termux/files/usr);
#                      precisa de patchelf (`pkg install patchelf`)
#   --rootfs FILE      tar.zst do Debian ARM64 (usr/bin/env na raiz ou dentro
#                      de uma única pasta)
#   --chunk-mb N       tamanho dos blocos (padrão 64)
#   --clean            apaga o que este script gerou e sai
#
# NDK: $ANDROID_NDK_HOME, $NDK_HOME ou o mais novo em $ANDROID_HOME/ndk.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
MAIN="$ROOT/gen/android/app/src/main"
JNI="$MAIN/jniLibs/arm64-v8a"
ASSETS="$MAIN/assets/rootfs"
ABI=arm64-v8a
API=26 # minSdk do app

PBDUMP_SRC=""
BUILD_PBDUMP=1
PROOT_FROM=""
ROOTFS=""
CHUNK_MB=64

die() { echo "prepare-android-assets: $*" >&2; exit 1; }
log() { echo "==> $*"; }

while (($#)); do
  case "$1" in
    --pbdump-src) PBDUMP_SRC=${2:?}; shift 2 ;;
    --no-pbdump) BUILD_PBDUMP=0; shift ;;
    --proot-from) PROOT_FROM=${2:?}; shift 2 ;;
    --rootfs) ROOTFS=${2:?}; shift 2 ;;
    --chunk-mb) CHUNK_MB=${2:?}; shift 2 ;;
    --clean)
      rm -f "$JNI"/libpbdump.so "$JNI"/libproot.so "$JNI"/libproot-loader.so "$JNI"/libtalloc.so
      rm -rf "$ASSETS"
      log "limpo"
      exit 0 ;;
    -h|--help) sed -n '2,32p' "$0"; exit 0 ;;
    *) die "opção desconhecida: $1" ;;
  esac
done
if ! [[ "$CHUNK_MB" =~ ^[0-9]+$ ]] || ((CHUNK_MB == 0)); then
  die "--chunk-mb precisa ser um inteiro positivo"
fi

find_ndk() {
  local cand
  for cand in "${ANDROID_NDK_HOME:-}" "${NDK_HOME:-}"; do
    [[ -n "$cand" && -f "$cand/build/cmake/android.toolchain.cmake" ]] && { echo "$cand"; return; }
  done
  local sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
  [[ -n "$sdk" && -d "$sdk/ndk" ]] || return 1
  cand=$(find "$sdk/ndk" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -1)
  [[ -n "$cand" && -f "$cand/build/cmake/android.toolchain.cmake" ]] && echo "$cand"
}

# Em alguns NDKs llvm-strip é um link para llvm-objcopy.
llvm_tool() {
  find "$NDK/toolchains/llvm/prebuilt" -maxdepth 3 -name "$1" \( -type f -o -type l \) 2>/dev/null | head -1
}

mkdir -p "$JNI"

# ── pbdump ──────────────────────────────────────────────────────────────────
if ((BUILD_PBDUMP)); then
  NDK=$(find_ndk) || die "NDK não encontrado (defina ANDROID_NDK_HOME ou ANDROID_HOME)"
  command -v cmake >/dev/null || die "cmake não encontrado"
  WORK=$(mktemp -d)
  trap 'rm -rf "$WORK"' EXIT
  if [[ -z "$PBDUMP_SRC" ]]; then
    log "clonando pbdump.cpp"
    GIT_TERMINAL_PROMPT=0 git clone --quiet --depth 1 https://github.com/Laramaoiac/pbdump.cpp.git "$WORK/src"
    PBDUMP_SRC="$WORK/src"
  fi
  [[ -f "$PBDUMP_SRC/CMakeLists.txt" ]] || die "$PBDUMP_SRC não é um checkout do pbdump.cpp"
  generator=()
  command -v ninja >/dev/null && generator=(-G Ninja)
  log "compilando pbdump ($ABI, android-$API, NDK $(basename "$NDK"))"
  cmake -S "$PBDUMP_SRC" -B "$WORK/build" "${generator[@]}" \
    -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
    -DANDROID_ABI=$ABI -DANDROID_PLATFORM=android-$API -DANDROID_STL=c++_static \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF >/dev/null
  cmake --build "$WORK/build" --target pbdump -j "$(nproc 2>/dev/null || echo 4)" >/dev/null
  strip_bin=$(llvm_tool llvm-strip)
  [[ -n "$strip_bin" ]] || die "llvm-strip não encontrado no NDK"
  "$strip_bin" -o "$JNI/libpbdump.so" "$WORK/build/pbdump"
  chmod 755 "$JNI/libpbdump.so"
  log "libpbdump.so: $(du -h "$JNI/libpbdump.so" | cut -f1)"
fi

# ── proot ───────────────────────────────────────────────────────────────────
# O Android só extrai para nativeLibraryDir arquivos lib*.so, então o
# libtalloc.so.2 do Termux vira libtalloc.so e o proot passa a pedir esse
# nome, sem RUNPATH (o app passa LD_LIBRARY_PATH=nativeLibraryDir).
if [[ -n "$PROOT_FROM" ]]; then
  command -v patchelf >/dev/null || die "patchelf não encontrado (pkg install patchelf)"
  src_bin="$PROOT_FROM/bin/proot"
  src_loader="$PROOT_FROM/libexec/proot/loader"
  src_talloc="$PROOT_FROM/lib/libtalloc.so.2"
  for f in "$src_bin" "$src_loader" "$src_talloc"; do
    [[ -f "$f" ]] || die "faltando: $f (pkg install proot)"
  done
  cp -L "$src_bin" "$JNI/libproot.so"
  cp -L "$src_loader" "$JNI/libproot-loader.so"
  cp -L "$src_talloc" "$JNI/libtalloc.so"
  patchelf --replace-needed libtalloc.so.2 libtalloc.so "$JNI/libproot.so"
  patchelf --remove-rpath "$JNI/libproot.so"
  patchelf --set-soname libtalloc.so "$JNI/libtalloc.so"
  chmod 755 "$JNI/libproot.so" "$JNI/libproot-loader.so" "$JNI/libtalloc.so"
  # Outra dependência do Termux não existiria no aparelho sem o Termux.
  extra=$(patchelf --print-needed "$JNI/libproot.so" | grep -vxE 'libtalloc\.so|libc\.so|libdl\.so|libm\.so|liblog\.so' || true)
  [[ -z "$extra" ]] || die "libproot.so ainda depende de: $extra"
  log "proot, loader e talloc copiados de $PROOT_FROM"
fi

# ── rootfs ──────────────────────────────────────────────────────────────────
if [[ -n "$ROOTFS" ]]; then
  [[ -f "$ROOTFS" ]] || die "não encontrado: $ROOTFS"
  command -v zstd >/dev/null || die "zstd não encontrado"
  log "conferindo $(basename "$ROOTFS")"
  zstd -tq "$ROOTFS" || die "$ROOTFS não é um zstd íntegro"
  # usr/bin/env na raiz, ou dentro de uma única pasta (o app sobe um nível).
  env_entry=$(zstd -dcq "$ROOTFS" | tar -t 2>/dev/null | grep -m1 -E '^(\./)?([^/]+/)?usr/bin/env$' || true)
  [[ -n "$env_entry" ]] || die "$ROOTFS não tem usr/bin/env: não parece um rootfs Debian"
  log "rootfs ok ($env_entry)"
  rm -rf "$ASSETS"
  mkdir -p "$ASSETS"
  split -b "${CHUNK_MB}M" -d -a 2 "$ROOTFS" "$ASSETS/trecompi.zst."
  n=$(find "$ASSETS" -name 'trecompi.zst.*' | wc -l)
  ((n <= 100)) || die "$n blocos: aumente --chunk-mb (o máximo é .99)"
  # A versão muda com o conteúdo: um APK com outro Debian reextrai.
  sha256sum "$ROOTFS" | cut -c1-16 > "$ASSETS/trecompi.version"
  log "$n blocos de até ${CHUNK_MB} MB, versão $(cat "$ASSETS/trecompi.version")"
fi

log "pronto: $JNI e $ASSETS"
