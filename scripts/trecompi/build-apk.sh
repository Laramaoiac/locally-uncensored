#!/usr/bin/env bash
# Trecompi Studio: monta o rootfs Debian ARM64, os binários nativos e o APK.
#
# Substitui a célula de build dos notebooks do Colab. Uso (no Colab, depois da
# célula que instala JDK 17, Node 20, Android SDK/NDK, Rust, zstd, patchelf e
# qemu-user-static):
#
#   export TRECOMPI_STORE_PASS=...    # senha da keystore (use os Secrets do Colab)
#   bash scripts/trecompi/build-apk.sh
#
# Variáveis (todas opcionais menos a senha, quando há keystore):
#   DRIVE_BASE            pasta do Drive (padrão /content/drive/MyDrive/trecompi)
#   TRECOMPI_KEYSTORE     keystore (padrão $DRIVE_BASE/trecompi-release.jks)
#   TRECOMPI_KEY_ALIAS    alias (padrão trecompi)
#   TRECOMPI_STORE_PASS   senha da keystore; TRECOMPI_KEY_PASS = a mesma se vazio
#   TRECOMPI_BASE_ROOTFS  tar.zst do Debian base (padrão $DRIVE_BASE/rootfs/debian-trecompi.tar.zst;
#                         sem ele, baixa o Debian trixie arm64 oficial)
#   TRECOMPI_REPOS        lista de repositórios da bancada (separados por espaço)
#   GITHUB_TOKEN          para clonar do GitHub os repositórios privados que não
#                         estiverem em $DRIVE_BASE/repos/<nome>.tar.zst
#   WORK_DIR              área temporária (padrão /tmp/trecompi_pack)
#
# Diferenças em relação ao notebook antigo (cada uma é um bug que ele tinha):
#   * o rootfs recebe openssh-client, ca-certificates, curl, git e um Java: sem
#     /usr/bin/ssh e ssh-keygen o modo Pago (túnel do Colab) não funciona, e
#     sem Java o apktool.jar e o uber-apk-signer.jar não rodam;
#   * o venv leva keyrings.alt: o app define PYTHON_KEYRING_BACKEND=
#     keyrings.alt.file.PlaintextKeyring, e sem o pacote o login do Colab cai;
#   * assets/rootfs/trecompi.version é gravado com o hash do rootfs, para o
#     celular reextrair o Debian quando ele muda (o versionCode é fixo);
#   * repositório que falta gera aviso, em vez de sumir em silêncio;
#   * o pbdump vem de github.com/Laramaoiac/pbdump.cpp (commit fixo), compilado
#     com o NDK; o build para se a libpbdump.so não sair;
#   * a senha da keystore vem de variável de ambiente, não do código;
#   * no fim, o script confere que o rootfs e as .so estão completos.
set -euo pipefail

say() { printf '\n=== %s ===\n' "$*"; }
warn() { printf '[AVISO] %s\n' "$*" >&2; }
die() { printf '[ERRO] %s\n' "$*" >&2; exit 1; }

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DRIVE_BASE="${DRIVE_BASE:-/content/drive/MyDrive/trecompi}"
WORK_DIR="${WORK_DIR:-/tmp/trecompi_pack}"
ROOTFS_STAGE="$WORK_DIR/rootfs_stage"
ANDROID_HOME="${ANDROID_HOME:-/opt/android-sdk}"
NDK_HOME="${NDK_HOME:-$ANDROID_HOME/ndk/26.3.11579264}"
ASSETS_ROOTFS="$APP_DIR/src-tauri/gen/android/app/src/main/assets/rootfs"
JNILIBS_ARM64="$APP_DIR/src-tauri/gen/android/app/src/main/jniLibs/arm64-v8a"
TERMUX_REPO="https://packages-cf.termux.dev/apt/termux-main"
PBDUMP_REPO="${TRECOMPI_PBDUMP_REPO:-https://github.com/Laramaoiac/pbdump.cpp.git}"
# Commit fixo: um push no pbdump.cpp não muda o APK sem ninguém ver.
PBDUMP_REF="${TRECOMPI_PBDUMP_REF:-e207c84fe0b7c998a91b950bafadb38cc60873f4}"
KEYSTORE="${TRECOMPI_KEYSTORE:-$DRIVE_BASE/trecompi-release.jks}"
KEY_ALIAS="${TRECOMPI_KEY_ALIAS:-trecompi}"
BASE_ROOTFS="${TRECOMPI_BASE_ROOTFS:-$DRIVE_BASE/rootfs/debian-trecompi.tar.zst}"
REPOS=(${TRECOMPI_REPOS:-PortBridge claude-skills GhidraMCP bancada-workbench-apk antigravity-workbench-backup IPA-Decrypt ipadecrypt fairplay-decrypt FairPlayed unfair carutil ipa-metadata AnacondaDecompiler blutter hermes-dec})
# Pacotes do Debian que o app usa de fato (colab_power.rs, proot_bridge.rs).
APT_PACKAGES=(ca-certificates curl git openssh-client default-jre-headless unzip zstd file procps)

command -v qemu-aarch64-static >/dev/null || die "falta qemu-user-static"
command -v zstd >/dev/null || die "falta zstd"
command -v patchelf >/dev/null || die "falta patchelf"

rm -rf "$WORK_DIR"
mkdir -p "$ROOTFS_STAGE" "$ASSETS_ROOTFS" "$JNILIBS_ARM64"

say "[1/7] Base Debian ARM64"
if [ -f "$BASE_ROOTFS" ]; then
  echo "usando $BASE_ROOTFS"
  tar -I "zstd -T0" -xf "$BASE_ROOTFS" -C "$ROOTFS_STAGE"
else
  echo "sem $BASE_ROOTFS: baixando o Debian trixie arm64 oficial"
  curl -fsSL "https://raw.githubusercontent.com/debuerreotype/docker-debian-artifacts/dist-arm64v8/trixie/oci/blobs/rootfs.tar.gz" \
    -o "$WORK_DIR/debian-arm64.tar.gz"
  tar -xzf "$WORK_DIR/debian-arm64.tar.gz" -C "$ROOTFS_STAGE"
fi

say "[2/7] Pacotes do Debian + Python 3.12 + google-colab-cli (ARM64 via proot + qemu)"
# proot -q roda cada binário ARM64 pelo qemu sem binfmt_misc nem privilégios:
# o Colab não deixa registrar binfmt, por isso um chroot comum não serve aqui.
command -v proot >/dev/null || { apt-get install -y -qq proot >/dev/null || die "falta proot no host"; }
rm -f "$ROOTFS_STAGE/etc/resolv.conf"
printf 'nameserver 8.8.8.8\nnameserver 1.1.1.1\n' > "$ROOTFS_STAGE/etc/resolv.conf"
proot -q "$(command -v qemu-aarch64-static)" -0 -r "$ROOTFS_STAGE" -b /dev -b /proc -b /sys -w /root \
  /usr/bin/env -i HOME=/root PATH=/root/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin \
  DEBIAN_FRONTEND=noninteractive /bin/bash -euo pipefail -c "
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends ${APT_PACKAGES[*]}
  curl -LsSf https://astral.sh/uv/install.sh | sh
  rm -rf /opt/venv
  uv venv --python 3.12 /opt/venv
  uv pip install --python /opt/venv/bin/python google-colab-cli keyrings.alt pillow
  mkdir -p /root/.local/bin /usr/local/bin
  ln -sf /opt/venv/bin/colab /root/.local/bin/colab
  ln -sf /opt/venv/bin/colab /usr/local/bin/colab
  apt-get clean
  rm -rf /var/lib/apt/lists/* /root/.cache
"

say "[3/7] Repositórios da bancada e ferramentas"
mkdir -p "$ROOTFS_STAGE/opt/workbench/scripts" "$ROOTFS_STAGE/opt/workbench/bin" "$ROOTFS_STAGE/opt/tools" "$ROOTFS_STAGE/opt/bin"
missing=()
for repo in "${REPOS[@]}"; do
  zst="$DRIVE_BASE/repos/${repo}.tar.zst"
  dest="$ROOTFS_STAGE/opt/workbench/${repo}"
  if [ -f "$zst" ]; then
    tar -I "zstd -T0" -xf "$zst" -C "$ROOTFS_STAGE/opt/workbench/"
  elif git clone -q --depth 1 "https://${GITHUB_TOKEN:+x-access-token:${GITHUB_TOKEN}@}github.com/Laramaoiac/${repo}.git" "$dest" 2>/dev/null; then
    echo " -> $repo (GitHub)"
  else
    missing+=("$repo")
    continue
  fi
  rm -rf "$dest/.git" "$dest/tests" "$dest/test" "$dest/docs"
done
[ ${#missing[@]} -eq 0 ] || warn "repositórios que NÃO entraram no rootfs: ${missing[*]} (sem tar.zst no Drive e sem acesso no GitHub; repositórios privados pedem GITHUB_TOKEN)"

curl -fsSL -o "$ROOTFS_STAGE/opt/tools/apktool.jar" \
  "https://github.com/iBotPeaches/Apktool/releases/download/v2.9.3/apktool_2.9.3.jar"
curl -fsSL -o "$ROOTFS_STAGE/opt/tools/uber-apk-signer.jar" \
  "https://github.com/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar"
cat > "$ROOTFS_STAGE/opt/tools/apktool" <<'EOS'
#!/bin/sh
exec java -jar /opt/tools/apktool.jar "$@"
EOS
cat > "$ROOTFS_STAGE/opt/tools/uber-apk-signer" <<'EOS'
#!/bin/sh
exec java -jar /opt/tools/uber-apk-signer.jar "$@"
EOS
# Renderizador do pbdump (GIFs, sprite sheets, mapas das fases), com Pillow do venv.
curl -fsSL -o "$ROOTFS_STAGE/opt/tools/pbrender.py" \
  "https://raw.githubusercontent.com/Laramaoiac/pbdump.cpp/${PBDUMP_REF}/tools/pbrender.py" \
  || warn "não consegui baixar o pbrender.py"
chmod +x "$ROOTFS_STAGE/opt/tools/apktool" "$ROOTFS_STAGE/opt/tools/uber-apk-signer"

say "[4/7] Conferindo o rootfs"
for f in usr/bin/env bin/sh bin/bash usr/bin/ssh usr/bin/ssh-keygen usr/bin/java opt/venv/bin/python opt/venv/bin/colab root/.local/bin/colab; do
  [ -e "$ROOTFS_STAGE/$f" ] || [ -L "$ROOTFS_STAGE/$f" ] || die "rootfs incompleto: falta /$f"
done
ls "$ROOTFS_STAGE"/opt/venv/lib/python3.12/site-packages/keyrings/alt >/dev/null 2>&1 || die "rootfs incompleto: falta keyrings.alt no venv"

say "[5/7] Compactando o rootfs (zstd -12 --long=27)"
rm -f "$ASSETS_ROOTFS/"trecompi.zst.* "$ASSETS_ROOTFS/trecompi.version"
tar --numeric-owner -C "$ROOTFS_STAGE" -cf - . \
  | zstd -12 --long=27 -T0 - \
  | split -b 500M -d -a 2 - "$ASSETS_ROOTFS/trecompi.zst."
# A versão é o hash dos blocos: muda sempre que o rootfs muda, e o RootfsService
# reextrai no celular. Sem este arquivo ele cairia no versionCode, que é fixo.
cat "$ASSETS_ROOTFS"/trecompi.zst.* | sha256sum | cut -c1-16 > "$ASSETS_ROOTFS/trecompi.version"
echo "rootfs $(cat "$ASSETS_ROOTFS/trecompi.version"), $(du -sm "$ASSETS_ROOTFS" | cut -f1) MB"

say "[6/7] Binários nativos (proot, loader, talloc, android-shmem, pbdump)"
curl -fsSL "$TERMUX_REPO/dists/stable/main/binary-aarch64/Packages" -o "$WORK_DIR/Packages"
termux_deb() {
  python3 - "$WORK_DIR/Packages" "$1" <<'EOP'
import re, sys
text = open(sys.argv[1]).read()
for block in text.split("\n\n"):
    if re.search(rf"^Package: {re.escape(sys.argv[2])}$", block, re.M):
        print(re.search(r"^Filename: (\S+)", block, re.M).group(1))
        break
else:
    sys.exit(f"pacote {sys.argv[2]} não está no repositório do Termux")
EOP
}
fetch_termux() {
  local name="$1" out="$WORK_DIR/$1"
  curl -fsSL "$TERMUX_REPO/$(termux_deb "$name")" -o "$out.deb"
  dpkg-deb -x "$out.deb" "$out"
}
fetch_termux proot
fetch_termux libtalloc
fetch_termux libandroid-shmem
cp "$WORK_DIR/proot/data/data/com.termux/files/usr/bin/proot" "$JNILIBS_ARM64/libproot.so"
loader="$(find "$WORK_DIR/proot" -name loader -type f | head -n1)"
[ -n "$loader" ] || die "o pacote proot do Termux veio sem o loader"
cp "$loader" "$JNILIBS_ARM64/libproot-loader.so"
cp "$(find "$WORK_DIR/libtalloc" -name 'libtalloc.so*' -type f | head -n1)" "$JNILIBS_ARM64/libtalloc.so"
cp "$(find "$WORK_DIR/libandroid-shmem" -name 'libandroid-shmem.so*' -type f | head -n1)" "$JNILIBS_ARM64/libandroid-shmem.so"
patchelf --replace-needed libtalloc.so.2 libtalloc.so "$JNILIBS_ARM64/libproot.so"
patchelf --set-rpath '$ORIGIN' "$JNILIBS_ARM64/libproot.so"

# pbdump: extrator de .cci/.ccn/.ipa do Clickteam (github.com/Laramaoiac/pbdump.cpp),
# compilado com o NDK como executável PIE e empacotado como libpbdump.so.
rm -f "$JNILIBS_ARM64/libpbdump.so"
if [ -f "$APP_DIR/native/pbdump.cpp" ]; then
  "$NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang++" \
    -O3 -fPIE -pie -static-libstdc++ "$APP_DIR/native/pbdump.cpp" -o "$JNILIBS_ARM64/libpbdump.so"
else
  command -v cmake >/dev/null || die "falta cmake no host (para o pbdump)"
  rm -rf "$WORK_DIR/pbdump"
  git init -q "$WORK_DIR/pbdump"
  git -C "$WORK_DIR/pbdump" fetch -q --depth 1 "$PBDUMP_REPO" "$PBDUMP_REF" || die "não consegui baixar $PBDUMP_REPO ($PBDUMP_REF)"
  git -C "$WORK_DIR/pbdump" checkout -q FETCH_HEAD
  cmake -S "$WORK_DIR/pbdump" -B "$WORK_DIR/pbdump/build-android" \
    -DCMAKE_TOOLCHAIN_FILE="$NDK_HOME/build/cmake/android.toolchain.cmake" \
    -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-28 -DANDROID_STL=c++_static \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF >/dev/null
  cmake --build "$WORK_DIR/pbdump/build-android" --target pbdump -j"$(nproc)" >/dev/null \
    || die "falha ao compilar o pbdump para Android"
  cp "$WORK_DIR/pbdump/build-android/pbdump" "$JNILIBS_ARM64/libpbdump.so"
fi
[ -f "$JNILIBS_ARM64/libpbdump.so" ] || die "o pbdump não foi gerado"
chmod +x "$JNILIBS_ARM64/"*.so
for need in libtalloc.so libandroid-shmem.so; do
  if readelf -d "$JNILIBS_ARM64/libproot.so" | grep -q "NEEDED.*\[$need\]"; then
    [ -f "$JNILIBS_ARM64/$need" ] || die "libproot.so precisa de $need, que não está em jniLibs"
  fi
done
readelf -d "$JNILIBS_ARM64/libproot.so" | grep -E "NEEDED|RUNPATH"

say "[7/7] Build do APK"
cd "$APP_DIR"
[ -d node_modules ] || npm ci --silent
if [ -f "$KEYSTORE" ]; then
  [ -n "${TRECOMPI_STORE_PASS:-}" ] || die "defina TRECOMPI_STORE_PASS (senha de $KEYSTORE); no Colab, use Secrets"
  props="$WORK_DIR/keystore.properties"
  umask 077
  printf 'storeFile=%s\nstorePassword=%s\nkeyAlias=%s\nkeyPassword=%s\n' \
    "$KEYSTORE" "$TRECOMPI_STORE_PASS" "$KEY_ALIAS" "${TRECOMPI_KEY_PASS:-$TRECOMPI_STORE_PASS}" > "$props"
  export LU_ANDROID_KEY_PROPERTIES="$props"
else
  warn "sem keystore em $KEYSTORE: o APK de release sai sem assinatura"
fi

gradle="src-tauri/gen/android/app/build.gradle.kts"
grep -q "checkReleaseBuilds" "$gradle" || sed -i "0,/android {/s/android {/android {\n    lint {\n        checkReleaseBuilds = false\n        abortOnError = false\n    }/" "$gradle"

npx tauri android build --apk --target aarch64 > "$WORK_DIR/tauri_apk_build.log" 2>&1 || {
  tail -n 60 "$WORK_DIR/tauri_apk_build.log"
  die "falha no build (log completo em $WORK_DIR/tauri_apk_build.log)"
}
rm -f "${LU_ANDROID_KEY_PROPERTIES:-/nonexistent}"

apk="$(find src-tauri/gen/android/app/build/outputs/apk -name '*.apk' | sort | tail -n1)"
[ -n "$apk" ] || die "o build terminou sem APK"
for entry in lib/arm64-v8a/libproot.so lib/arm64-v8a/libpbdump.so lib/arm64-v8a/libproot-loader.so lib/arm64-v8a/libtalloc.so assets/rootfs/trecompi.version assets/rootfs/trecompi.zst.00; do
  unzip -l "$apk" "$entry" >/dev/null || die "o APK saiu sem $entry"
done
mkdir -p "$DRIVE_BASE/outputs"
cp "$apk" "$DRIVE_BASE/outputs/trecompi-studio.apk"
ls -lh "$DRIVE_BASE/outputs/trecompi-studio.apk"
say "PRONTO: $DRIVE_BASE/outputs/trecompi-studio.apk (rootfs $(cat "$ASSETS_ROOTFS/trecompi.version"))"
