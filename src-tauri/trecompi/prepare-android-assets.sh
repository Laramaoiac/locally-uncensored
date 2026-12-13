#!/usr/bin/env bash
# Trecompi Studio: gera o que o APK precisa e o repositório não guarda.
#
#   jniLibs/arm64-v8a/libpbdump.so        pbdump.cpp compilado com o NDK
#   jniLibs/arm64-v8a/libproot.so         proot do Termux (opcional)
#   jniLibs/arm64-v8a/libproot-loader.so
#   jniLibs/arm64-v8a/libtalloc.so
#   jniLibs/arm64-v8a/libandroid-shmem.so (se o proot pedir)
#   assets/rootfs/trecompi.zst.NN         Debian ARM64 (tar | zstd) fatiado
#   assets/rootfs/trecompi.version
#
# Tudo isso é ignorado pelo git (app/.gitignore). Sem rootfs nem proot o APK
# funciona como chat e o pbdump nativo; o Linux embarcado fica "não pronto".
#
# Uso:
#   src-tauri/trecompi/prepare-android-assets.sh [--pbdump-src DIR] [--no-pbdump]
#       [--proot-from PREFIX | --from-apk APK] [--rootfs debian-trecompi.tar.zst]
#       [--chunk-mb N] [--clean]
#
#   --pbdump-src DIR   checkout do pbdump.cpp; sem ele, clona
#                      https://github.com/Laramaoiac/pbdump.cpp
#   --proot-from DIR   prefixo do Termux com `pkg install proot`
#                      (normalmente $PREFIX = /data/data/com.termux/files/usr);
#                      precisa de patchelf (`pkg install patchelf`)
#   --from-apk APK     reaproveita o proot e o rootfs de um APK do Trecompi
#                      já montado (--rootfs, se dado, vale no lugar do rootfs)
#   --rootfs FILE      tar.zst do Debian ARM64 (usr/bin/env na raiz ou dentro
#                      de uma única pasta; janela zstd de até 128 MiB)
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
FROM_APK=""
ROOTFS=""
CHUNK_MB=64
PROOT_LIBS=(libproot.so libproot-loader.so libtalloc.so libandroid-shmem.so)
# Bibliotecas que o próprio Android tem; qualquer outra precisa vir no APK.
SYSTEM_LIBS='libc\.so|libdl\.so|libm\.so|liblog\.so'
# Limite padrão do zstd-jni (windowLog 27), que o app usa para descomprimir.
MAX_WINDOW=$((128 << 20))

die() { echo "prepare-android-assets: $*" >&2; exit 1; }
log() { echo "==> $*"; }

while (($#)); do
  case "$1" in
    --pbdump-src) PBDUMP_SRC=${2:?}; shift 2 ;;
    --no-pbdump) BUILD_PBDUMP=0; shift ;;
    --proot-from) PROOT_FROM=${2:?}; shift 2 ;;
    --from-apk) FROM_APK=${2:?}; shift 2 ;;
    --rootfs) ROOTFS=${2:?}; shift 2 ;;
    --chunk-mb) CHUNK_MB=${2:?}; shift 2 ;;
    --clean)
      rm -f "$JNI"/libpbdump.so "${PROOT_LIBS[@]/#/$JNI/}"
      rm -rf "$ASSETS"
      log "limpo"
      exit 0 ;;
    -h|--help) sed -n '2,34p' "$0"; exit 0 ;;
    *) die "opção desconhecida: $1" ;;
  esac
done
if ! [[ "$CHUNK_MB" =~ ^[0-9]+$ ]] || ((CHUNK_MB == 0)); then
  die "--chunk-mb precisa ser um inteiro positivo"
fi
[[ -z "$PROOT_FROM" || -z "$FROM_APK" ]] || die "use --proot-from ou --from-apk, não os dois"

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
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# ── APK pronto ──────────────────────────────────────────────────────────────
if [[ -n "$FROM_APK" ]]; then
  [[ -f "$FROM_APK" ]] || die "não encontrado: $FROM_APK"
  command -v unzip >/dev/null || die "unzip não encontrado"
  log "lendo $(basename "$FROM_APK")"
  mapfile -t apk_entries < <(unzip -Z1 "$FROM_APK" |
    grep -E "^lib/$ABI/"'lib(proot|proot-loader|talloc|android-shmem)\.so$|^assets/rootfs/trecompi\.zst\.[0-9]{2}$' || true)
  ((${#apk_entries[@]})) && unzip -q -o "$FROM_APK" "${apk_entries[@]}" -d "$WORK/apk"
  if [[ -f "$WORK/apk/lib/$ABI/libproot.so" ]]; then
    PROOT_FROM="$WORK/apk/lib/$ABI"
  else
    log "o APK não tem proot"
  fi
  mapfile -t apk_chunks < <(find "$WORK/apk/assets/rootfs" -name 'trecompi.zst.[0-9][0-9]' 2>/dev/null | sort)
  if ((${#apk_chunks[@]})) && [[ -z "$ROOTFS" ]]; then
    cat "${apk_chunks[@]}" > "$WORK/rootfs.tar.zst"
    rm -f "${apk_chunks[@]}"
    ROOTFS="$WORK/rootfs.tar.zst"
  elif ((${#apk_chunks[@]} == 0)); then
    log "o APK não tem rootfs"
  fi
fi

# ── pbdump ──────────────────────────────────────────────────────────────────
if ((BUILD_PBDUMP)); then
  NDK=$(find_ndk) || die "NDK não encontrado (defina ANDROID_NDK_HOME ou ANDROID_HOME)"
  command -v cmake >/dev/null || die "cmake não encontrado"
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
# nome. RUNPATH $ORIGIN no proot acha as libs ao lado dele mesmo sem o
# LD_LIBRARY_PATH=nativeLibraryDir que o app também passa; as libs não
# carregam nada por conta própria e ficam sem RUNPATH.
# --page-size: se o patchelf criar um segmento, ele fica alinhado a 16 KB.
if [[ -n "$PROOT_FROM" ]]; then
  command -v patchelf >/dev/null || die "patchelf não encontrado (pkg install patchelf)"
  rm -f "${PROOT_LIBS[@]/#/$JNI/}"
  if [[ -n "$FROM_APK" ]]; then
    for f in "${PROOT_LIBS[@]}"; do
      [[ -f "$PROOT_FROM/$f" ]] && cp "$PROOT_FROM/$f" "$JNI/$f"
    done
    [[ -f "$JNI/libproot-loader.so" ]] || die "o APK tem libproot.so mas não libproot-loader.so"
    origin="$(basename "$FROM_APK")"
  else
    for f in bin/proot libexec/proot/loader lib/libtalloc.so.2; do
      [[ -f "$PROOT_FROM/$f" ]] || die "faltando: $PROOT_FROM/$f (pkg install proot)"
    done
    cp -L "$PROOT_FROM/bin/proot" "$JNI/libproot.so"
    cp -L "$PROOT_FROM/libexec/proot/loader" "$JNI/libproot-loader.so"
    cp -L "$PROOT_FROM/lib/libtalloc.so.2" "$JNI/libtalloc.so"
    if patchelf --print-needed "$JNI/libproot.so" | grep -qx 'libandroid-shmem\.so'; then
      [[ -f "$PROOT_FROM/lib/libandroid-shmem.so" ]] ||
        die "faltando: $PROOT_FROM/lib/libandroid-shmem.so (pkg install libandroid-shmem)"
      cp -L "$PROOT_FROM/lib/libandroid-shmem.so" "$JNI/libandroid-shmem.so"
    fi
    origin="$PROOT_FROM"
  fi
  patchelf --page-size 16384 --replace-needed libtalloc.so.2 libtalloc.so "$JNI/libproot.so"
  patchelf --page-size 16384 --set-rpath "\$ORIGIN" "$JNI/libproot.so"
  for f in libtalloc.so libandroid-shmem.so; do
    [[ -f "$JNI/$f" ]] && patchelf --page-size 16384 --remove-rpath "$JNI/$f"
  done
  if [[ -f "$JNI/libtalloc.so" && "$(patchelf --print-soname "$JNI/libtalloc.so")" != libtalloc.so ]]; then
    patchelf --page-size 16384 --set-soname libtalloc.so "$JNI/libtalloc.so"
  fi
  # Cada dependência tem de existir no Android ou vir junto no APK.
  copied="libproot-loader.so"
  for f in libproot.so libtalloc.so libandroid-shmem.so; do
    [[ -f "$JNI/$f" ]] || continue
    chmod 755 "$JNI/$f"
    copied+=" $f"
    while read -r dep; do
      [[ -z "$dep" || "$dep" =~ ^($SYSTEM_LIBS)$ ]] && continue
      [[ "$dep" != "$f" && " ${PROOT_LIBS[*]} " == *" $dep "* && -f "$JNI/$dep" ]] && continue
      die "$f depende de $dep, que não existe no Android nem foi copiado"
    done < <(patchelf --print-needed "$JNI/$f")
  done
  [[ "$(patchelf --print-rpath "$JNI/libproot.so")" == "\$ORIGIN" ]] || die "libproot.so ficou sem RUNPATH \$ORIGIN"
  chmod 755 "$JNI/libproot-loader.so"
  log "proot copiado de $origin: $copied (RUNPATH \$ORIGIN)"
fi

# ── rootfs ──────────────────────────────────────────────────────────────────
if [[ -n "$ROOTFS" ]]; then
  [[ -f "$ROOTFS" ]] || die "não encontrado: $ROOTFS"
  command -v zstd >/dev/null || die "zstd não encontrado"
  log "conferindo $(basename "$ROOTFS")"
  # Uma janela maior que a do zstd-jni falha só no aparelho, no fim da cópia.
  window=$(zstd -lv "$ROOTFS" 2>/dev/null | sed -n 's/^Window Size:.*(\([0-9]*\) B)$/\1/p' | sort -n | tail -1)
  if [[ -n "$window" ]] && ((window > MAX_WINDOW)); then
    die "janela zstd de $((window >> 20)) MiB: o app aceita até 128 MiB (recomprima com --long=27 ou sem --long)"
  fi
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
