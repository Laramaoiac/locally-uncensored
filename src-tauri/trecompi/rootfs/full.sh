# shellcheck shell=bash
# Bancada completa (build-rootfs-arm64.sh --full). Lido pelo script principal
# dentro do container, depois que a bancada básica e os repositórios já estão
# em /opt/workbench.
#
# Cada etapa roda num subshell próprio: uma falha fica em
# /opt/workbench/STATUS.txt e no log da etapa (/opt/workbench/logs/completo)
# sem derrubar as outras. FULL_STEPS escolhe as etapas (padrão: todas).
#
# As versões seguem o bootstrap_workbench.sh do antigravity-workbench-backup,
# trocando os binários x86-64 por builds ARM64 ou por compilação local.

BENCH=/opt/bench
FULL_STATUS=/opt/workbench/STATUS.txt
FULL_LOGS=/opt/workbench/logs/completo

GHIDRA_TAG=Ghidra_12.2_build
GHIDRA_ZIP=ghidra_12.2_PUBLIC_20261016.zip
GRADLE_FALLBACK=8.14.3
RADARE2_VERSION=6.2.6
JADX_VERSION=1.5.7
CRAFT_ANYTHING_VERSION=0.6.1
TAURI_CLI_VERSION=2.13.0
IL2CPPDUMPER_VERSION=6.7.46
RENPY_VERSION=8.6.2
RENPY_TAG=8.6.2.26112614
ANDROID_CMDLINE_TOOLS=13114758
ANDROID_PLATFORMS="android-35 android-36"
ANDROID_BUILD_TOOLS=35.0.0
# aapt2/zipalign/aidl ARM64: o Google só publica x86-64; este é o build
# estático de lzhiyong/android-sdk-tools, o mesmo que o Termux usa.
SDK_TOOLS_ARM64=35.0.2
NODE_MAJOR=22
DOTNET_CHANNELS="8.0 10.0 11.0"

FULL_ALL_STEPS="apt jdk25 ghidra android-sdk aapt2-arm64 jadx radare2 python packagers
  node npm-rea npm-web npm-asar portbridge
  rust tauri-cli craft-anything cargo-ndk xbuild
  go ipsw
  dotnet il2cppdumper ilspycmd cpp2il undertalemodcli assetripper nebula
  box64 sdl3 n64recomp renpy"

# Repositórios que ficam só como código, e por quê.
SOURCE_ONLY=(
  "Anaconda=Windows/Python 2"
  "AnacondaDecompiler=Windows/Python 2"
  "CTFAK=Windows (.NET Framework)"
  "CTFAK2.0=Windows (net6.0-windows)"
  "SourceExplorer=Windows"
  "Dumper-7=DLL do Windows"
  "nuclearrt=Windows (net9.0-windows)"
  "Vajra=só há AppImage x86-64"
  "FEX=precisa de recursos do kernel que o PRoot não dá (o box64 cobre x86-64)"
  "darling=precisa de namespaces do Linux, que o Android não dá a um app sem root (há pacote ARM64 na release darling-arm64)"
  "winlator=app Android (precisa do NDK, que não existe para host ARM64)"
  "touchHLE=app de desktop com interface gráfica"
  "ruffle=app de desktop com interface gráfica"
  "gdsdecomp=módulo do Godot (exige compilar o Godot inteiro)"
  "GhidraMCP=extensão do Ghidra (compile com mvn package quando for usar)"
  "blutter=baixa e compila o Dart da versão do app na hora de usar"
)

fetch() { curl -fsSL --retry 4 --retry-delay 5 -o "$2" "$1"; }
sha_check() { echo "$1  $2" | sha256sum -c --quiet - || { echo "sha256 de $2 não confere" >&2; return 1; }; }
record() { echo "$*" >>"$FULL_STATUS"; }

# /opt/bin/NOME que executa a linha dada (já com "$@" no fim).
wrapper() {
  local name=$1
  shift
  printf '#!/bin/sh\n%s\n' "$*" >"/opt/bin/$name"
  chmod 755 "/opt/bin/$name"
}

# Cópia descartável de um repositório (os da bancada ficam limpos para o git).
scratch_copy() {
  rm -rf "/tmp/src-$1"
  cp -a "/opt/workbench/$1" "/tmp/src-$1"
  echo "/tmp/src-$1"
}

jdk21_home() {
  local javac
  javac=$(command -v javac 2>/dev/null) || return 1
  dirname "$(dirname "$(readlink -f "$javac")")"
}

run_step() {
  local name=$1 fn=${STEP_PREFIX:-full_}${1//-/_} log=$FULL_LOGS/$1.log t0=$SECONDS rc
  log "[${STEP_LABEL:-completo}] $name"
  set +e
  (
    set -euo pipefail
    "$fn"
  ) </dev/null >"$log" 2>&1
  rc=$?
  set -e
  if ((rc == 0)); then
    record "ok      $name ($((SECONDS - t0))s)"
  else
    local why
    why=$(grep -iE 'error|erro|fail|falh|not found|no such|denied|não ' "$log" | tail -n 1 || true)
    [[ -n $why ]] || why=$(grep -v '^[[:space:]]*$' "$log" | tail -n 1 || true)
    record "FALHOU  $name (saída $rc, $((SECONDS - t0))s): ${why:0:200}"
    log "  FALHOU $name; últimas linhas:"
    tail -n 25 "$log" >&2
  fi
}

install_full() {
  mkdir -p "$FULL_LOGS"
  : >"$FULL_STATUS"
  record "# Bancada completa: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  record "# Logs de cada etapa: $FULL_LOGS/<etapa>.log"
  full_env

  local s
  for s in ${FULL_STEPS:-$FULL_ALL_STEPS}; do
    declare -F "full_${s//-/_}" >/dev/null || die "etapa desconhecida em FULL_STEPS: $s"
    run_step "$s"
  done
  full_finish
}

# Ambiente das etapas: o mesmo que o env.sh dá depois, mais caches que
# não podem ficar em /root (o rootfs não leva caches nem segredos lá).
full_env() {
  mkdir -p "$BENCH/bin" "$FULL_LOGS" /opt/bin
  export GRADLE_USER_HOME=/tmp/gradle-home
  export RUSTUP_HOME=/opt/rust/rustup CARGO_HOME=/opt/rust/cargo CARGO_TARGET_DIR=/tmp/cargo-target
  export GOPATH=/opt/go-path GOCACHE=/tmp/go-build GOTOOLCHAIN=auto
  export DOTNET_ROOT=/opt/dotnet DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
  export NUGET_PACKAGES=/opt/nuget-packages DOTNET_ROLL_FORWARD=Major
  export npm_config_cache=/tmp/npm-cache npm_config_update_notifier=false npm_config_fund=false npm_config_audit=false
  export ANDROID_HOME=/opt/android-sdk ANDROID_SDK_ROOT=/opt/android-sdk
  export PATH=/opt/bin:/opt/node/bin:/opt/rust/cargo/bin:/opt/go/bin:/opt/go-path/bin:/opt/dotnet:$BENCH/dotnet-tools:$PATH
}

# Caches das etapas fora, e a lista dos repositórios que ficam só como código
# (refeita a cada vez: no celular o STATUS.txt é atualizado, não recriado).
full_finish() {
  rm -rf "${CARGO_HOME:-/opt/rust/cargo}/registry/src" /tmp/cargo-target /tmp/gradle-home /tmp/go-build /tmp/npm-cache /tmp/src-*
  full_source_only
  if grep -q '^FALHOU' "$FULL_STATUS"; then
    log "etapas com falha: $(grep -c '^FALHOU' "$FULL_STATUS")"
  fi
}

# A lista "Só código" no fim do STATUS.txt, sem os repositórios que os
# complementos (addons.sh) já compilaram.
full_source_only() {
  local status=/opt/workbench/STATUS.txt done=/opt/workbench/COMPLEMENTOS.txt e repo n=0
  [[ -f $status ]] || return 0
  sed -i '/^codigo  /d; /^# Só código/d; /^# Complementos/d; /^$/d' "$status"
  {
    echo ""
    echo "# Só código (em /opt/workbench, sem binário ARM64):"
    for e in "${SOURCE_ONLY[@]}"; do
      repo=${e%%=*}
      [[ -d /opt/workbench/$repo ]] || continue
      if grep -qx "compilado $repo" "$done" 2>/dev/null; then
        n=$((n + 1))
        continue
      fi
      echo "codigo  $repo: ${e#*=}"
    done
    ((n == 0)) || echo "# Complementos: $n destes repositórios compilados (veja COMPLEMENTOS.txt)"
  } >>"$status"
}

# ─── Sistema ────────────────────────────────────────────────────────────────

full_apt() {
  local java=openjdk-21-jdk-headless
  apt-cache show "$java" >/dev/null 2>&1 || java=openjdk-17-jdk-headless
  local want=(
    "$java" ninja-build lld clang llvm libssl-dev jq rsync libplist-utils maven
    meson bison flex autoconf automake libtool gettext gdb strace ltrace nasm ccache
    squashfs-tools cpio lz4 bzip2 adb fastboot apksigner
    libsdl2-dev libsdl2-image-dev libsdl2-mixer-dev libsdl2-ttf-dev libvulkan-dev libxtst-dev
    libx11-dev libxext-dev libwayland-dev libxkbcommon-dev libgl-dev libegl-dev libgles-dev
    libdrm-dev libgbm-dev libpulse-dev libasound2-dev libudev-dev libdbus-1-dev
    zlib1g-dev liblzma-dev libzstd-dev libffi-dev libzip-dev libcapstone-dev
  )
  local have=() p
  for p in "${want[@]}"; do
    if apt-cache show "$p" >/dev/null 2>&1; then have+=("$p"); else echo "sem pacote $p no trixie"; fi
  done
  apt-get install -y -qq --no-install-recommends "${have[@]}"
  javac -version
}

full_jdk25() {
  local link sha
  read -r link sha < <(curl -fsSL --retry 4 \
    'https://api.adoptium.net/v3/assets/latest/25/hotspot?architecture=aarch64&image_type=jdk&os=linux&vendor=eclipse' |
    /opt/venv/bin/python3 -c 'import json,sys; p=json.load(sys.stdin)[0]["binary"]["package"]; print(p["link"], p["checksum"])')
  fetch "$link" /tmp/jdk25.tar.gz
  sha_check "$sha" /tmp/jdk25.tar.gz
  rm -rf /opt/jdk-25
  mkdir -p /opt/jdk-25
  tar -xzf /tmp/jdk25.tar.gz -C /opt/jdk-25 --strip-components=1
  rm /tmp/jdk25.tar.gz
  /opt/jdk-25/bin/java -version
}

full_ghidra() {
  fetch "https://github.com/NationalSecurityAgency/ghidra/releases/download/$GHIDRA_TAG/$GHIDRA_ZIP" /tmp/ghidra.zip
  rm -rf /opt/ghidra /tmp/ghidra-x
  mkdir -p /tmp/ghidra-x
  unzip -q /tmp/ghidra.zip -d /tmp/ghidra-x
  mv /tmp/ghidra-x/*/ /opt/ghidra
  rm -rf /tmp/ghidra.zip /tmp/ghidra-x
  if [[ -x /opt/jdk-25/bin/java ]]; then
    sed -i 's|^JAVA_HOME_OVERRIDE=.*|JAVA_HOME_OVERRIDE=/opt/jdk-25|' /opt/ghidra/support/launch.properties
  fi
  # O zip traz os nativos (decompilador, sleigh) de x86-64 e macOS: os de
  # linux_arm_64 saem daqui. O Gradle roda no JDK 21 do Debian.
  local jh
  jh=$(jdk21_home || echo /opt/jdk-25)
  export JAVA_HOME=$jh
  if [[ -x /opt/ghidra/support/buildNatives ]]; then
    /opt/ghidra/support/buildNatives
  elif [[ -x /opt/ghidra/support/gradle/gradlew ]]; then
    (cd /opt/ghidra/support/gradle && ./gradlew --no-daemon buildNatives)
  else
    local zip=gradle-$GRADLE_FALLBACK-bin.zip
    fetch "https://services.gradle.org/distributions/$zip" /tmp/gradle.zip
    sha_check "$(curl -fsSL "https://services.gradle.org/distributions/$zip.sha256")" /tmp/gradle.zip
    unzip -q /tmp/gradle.zip -d /tmp/gradle-dist
    (cd /opt/ghidra/support/gradle && "/tmp/gradle-dist/gradle-$GRADLE_FALLBACK/bin/gradle" --no-daemon buildNatives)
    rm -rf /tmp/gradle.zip /tmp/gradle-dist
  fi
  [[ -n $(find /opt/ghidra -path '*/os/linux_arm_64/decompile' -type f -print -quit) ]] || { echo "sem decompile linux_arm_64"; return 1; }
  find /opt/ghidra -path '*/os/linux_arm_64/*' -type f
  ln -sfn /opt/ghidra/support/analyzeHeadless /opt/bin/analyzeHeadless
}

full_android_sdk() {
  local jh
  jh=$(jdk21_home) || { echo "sem JDK 21 (etapa apt)"; return 1; }
  export JAVA_HOME=$jh
  fetch "https://dl.google.com/android/repository/commandlinetools-linux-${ANDROID_CMDLINE_TOOLS}_latest.zip" /tmp/clt.zip
  rm -rf /tmp/clt /opt/android-sdk/cmdline-tools
  mkdir -p /tmp/clt /opt/android-sdk/cmdline-tools
  unzip -q /tmp/clt.zip -d /tmp/clt
  mv /tmp/clt/cmdline-tools /opt/android-sdk/cmdline-tools/latest
  rm -rf /tmp/clt /tmp/clt.zip
  local sdkm=/opt/android-sdk/cmdline-tools/latest/bin/sdkmanager p
  yes 2>/dev/null | "$sdkm" --sdk_root=/opt/android-sdk --licenses >/dev/null || true
  local pkgs=("build-tools;$ANDROID_BUILD_TOOLS")
  for p in $ANDROID_PLATFORMS; do pkgs+=("platforms;$p"); done
  "$sdkm" --sdk_root=/opt/android-sdk --install "${pkgs[@]}" | tr '\r' '\n' | grep -v '^\[' || true
  "$sdkm" --sdk_root=/opt/android-sdk --list_installed | tr '\r' '\n' | grep -E 'build-tools|platforms'
  [[ -f /opt/android-sdk/platforms/android-35/android.jar ]]
  [[ -f /opt/android-sdk/build-tools/$ANDROID_BUILD_TOOLS/lib/apksigner.jar ]]
}

full_aapt2_arm64() {
  local dir=$BENCH/android-sdk-tools-arm64 a2 b src bt
  fetch "https://github.com/lzhiyong/android-sdk-tools/releases/download/$SDK_TOOLS_ARM64/android-sdk-tools-static-aarch64.zip" /tmp/sdkt.zip
  sha256sum /tmp/sdkt.zip
  rm -rf "$dir"
  mkdir -p "$dir"
  unzip -q /tmp/sdkt.zip -d "$dir"
  rm /tmp/sdkt.zip
  a2=$(find "$dir" -type f -name aapt2 | head -n 1)
  [[ -n $a2 ]] || { echo "o zip não tem aapt2"; return 1; }
  find "$dir" -type f -perm /111 -exec file {} + | sed "s|$dir/||"
  "$a2" version
  # Troca os binários x86-64 do build-tools do Google pelos ARM64.
  for b in aapt aapt2 aidl zipalign dexdump split-select; do
    src=$(find "$dir" -type f -name "$b" | head -n 1)
    [[ -n $src ]] || continue
    chmod 755 "$src"
    for bt in /opt/android-sdk/build-tools/*/; do
      [[ -e $bt$b && ! -L $bt$b ]] && mv "$bt$b" "$bt$b.x86_64"
      ln -sfn "$src" "$bt$b"
    done
  done
  # O Android Gradle Plugin baixa um aapt2 x86-64 do Maven; isto o substitui.
  mkdir -p /root/.gradle
  touch /root/.gradle/gradle.properties
  sed -i '/^android.aapt2FromMavenOverride=/d' /root/.gradle/gradle.properties
  echo "android.aapt2FromMavenOverride=$a2" >>/root/.gradle/gradle.properties
}

full_jadx() {
  fetch "https://github.com/skylot/jadx/releases/download/v$JADX_VERSION/jadx-$JADX_VERSION.zip" /tmp/jadx.zip
  rm -rf "$BENCH/jadx"
  mkdir -p "$BENCH/jadx"
  unzip -q /tmp/jadx.zip -d "$BENCH/jadx"
  rm /tmp/jadx.zip
  chmod 755 "$BENCH/jadx/bin/"*
  wrapper jadx "exec $BENCH/jadx/bin/jadx \"\$@\""
  /opt/bin/jadx --version
}

full_radare2() {
  fetch "https://github.com/radareorg/radare2/archive/refs/tags/$RADARE2_VERSION.tar.gz" /tmp/r2.tar.gz
  rm -rf /tmp/r2
  mkdir -p /tmp/r2
  tar -xzf /tmp/r2.tar.gz -C /tmp/r2 --strip-components=1
  (cd /tmp/r2 && ./configure --prefix=/usr/local && make -j"$(nproc)" && make install)
  ldconfig
  rm -rf /tmp/r2 /tmp/r2.tar.gz
  r2 -v
  rabin2 -v
}

full_python() {
  /opt/venv/bin/python3 -m pip install -q --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
    lief capstone pyelftools biplist frida-tools
  fix_venv_shebangs
  /opt/venv/bin/python3 -c 'import lief, capstone, elftools, biplist, frida; print("lief", lief.__version__, "frida", frida.__version__)'
}

full_packagers() {
  local r src
  for r in buildozer briefcase python-for-android; do
    src=$(scratch_copy "$r")
    /opt/venv/bin/python3 -m pip install -q --no-cache-dir --disable-pip-version-check --root-user-action=ignore "$src"
    rm -rf "$src"
  done
  fix_venv_shebangs
  /opt/venv/bin/briefcase --version
  [[ -x /opt/venv/bin/buildozer && -x /opt/venv/bin/p4a ]]
}

# ─── Node ───────────────────────────────────────────────────────────────────

full_node() {
  local base=https://nodejs.org/dist/latest-v$NODE_MAJOR.x sha file
  read -r sha file < <(curl -fsSL --retry 4 "$base/SHASUMS256.txt" | grep -E "  node-v$NODE_MAJOR\.[0-9.]+-linux-arm64\.tar\.xz$")
  fetch "$base/$file" /tmp/node.tar.xz
  sha_check "$sha" /tmp/node.tar.xz
  rm -rf /opt/node
  mkdir -p /opt/node
  tar -xJf /tmp/node.tar.xz -C /opt/node --strip-components=1
  rm /tmp/node.tar.xz
  node --version
  npm --version
}

full_npm_rea() {
  npm install -g rea-agents
  ls /opt/node/bin
}

full_npm_web() {
  npm install -g @capacitor/cli cordova @bubblewrap/cli
  cap --version
  CI=true cordova --version --no-telemetry
  mkdir -p /root/.bubblewrap
  cat >/root/.bubblewrap/config.json <<EOF
{
  "jdkPath": "$(jdk21_home || echo /opt/jdk-25)",
  "androidSdkPath": "/opt/android-sdk"
}
EOF
}

full_npm_asar() {
  npm install -g @electron/asar
  asar --version
}

full_portbridge() {
  npm --prefix /opt/workbench/PortBridge install --legacy-peer-deps --no-package-lock
}

# ─── Rust ───────────────────────────────────────────────────────────────────

full_rust() {
  local base=https://static.rust-lang.org/rustup/dist/aarch64-unknown-linux-gnu
  fetch "$base/rustup-init" /tmp/rustup-init
  sha_check "$(curl -fsSL "$base/rustup-init.sha256" | cut -d' ' -f1)" /tmp/rustup-init
  chmod 755 /tmp/rustup-init
  /tmp/rustup-init -y --no-modify-path --profile minimal --default-toolchain stable \
    -c rustfmt -c clippy -t aarch64-linux-android -t armv7-linux-androideabi
  rm /tmp/rustup-init
  rustc -V
  cargo -V
  rustup target list --installed
}

full_tauri_cli() {
  fetch "https://github.com/tauri-apps/tauri/releases/download/tauri-cli-v$TAURI_CLI_VERSION/cargo-tauri-aarch64-unknown-linux-gnu.tgz" /tmp/tauri.tgz
  sha256sum /tmp/tauri.tgz
  mkdir -p /tmp/tauri "$CARGO_HOME/bin"
  tar -xzf /tmp/tauri.tgz -C /tmp/tauri
  install -m 755 "$(find /tmp/tauri -type f -name cargo-tauri | head -n 1)" "$CARGO_HOME/bin/cargo-tauri"
  rm -rf /tmp/tauri /tmp/tauri.tgz
  cargo-tauri --version
}

full_craft_anything() {
  local v=$CRAFT_ANYTHING_VERSION bin
  fetch "https://github.com/storytold/craft-anything/releases/download/v$v/craft-anything-$v-linux-aarch64.tar.gz" /tmp/craft.tar.gz
  sha256sum /tmp/craft.tar.gz
  rm -rf /tmp/craft "$BENCH/craft-anything"
  mkdir -p /tmp/craft
  tar -xzf /tmp/craft.tar.gz -C /tmp/craft
  bin=$(find /tmp/craft -type f -name craft-anything-cli | head -n 1)
  [[ -n $bin ]] || { echo "o pacote não tem craft-anything-cli"; return 1; }
  mv "$(dirname "$(dirname "$bin")")" "$BENCH/craft-anything"
  rm -rf /tmp/craft /tmp/craft.tar.gz
  ln -sfn "$BENCH/craft-anything/bin/craft-anything-cli" /opt/bin/craft-anything-cli
  craft-anything-cli --version
}

cargo_install_repo() { # repositório nome-do-crate
  local src dir
  src=$(scratch_copy "$1")
  dir=$(dirname "$(grep -l -E "^name *= *\"$2\"" "$src/Cargo.toml" "$src"/*/Cargo.toml 2>/dev/null | head -n 1)")
  [[ $dir != . ]] || { echo "crate $2 não encontrado em $1"; return 1; }
  cargo install --locked --path "$dir" || cargo install --path "$dir"
  rm -rf "$src"
}

full_cargo_ndk() {
  cargo_install_repo cargo-ndk cargo-ndk
  cargo ndk --version
}

full_xbuild() {
  cargo_install_repo xbuild xbuild
  x --version || x --help >/dev/null
}

# ─── Go ─────────────────────────────────────────────────────────────────────

full_go() {
  local file sha
  read -r file sha < <(curl -fsSL --retry 4 'https://go.dev/dl/?mode=json' | /opt/venv/bin/python3 -c '
import json, sys
r = json.load(sys.stdin)[0]
f = [x for x in r["files"] if x["os"] == "linux" and x["arch"] == "arm64" and x["kind"] == "archive"][0]
print(f["filename"], f["sha256"])')
  fetch "https://go.dev/dl/$file" /tmp/go.tar.gz
  sha_check "$sha" /tmp/go.tar.gz
  rm -rf /opt/go
  tar -xzf /tmp/go.tar.gz -C /opt
  rm /tmp/go.tar.gz
  go version
}

full_ipsw() {
  local src
  src=$(scratch_copy ipsw)
  (cd "$src" && go build -trimpath -o "$BENCH/bin/ipsw" ./cmd/ipsw)
  rm -rf "$src"
  ln -sfn "$BENCH/bin/ipsw" /opt/bin/ipsw
  ipsw version
}

# ─── .NET ───────────────────────────────────────────────────────────────────

full_dotnet() {
  fetch https://dot.net/v1/dotnet-install.sh /tmp/dotnet-install.sh
  local c
  for c in $DOTNET_CHANNELS; do
    bash /tmp/dotnet-install.sh --channel "$c" --install-dir /opt/dotnet --no-path ||
      bash /tmp/dotnet-install.sh --channel "$c" --quality preview --install-dir /opt/dotnet --no-path ||
      echo "AVISO: .NET $c não instalou"
  done
  rm /tmp/dotnet-install.sh
  local sdks
  sdks=$(dotnet --list-sdks)
  echo "$sdks"
  grep -q '^8\.' <<<"$sdks"
}

full_il2cppdumper() {
  local v=$IL2CPPDUMPER_VERSION
  fetch "https://github.com/Perfare/Il2CppDumper/releases/download/v$v/Il2CppDumper-net7-v$v.zip" /tmp/il2cpp.zip
  rm -rf "$BENCH/il2cppdumper"
  mkdir -p "$BENCH/il2cppdumper"
  unzip -q -o /tmp/il2cpp.zip -d "$BENCH/il2cppdumper"
  rm /tmp/il2cpp.zip
  [[ -f $BENCH/il2cppdumper/Il2CppDumper.dll ]]
  wrapper il2cppdumper "export DOTNET_ROLL_FORWARD=Major; exec dotnet $BENCH/il2cppdumper/Il2CppDumper.dll \"\$@\""
}

full_ilspycmd() {
  dotnet tool install --tool-path "$BENCH/dotnet-tools" ilspycmd
  ilspycmd --version
}

# Publica um projeto .NET de um repositório da bancada em $BENCH/<destino>.
# DOTNET_PREPARE (opcional): função que ajusta a cópia antes do publish.
dotnet_publish() { # repositório caminho/do.csproj destino [args do publish...]
  local repo=$1 proj=$2 dest=$BENCH/$3 src
  shift 3
  src=$(scratch_copy "$repo")
  [[ -z ${DOTNET_PREPARE:-} ]] || "$DOTNET_PREPARE" "$src"
  rm -rf "$dest"
  dotnet publish "$src/$proj" -c Release --self-contained false -o "$dest" "$@"
  rm -rf "$src"
}

full_cpp2il() {
  # O csproj liga PublishTrimmed, que só existe com --self-contained.
  dotnet_publish Cpp2IL Cpp2IL/Cpp2IL.csproj cpp2il -f net10.0 -p:PublishSingleFile=false -p:PublishTrimmed=false
  wrapper cpp2il "exec dotnet $BENCH/cpp2il/Cpp2IL.dll \"\$@\""
  cpp2il --help >/dev/null || true
  [[ -f $BENCH/cpp2il/Cpp2IL.dll ]]
}

full_undertalemodcli() {
  dotnet_publish UndertaleModTool UndertaleModCli/UndertaleModCli.csproj undertalemodcli
  wrapper undertalemodcli "exec dotnet $BENCH/undertalemodcli/UndertaleModCli.dll \"\$@\""
  [[ -f $BENCH/undertalemodcli/UndertaleModCli.dll ]]
}

full_assetripper() {
  dotnet_publish AssetRipper Source/AssetRipper.GUI.Free/AssetRipper.GUI.Free.csproj assetripper -r linux-arm64
  wrapper assetripper "exec $BENCH/assetripper/AssetRipper.GUI.Free \"\$@\""
  [[ -x $BENCH/assetripper/AssetRipper.GUI.Free ]]
}

# O PreBuild do Nebula.CLI copia uma DLL do Windows com `copy`, que não
# existe aqui (e a DLL não serve no Linux).
nebula_prepare() {
  sed -i '/<Target Name="PreBuild"/,/<\/Target>/d' "$1/Nebula.CLI/Nebula.CLI.csproj"
}

full_nebula() {
  DOTNET_PREPARE=nebula_prepare dotnet_publish NebulaFD Nebula.CLI/Nebula.CLI.csproj nebula
  [[ -f $BENCH/nebula/Nebula.dll ]]
  wrapper nebula "export DOTNET_ROLL_FORWARD=Major; exec dotnet $BENCH/nebula/Nebula.dll \"\$@\""
}

# ─── C/C++ ──────────────────────────────────────────────────────────────────

full_box64() {
  local src
  src=$(scratch_copy box64)
  cmake -S "$src" -B "$src/build" -G Ninja -DARM_DYNAREC=ON -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_INSTALL_PREFIX=/usr/local
  ninja -C "$src/build"
  ninja -C "$src/build" install
  rm -rf "$src"
  box64 --version
}

full_sdl3() {
  local src
  src=$(scratch_copy SDL)
  cmake -S "$src" -B "$src/build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$BENCH/sdl3" \
    -DSDL_TESTS=OFF -DSDL_EXAMPLES=OFF
  ninja -C "$src/build" install
  rm -rf "$src"
  PKG_CONFIG_PATH=$BENCH/sdl3/lib/pkgconfig pkg-config --modversion sdl3
}

full_n64recomp() {
  local src b n=0
  src=$(scratch_copy N64Recomp)
  cmake -S "$src" -B "$src/build" -G Ninja -DCMAKE_BUILD_TYPE=Release
  ninja -C "$src/build"
  mkdir -p "$BENCH/n64recomp"
  for b in N64Recomp RSPRecomp RecompModTool RecompModMerger OfflineModRecomp LiveRecompTest; do
    [[ -f $src/build/$b ]] || continue
    install -m 755 "$src/build/$b" "$BENCH/n64recomp/$b"
    ln -sfn "$BENCH/n64recomp/$b" "/opt/bin/$b"
    n=$((n + 1))
  done
  rm -rf "$src"
  ((n > 0))
  ls -la "$BENCH/n64recomp"
}

full_renpy() {
  fetch "https://github.com/renpy/renpy/releases/download/$RENPY_TAG/renpy-$RENPY_VERSION-sdkarm.tar.bz2" /tmp/renpy.tar.bz2
  sha256sum /tmp/renpy.tar.bz2
  rm -rf /tmp/renpy-x "$BENCH/renpy-sdk"
  mkdir -p /tmp/renpy-x
  tar -xjf /tmp/renpy.tar.bz2 -C /tmp/renpy-x
  mv /tmp/renpy-x/*/ "$BENCH/renpy-sdk"
  rm -rf /tmp/renpy-x /tmp/renpy.tar.bz2
  ls "$BENCH/renpy-sdk/lib"
  ls -d "$BENCH/renpy-sdk/lib/"*linux-aarch64* >/dev/null
  wrapper renpy "exec $BENCH/renpy-sdk/renpy.sh \"\$@\""
}
