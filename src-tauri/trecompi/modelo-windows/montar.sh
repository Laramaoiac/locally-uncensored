#!/bin/bash
# montar.sh DESTINO.apk — o APK-modelo dos jogos de Windows: o Winlator deste commit, o remendo (winlator.patch) e a
# casca que abre direto no jogo (casca/). Precisa do JDK 17 e do SDK do Android (com o NDK 24, que o Gradle baixa).
# NATIVO=winlator-app.apk usa as bibliotecas já compiladas deste mesmo commit, sem compilar o C++.
set -euo pipefail
AQUI=$(cd "$(dirname "$0")" && pwd)
DESTINO=$(realpath -m "$1")
FONTE=https://github.com/Laramaoiac/winlator-app
COMMIT=dce5d3f6486ad36981ec0d74e780f99e5a0a4530
T=${TRABALHO:-$(mktemp -d)}
[ -n "${TRABALHO:-}" ] || trap 'rm -rf "$T"' EXIT
mkdir -p "$T" && cd "$T"
[ -d .git ] || git init -q
git fetch -q --depth 1 "$FONTE" "$COMMIT"
git checkout -q -f FETCH_HEAD && git clean -qfd
git apply "$AQUI/winlator.patch"
cp -r "$AQUI/casca/." app/src/main/
OPCOES=()
if [ -n "${NATIVO:-}" ]; then
  unzip -qo "$NATIVO" 'lib/arm64-v8a/*' -x '*/libzstd-jni*' -d .nativo
  cp -n .nativo/lib/arm64-v8a/*.so app/src/main/jniLibs/arm64-v8a/ || true
  OPCOES+=(-PsemNativo)
fi
sh "${GRADLE:-./gradlew}" --no-daemon -q "${OPCOES[@]}" :app:assembleRelease
mkdir -p "$(dirname "$DESTINO")"
cp app/build/outputs/apk/release/app-release.apk "$DESTINO"
ls -la "$DESTINO"
