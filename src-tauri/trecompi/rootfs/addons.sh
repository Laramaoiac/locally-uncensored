#!/usr/bin/env bash
# Complementos da bancada completa: os repositórios que a rootfs-full-arm64
# deixou só como código, compilados para ARM64 por cima dela. Roda dentro da
# bancada publicada (chroot do build-rootfs-addons-arm64.sh), com as
# ferramentas que ela já tem; o que muda sai num pacote à parte que o app
# aplica por cima da bancada instalada (Linux → Baixar complementos).
#
#   bash addons.sh                         todas as etapas
#   ADDON_STEPS="ctfak2 blutter" bash addons.sh
#
# Cada etapa roda num subshell (run_step do full.sh): uma falha fica em
# /opt/workbench/COMPLEMENTOS.txt e no log da etapa
# (/opt/workbench/logs/complementos) sem derrubar as outras.
#
# Caches (cargo, NuGet, npm, Gradle, pip) ficam em /tmp, que não entra no
# pacote. Nada aqui grava em /root: o pacote não leva /root nem /home.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'addons.sh: %s\n' "$*" >&2; exit 1; }

# shellcheck source=full.sh
. "$HERE/full.sh"
FULL_STATUS=/opt/workbench/COMPLEMENTOS.txt
FULL_LOGS=/opt/workbench/logs/complementos
# shellcheck disable=SC2034 # lidos pelo run_step do full.sh
STEP_PREFIX=addon_
# shellcheck disable=SC2034
STEP_LABEL=complementos

PY2_VERSION=2.7.18
PY2_SHA256=b62c0e7937551d0cc02b8fd5cb0f544f9405bafc9a54d3808ed4594812edef43
CYTHON_PY2=0.29.37
PILLOW_PY2=6.2.2
# O port para Linux está neste branch do fork (o master é só Windows).
CTFAK2_BRANCH=${CTFAK2_BRANCH:-claude/optimistic-goldberg-1516l5}
CTFAK2_URL=https://github.com/Laramaoiac/CTFAK2.0
CTFAK_REQUIREMENTS=https://github.com/CTFAK/.github/raw/main/ctfakrequirements.zip

ADDON_ALL_STEPS="apt python2 anaconda blutter ghidramcp ctfak2 nuclearrt sourceexplorer gdsdecomp ruffle fex"

# Os repositórios que cada etapa compila: com a etapa ok, viram "compilado"
# no COMPLEMENTOS.txt e saem da lista "Só código" do STATUS.txt.
declare -A ADDON_REPOS=(
  [anaconda]="Anaconda AnacondaDecompiler"
  [blutter]=blutter
  [ghidramcp]=GhidraMCP
  [ctfak2]=CTFAK2.0
  [nuclearrt]=nuclearrt
  [sourceexplorer]=SourceExplorer
  [gdsdecomp]=gdsdecomp
  [ruffle]=ruffle
  [fex]=FEX
)

# Os que continuam só como código depois dos complementos, e por quê.
STILL_SOURCE=(
  "darling=só roda em host x86-64 (traduz chamadas do macOS no kernel x86-64)"
  "Dumper-7=DLL injetada no jogo, dentro de um processo do Windows"
  "Vajra=precisa dos arquivos do jogo de PS3 (o submódulo ps3recomp está vazio)"
  "CTFAK=versão 1, de Windows Forms; o CTFAK2.0 dos complementos a substitui"
  "winlator=app Android à parte (APK próprio, não roda dentro do Linux)"
  "touchHLE=app Android à parte (APK próprio, não roda dentro do Linux)"
)

addon_env() {
  if [[ -f /opt/workbench/scripts/env.sh ]]; then
    set +u
    . /opt/workbench/scripts/env.sh || true
    set -u
  fi
  full_env
  export HOME=/tmp/addon-home XDG_CACHE_HOME=/tmp/addon-home/.cache
  export CARGO_HOME=/tmp/cargo-home NUGET_PACKAGES=/tmp/nuget-packages
  export PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore
  export DEBIAN_FRONTEND=noninteractive
  # Sem servidores do MSBuild/Roslyn: ficariam rodando depois da etapa.
  export DOTNET_CLI_USE_MSBUILD_SERVER=0 MSBUILDDISABLENODEREUSE=1 UseSharedCompilation=false
  mkdir -p "$HOME" "$CARGO_HOME"
  # Os proxies do rustup ficam em /opt/rust/cargo/bin, fora do CARGO_HOME.
  case ":$PATH:" in *:/opt/rust/cargo/bin:*) ;; *) PATH=/opt/rust/cargo/bin:$PATH ;; esac
  export PATH
}

install_addons() {
  mkdir -p "$FULL_LOGS"
  : >"$FULL_STATUS"
  record "# Complementos da bancada: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  record "# Logs de cada etapa: $FULL_LOGS/<etapa>.log"
  addon_env
  local s r
  for s in ${ADDON_STEPS:-$ADDON_ALL_STEPS}; do
    declare -F "addon_${s//-/_}" >/dev/null || die "etapa desconhecida em ADDON_STEPS: $s"
    run_step "$s"
    if tail -n 1 "$FULL_STATUS" | grep -q '^ok '; then
      for r in ${ADDON_REPOS[$s]:-}; do record "compilado $r"; done
    fi
  done
  full_source_only
  record ""
  record "# Continuam só código (em /opt/workbench):"
  local e
  for e in "${STILL_SOURCE[@]}"; do
    [[ -d /opt/workbench/${e%%=*} ]] && record "codigo  ${e%%=*}: ${e#*=}"
  done
  dotnet build-server shutdown >/dev/null 2>&1 || true
  rm -rf /tmp/src-* /tmp/cargo-target /tmp/cargo-home /tmp/nuget-packages /tmp/addon-home
  if grep -q '^FALHOU' "$FULL_STATUS"; then
    log "etapas com falha: $(grep -c '^FALHOU' "$FULL_STATUS")"
  fi
}

# O tarball do PyPI de NOME VERSÃO em DESTINO, conferido pelo sha256 que o PyPI dá.
pypi_sdist() {
  local url sha
  read -r url sha < <(curl -fsSL --retry 4 "https://pypi.org/pypi/$1/$2/json" |
    /opt/venv/bin/python3 -c 'import json,sys
for u in json.load(sys.stdin)["urls"]:
    if u["packagetype"] == "sdist":
        print(u["url"], u["digests"]["sha256"]); break')
  [[ -n $url ]] || { echo "PyPI sem sdist de $1 $2"; return 1; }
  fetch "$url" "$3"
  sha_check "$sha" "$3"
}

# ─── Sistema ────────────────────────────────────────────────────────────────

addon_apt() {
  apt-get update -qq
  local want=(
    libgdiplus libicu-dev scons binaryen libsdl2-ttf-dev zlib1g-dev libffi-dev
    mesa-vulkan-drivers libegl-mesa0 libgl1-mesa-dri
    libbz2-dev libreadline-dev libsqlite3-dev libncurses-dev libgdbm-dev
    libjpeg-dev libpng-dev libfreetype-dev
  )
  local have=() p
  for p in "${want[@]}"; do
    if apt-cache show "$p" >/dev/null 2>&1; then have+=("$p"); else echo "sem pacote $p no trixie"; fi
  done
  apt-get install -y -qq --no-install-recommends "${have[@]}"
  apt-get clean
  scons --version | head -2
}

# ─── Python 2.7 (Anaconda/Chowdren) ─────────────────────────────────────────

# O trixie não tem Python 2. Sem _ssl (o 2.7 não compila com OpenSSL 3): o
# Cython e o Pillow vêm como tarball baixado aqui fora e conferido.
addon_python2() {
  local src=/tmp/src-python2 v=$PY2_VERSION
  fetch "https://www.python.org/ftp/python/$v/Python-$v.tar.xz" /tmp/py2.tar.xz
  sha256sum /tmp/py2.tar.xz
  sha_check "$PY2_SHA256" /tmp/py2.tar.xz
  rm -rf "$src" /opt/python2.7
  mkdir -p "$src"
  tar -xJf /tmp/py2.tar.xz -C "$src" --strip-components=1
  rm /tmp/py2.tar.xz
  cd "$src"
  # O GCC 14 recusa declaração implícita de função, de que o 2.7 (e os testes
  # do configure) ainda dependem.
  CFLAGS="-O2 -fpermissive" ./configure --prefix=/opt/python2.7 --enable-unicode=ucs4 --with-ensurepip=install
  make -j"$(nproc)"
  make install
  cd /
  rm -rf "$src"
  local py=/opt/python2.7/bin/python2.7
  pypi_sdist Cython "$CYTHON_PY2" /tmp/Cython.tar.gz
  "$py" -m pip install --no-index --no-build-isolation /tmp/Cython.tar.gz
  rm /tmp/Cython.tar.gz
  if pypi_sdist Pillow "$PILLOW_PY2" /tmp/Pillow.tar.gz; then
    CFLAGS="-fpermissive" "$py" -m pip install --no-index --no-build-isolation /tmp/Pillow.tar.gz ||
      echo "AVISO: Pillow para Python 2 não instalou (só o texpack do Chowdren usa)"
    rm -f /tmp/Pillow.tar.gz
  fi
  find /opt/python2.7 -name '*.pyc' -delete
  ln -sfn /opt/python2.7/bin/python2.7 /opt/bin/python2.7
  ln -sfn /opt/python2.7/bin/python2.7 /opt/bin/python2
  "$py" -c 'import Cython, zlib, struct; print("python", __import__("sys").version.split()[0], "cython", Cython.__version__)'
}

# Anaconda e AnacondaDecompiler: as extensões Cython do mmfparser, compiladas
# numa cópia em /opt/bench (o build é in-place). O .cpp que vem no repositório
# é de um Cython antigo, então todo .pyx é traduzido de novo.
anaconda_build() { # repositório destino
  local dest=$BENCH/$2 f
  rm -rf "$dest"
  cp -a "/opt/workbench/$1" "$dest"
  rm -rf "$dest/.git"
  find "$dest" \( -name '*.pyd' -o -name '*.pyc' -o -name '*.exe' -o -name '*.msi' -o -name '*.dll' \) -delete
  while IFS= read -r -d '' f; do
    rm -f "${f%.pyx}.cpp" "${f%.pyx}.c"
  done < <(find "$dest" -name '*.pyx' -print0)
  (cd "$dest" && CFLAGS="-O2 -fpermissive" /opt/python2.7/bin/python2.7 build.py build_ext --inplace)
  rm -rf "$dest/build"
  (cd "$dest/tools" && /opt/python2.7/bin/python2.7 -c "import sys; sys.path.append('..')
from mmfparser.data.exe import ExecutableData
from mmfparser.translators.pame2mfa import translate
import mmfparser.bytereader
print('mmfparser ok:', mmfparser.bytereader.__file__)")
}

addon_anaconda() {
  [[ -x /opt/python2.7/bin/python2.7 ]] || { echo "precisa da etapa python2"; return 1; }
  local r name
  for r in AnacondaDecompiler Anaconda; do
    [[ -d /opt/workbench/$r ]] || continue
    name=${r,,}
    anaconda_build "$r" "$name"
  done
  # bimbam.py acha o mmfparser em '..': roda de dentro de tools/.
  local body='[ $# -ge 1 ] || { echo "uso: %s JOGO.exe|JOGO.ccn [PASTA_DE_SAIDA]" >&2; exit 2; }
in=$(realpath "$1"); out=$(realpath -m "${2:-.}"); mkdir -p "$out"
cd %s/tools && exec /opt/python2.7/bin/python2.7 bimbam.py "$in" "$out"'
  # shellcheck disable=SC2059
  [[ -d $BENCH/anacondadecompiler ]] && wrapper anaconda-decompile "$(printf "$body" anaconda-decompile "$BENCH/anacondadecompiler")"
  # shellcheck disable=SC2059
  [[ -d $BENCH/anaconda ]] && wrapper anaconda-decompile-classic "$(printf "$body" anaconda-decompile-classic "$BENCH/anaconda")"
  [[ -x /opt/bin/anaconda-decompile ]]
}

# ─── Flutter / Dart ─────────────────────────────────────────────────────────

# O blutter compila o Dart da versão do app na primeira vez que vê essa
# versão, dentro da própria pasta: por isso uma cópia gravável em /opt/bench.
addon_blutter() {
  local dest=$BENCH/blutter
  rm -rf "$dest"
  cp -a /opt/workbench/blutter "$dest"
  rm -rf "$dest/.git"
  /opt/venv/bin/python3 -m pip install -q pyelftools requests
  fix_venv_shebangs
  wrapper blutter "exec /opt/venv/bin/python3 $dest/blutter.py \"\$@\""
  blutter --help
}

fix_venv_shebangs() {
  local f
  for f in /opt/venv/bin/*; do
    [[ -f $f && ! -L $f ]] || continue
    head -c 2 "$f" | grep -q '^#!' || continue
    sed -i '1s|^#!.*/python[0-9.]*$|#!/opt/venv/bin/python3|' "$f"
  done
}

# ─── Ghidra ─────────────────────────────────────────────────────────────────

# Um Gradle para extensões do Ghidra: o wrapper do próprio Ghidra, ou o do
# full.sh baixado de novo (o mesmo caminho que o full_ghidra seguiu).
ghidra_gradle() {
  if [[ -x /opt/ghidra/support/gradle/gradlew ]]; then
    echo /opt/ghidra/support/gradle/gradlew
    return
  fi
  local zip=gradle-$GRADLE_FALLBACK-bin.zip
  if [[ ! -x /tmp/gradle-dist/gradle-$GRADLE_FALLBACK/bin/gradle ]]; then
    fetch "https://services.gradle.org/distributions/$zip" /tmp/gradle.zip
    sha_check "$(curl -fsSL "https://services.gradle.org/distributions/$zip.sha256")" /tmp/gradle.zip
    unzip -q -o /tmp/gradle.zip -d /tmp/gradle-dist
    rm /tmp/gradle.zip
  fi
  echo "/tmp/gradle-dist/gradle-$GRADLE_FALLBACK/bin/gradle"
}

# A extensão (servidor HTTP dentro do Ghidra) e o ghidra-mcp em Python. Sem
# interface gráfica, o ghidra-mcp --headless abre o binário pelo PyGhidra.
addon_ghidramcp() {
  [[ -d /opt/ghidra ]] || { echo "sem /opt/ghidra na bancada"; return 1; }
  local src gradle zip
  src=$(scratch_copy GhidraMCP)
  export JAVA_HOME
  JAVA_HOME=$(jdk21_home)
  export GHIDRA_INSTALL_DIR=/opt/ghidra
  gradle=$(ghidra_gradle)
  (cd "$src/extension" && "$gradle" --no-daemon -PGHIDRA_INSTALL_DIR=/opt/ghidra buildExtension)
  zip=$(find "$src/extension/dist" -name '*.zip' | head -1)
  [[ -n $zip ]] || { echo "buildExtension não gerou o zip"; return 1; }
  rm -rf /opt/ghidra/Ghidra/Extensions/GhidraMCP
  unzip -q -o "$zip" -d /opt/ghidra/Ghidra/Extensions/
  [[ -d /opt/ghidra/Ghidra/Extensions/GhidraMCP ]]
  rm -rf "$BENCH/ghidramcp"
  /opt/venv/bin/python3 -m venv "$BENCH/ghidramcp"
  "$BENCH/ghidramcp/bin/python3" -m pip install -q "${src}[headless]"
  wrapper ghidra-mcp "export GHIDRA_INSTALL_DIR=/opt/ghidra JAVA_HOME=\${GHIDRA_JAVA_HOME:-/opt/jdk-25}; exec $BENCH/ghidramcp/bin/ghidra-mcp \"\$@\""
  ghidra-mcp --help
  rm -rf "$src"
}

# ─── Clickteam Fusion ───────────────────────────────────────────────────────

addon_ctfak2() {
  local src=/tmp/src-ctfak2 dest=$BENCH/ctfak2 p
  rm -rf "$src"
  git clone -q --depth 1 --branch "$CTFAK2_BRANCH" "$CTFAK2_URL" "$src"
  git -C "$src" log -1 --format='CTFAK2.0 %h %s'
  # O branch do port também fica no clone da bancada, para ler o código.
  git -C /opt/workbench/CTFAK2.0 fetch -q --depth 1 origin "$CTFAK2_BRANCH:$CTFAK2_BRANCH" ||
    echo "AVISO: o clone da bancada não recebeu o branch $CTFAK2_BRANCH"
  cmake -S "$src/Core/CTFAK-Native" -B "$src/build/native" -G Ninja -DCMAKE_BUILD_TYPE=Release
  cmake --build "$src/build/native"
  rm -rf "$dest"
  # Com o RID, só os nativos de linux-arm64 dos pacotes NuGet entram.
  dotnet publish "$src/Interface/CTFAK.Cli/CTFAK.Cli.csproj" -c Release -r linux-arm64 --self-contained false -o "$dest"
  cp "$src/build/native/libCTFAK-Native.so" "$dest/"
  mkdir -p "$dest/Plugins"
  for p in CTFAK.Decompiler Dumper; do
    dotnet build "$src/Plugins/$p/$p.csproj" -c Release -o "$src/build/plugins"
  done
  # Só as DLLs dos plugins: um segundo CTFAK.Core.dll em Plugins seria outro assembly.
  cp "$src/build/plugins/CTFAK.Decompiler.dll" "$src/build/plugins/Dumper.dll" "$dest/Plugins/"
  fetch "$CTFAK_REQUIREMENTS" /tmp/ctfakrequirements.zip
  sha256sum /tmp/ctfakrequirements.zip
  unzip -l /tmp/ctfakrequirements.zip
  unzip -j -o /tmp/ctfakrequirements.zip '*template.mfa' -d "$dest/"
  rm /tmp/ctfakrequirements.zip
  [[ -f $dest/template.mfa ]]
  wrapper ctfak "export DOTNET_ROOT=\${DOTNET_ROOT:-/opt/dotnet} DOTNET_ROLL_FORWARD=Major; exec $dest/CTFAK.Cli \"\$@\""
  /opt/venv/bin/python3 -c "import ctypes; ctypes.CDLL('$dest/libCTFAK-Native.so').decompressOld; print('libCTFAK-Native ok')"
  # Sem jogo, o CLI tem de subir (zlib, libCTFAK-Native) e sair com erro de arquivo.
  local out
  out=$(cd /tmp && ctfak -path /nao/existe.exe 2>&1 || true)
  echo "$out" | tail -n 5
  grep -q 'File not found' <<<"$out"
  rm -rf "$src"
}

# nuclearrt: o runtime em C++ (SDL2 do Debian) que compila o projeto que o
# exportador gera. O exportador ainda é Windows (Avalonia + System.Drawing).
addon_nuclearrt() {
  local dest=$BENCH/nuclearrt
  rm -rf "$dest"
  mkdir -p "$dest"
  cp -a /opt/workbench/nuclearrt/runtime "$dest/runtime"
  wrapper nuclearrt-build '[ $# -ge 1 ] || { echo "uso: nuclearrt-build PASTA_EXPORTADA (a saída do exportador do nuclearrt)" >&2; exit 2; }
src=$(realpath "$1"); [ -f "$src/CMakeLists.txt" ] || { echo "$src não tem CMakeLists.txt" >&2; exit 2; }
cmake -S "$src" -B "$src/build/linux" -G Ninja -DCMAKE_BUILD_TYPE=Release -DPLATFORM_BACKEND=SDL2 && cmake --build "$src/build/linux" && echo "pronto: $src/build/linux"'
  # Confere que o runtime e as extensões compilam no ARM64 (sem o código
  # gerado do jogo o link não fecha, então só os objetos).
  local b=/tmp/src-nuclearrt-check
  rm -rf "$b"
  cp -a "$dest/runtime" "$b"
  find "$b/source" -name '*.template.cpp' -delete
  cmake -S "$b" -B "$b/build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DPLATFORM_BACKEND=SDL2
  local objs
  objs=$(ninja -C "$b/build" -t targets all | sed -n 's/^\(.*\.o\): .*/\1/p')
  [[ -n $objs ]] || { echo "nenhum objeto no build do runtime"; return 1; }
  # shellcheck disable=SC2086
  ninja -C "$b/build" -j"$(nproc)" $objs
  echo "objetos do runtime: $(wc -w <<<"$objs")"
  rm -rf "$b"
}

# ─── Source Explorer (Clickteam, interface gráfica) ─────────────────────────

addon_sourceexplorer() {
  local src dest=$BENCH/sourceexplorer
  src=$(scratch_copy SourceExplorer)
  rm -rf "$dest"
  (cd "$src" && CC=gcc CXX=g++ meson setup build --buildtype release --prefix "$dest" \
    -Dsdl2_from_source=false -Dlak_use_native_file_dialog=false)
  meson compile -C "$src/build" -j "$(nproc)"
  meson install -C "$src/build"
  find "$dest" -maxdepth 2 -type f -perm -u+x | head -20
  local bin
  bin=$(find "$dest/bin" -maxdepth 1 -type f -perm -u+x | head -1)
  [[ -n $bin ]] || { echo "nenhum executável em $dest/bin"; return 1; }
  wrapper source-explorer "[ -n \"\${DISPLAY:-}\${WAYLAND_DISPLAY:-}\" ] || echo 'source-explorer: interface gráfica; precisa de um servidor X (DISPLAY), como o Termux:X11' >&2
exec $bin \"\$@\""
  rm -rf "$src"
}

# ─── Godot (GDRE Tools) ─────────────────────────────────────────────────────

# O gdsdecomp é um módulo do Godot: compila o editor com ele, sem interface
# (headless), no fork e no commit que o CI do próprio gdsdecomp usa.
addon_gdsdecomp() {
  local wf=/opt/workbench/gdsdecomp/.github/workflows/all_builds.yml repo ref
  repo=$(sed -n 's/^ *GODOT_REPOSITORY: *//p' "$wf" | head -1)
  ref=$(sed -n 's/^ *GODOT_MAIN_SYNC_REF: *//p' "$wf" | head -1)
  [[ -n $repo && -n $ref ]] || { echo "não achei GODOT_REPOSITORY/GODOT_MAIN_SYNC_REF em $wf"; return 1; }
  echo "Godot: $repo@$ref"
  local godot=/tmp/src-godot dest=$BENCH/gdre
  rm -rf "$godot"
  git clone -q --depth 1 --branch "$ref" "https://github.com/$repo" "$godot"
  cp -a /opt/workbench/gdsdecomp "$godot/modules/gdsdecomp"
  local flags=(
    platform=linuxbsd target=editor arch=arm64 production=yes lto=none debug_symbols=no
    warnings=no werror=no module_text_server_fb_enabled=yes minizip=yes deprecated=yes accesskit=no
    x11=no wayland=no vulkan=no opengl3=no alsa=no pulseaudio=no dbus=no speechd=no fontconfig=no udev=no
    -j"$(nproc)"
  )
  cd "$godot"
  if ! scons "${flags[@]}"; then
    echo "AVISO: sem o decompilador de C# (GodotMonoDecomp), tentando de novo"
    scons "${flags[@]}" disable_godot_mono_decomp=yes
  fi
  ls -la bin
  rm -rf "$dest"
  mkdir -p "$dest"
  local exe
  exe=$(find bin -maxdepth 1 -type f -name 'godot.linuxbsd.editor*arm64*' | head -1)
  [[ -n $exe ]] || { echo "sem o executável do editor em bin/"; return 1; }
  cp "$exe" "$dest/godot"
  find bin -maxdepth 1 -type f -name '*.so' -exec cp {} "$dest/" \;
  strip "$dest/godot"
  cp -a "$godot/modules/gdsdecomp/standalone" "$dest/standalone"
  cd /
  rm -rf "$godot"
  "$dest/godot" --headless --version
  # Importa os recursos do projeto uma vez (o README pede abrir o editor antes).
  timeout 1800 "$dest/godot" --headless --path "$dest/standalone" --import ||
    echo "AVISO: --import saiu com erro; na primeira execução o Godot importa de novo"
  wrapper gdre-tools "exec $dest/godot --headless --path $dest/standalone \"\$@\""
}

# ─── Flash (Ruffle) ─────────────────────────────────────────────────────────

# ruffle_scanner e o exporter (quadros do SWF em PNG; sem GPU usa o
# Vulkan/OpenGL por software do Mesa), e o player web: ruffle-web serve o
# demo no navegador do celular, onde ele abre .swf do aparelho.
addon_ruffle() {
  local src dest=$BENCH/ruffle wbg
  src=$(scratch_copy ruffle)
  rm -rf "$dest"
  mkdir -p "$dest/bin"
  (cd "$src" && cargo build --release --locked -p ruffle_scanner -p exporter)
  install -m 755 "$CARGO_TARGET_DIR/release/ruffle_scanner" "$dest/bin/"
  install -m 755 "$CARGO_TARGET_DIR/release/exporter" "$dest/bin/ruffle_exporter"
  rm -rf "$CARGO_TARGET_DIR"
  wrapper ruffle-scanner "exec $dest/bin/ruffle_scanner \"\$@\""
  wrapper ruffle-exporter "exec $dest/bin/ruffle_exporter \"\$@\""
  ruffle-scanner --help >/dev/null

  wbg=$(awk '/^name = "wasm-bindgen"$/{getline; gsub(/"/, "", $3); print $3; exit}' "$src/Cargo.lock")
  [[ -n $wbg ]] || { echo "sem a versão do wasm-bindgen no Cargo.lock"; return 1; }
  cargo install --locked --root /tmp/wasm-bindgen wasm-bindgen-cli --version "$wbg"
  rustup target add wasm32-unknown-unknown
  # O build_wasm.ts procura o .wasm em ruffle/target; a extensão de
  # navegador fica de fora (o build dela assina para o Firefox).
  (
    export PATH=/tmp/wasm-bindgen/bin:$PATH CARGO_TARGET_DIR=$src/target
    cd "$src/web"
    npm ci
    npm run build --workspace=ruffle-core
    npm run build --workspace=ruffle-demo --workspace=ruffle-selfhosted
  )
  # O alvo wasm32 só serviu para este build.
  rustup target remove wasm32-unknown-unknown
  mkdir -p "$dest/web"
  cp -a "$src/web/packages/demo/dist" "$dest/web/demo"
  cp -a "$src/web/packages/selfhosted/dist" "$dest/web/selfhosted"
  wrapper ruffle-web "port=\${1:-8000}
echo \"Ruffle: abra http://127.0.0.1:\$port no navegador do celular e escolha um .swf (Ctrl+C para parar)\"
exec /opt/venv/bin/python3 -m http.server \"\$port\" --bind 127.0.0.1 --directory $dest/web/demo"
  [[ -f $dest/web/demo/index.html ]]
  rm -rf "$src" /tmp/wasm-bindgen "$CARGO_TARGET_DIR"
}

# ─── FEX (x86-64 em ARM64) ──────────────────────────────────────────────────

# Só compilado, sem mudar o código. Rodar dentro do PRoot não é garantido: o
# FEX quer recursos do kernel (layout de memória, sinais) que o PRoot não dá;
# o box64 da bancada continua sendo o caminho para x86-64.
addon_fex() {
  local src dest=$BENCH/fex m
  src=$(scratch_copy FEX)
  local subs=()
  while read -r m; do
    [[ $m == *-bins ]] || subs+=("$m")
  done < <(git -C "$src" config -f .gitmodules --get-regexp '^submodule\..*\.path$' | awk '{print $2}')
  git -C "$src" submodule update --init --depth 1 -- "${subs[@]}" ||
    git -C "$src" submodule update --init -- "${subs[@]}"
  rm -rf "$dest"
  cmake -S "$src" -B "$src/build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" \
    -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
    -DENABLE_LTO=OFF -DBUILD_TESTING=OFF -DBUILD_TESTS=OFF -DBUILD_FEXCONFIG=OFF -DENABLE_CCACHE=OFF
  ninja -C "$src/build" -j"$(nproc)"
  ninja -C "$src/build" install
  ls "$dest/bin"
  local b
  for b in FEXInterpreter FEXLoader FEXServer FEXRootFSFetcher FEXBash; do
    [[ -x $dest/bin/$b ]] && ln -sfn "$dest/bin/$b" "/opt/bin/$b"
  done
  [[ -x $dest/bin/FEXInterpreter ]]
  rm -rf "$src"
}

install_addons
