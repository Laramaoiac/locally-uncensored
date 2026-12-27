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
# O build-rootfs-addons-arm64.sh roda uma etapa por vez, cada uma numa camada
# do overlay que vira uma peça do pacote (ADDON_MODE=step), e no fim refaz o
# COMPLEMENTOS.txt e o STATUS.txt com o resultado de todas (ADDON_MODE=finish).
# O addon_pieces.py lê as funções e as listas daqui (ADDON_MODE=lib) para
# saber se uma peça mudou.
#
# Caches (cargo, NuGet, npm, Gradle, pip) ficam em /tmp, que não entra no
# pacote. Nada aqui grava em /root: o pacote não leva /root nem /home.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'addons.sh: %s\n' "$*" >&2; exit 1; }

# shellcheck source=full.sh
. "$HERE/full.sh"
# shellcheck source=repos.sh
. "$HERE/repos.sh"
# shellcheck source=ferramentas.sh
. "$HERE/ferramentas.sh"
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
CTFAK2_BRANCH=claude/optimistic-goldberg-1516l5
CTFAK1_BRANCH=claude/optimistic-goldberg-1516l5
CTFAK_REQUIREMENTS=https://github.com/CTFAK/.github/raw/main/ctfakrequirements.zip
REPO_BRANCH[CTFAK2.0]=$CTFAK2_BRANCH
REPO_BRANCH[CTFAK]=$CTFAK1_BRANCH
# Dumper-7 para Android e Linux: o port também está no branch do fork.
DUMPER7_BRANCH=claude/optimistic-goldberg-1516l5
REPO_BRANCH[Dumper-7]=$DUMPER7_BRANCH
# Só o sysroot e o runtime do clang deste NDK (os compiladores dele são x86-64);
# o r28 casa com o clang 19 do trixie.
DUMPER7_NDK=r28c
DUMPER7_NDK_SHA256=dfb20d396df28ca02a8c708314b814a4d961dc9074f9a161932746f815aa552f

ADDON_ALL_STEPS="apt repos python2 anaconda blutter ghidramcp ctfak2 ctfak1 nuclearrt sourceexplorer gdsdecomp ruffle fex
  libwap32 openclaw smacker cncddraw unpackerr ouch patool 7zip libarchive minizip javaarchive extrair
  dumper7
  apt2 repos2 binwalk kaitai unreal unreal5 switch apple pbdump repkg ffmpeg midia legendas clonar documentos letras unity mpv
  gdb gdbgui rastreio depurar tela pince graficos rr bpf imhex love easyrpg scummvm retroarch
  zig decompilar abridores novela ps2 dirplayer prontas gameboy notas apks ffdec modelos windows
  motor"

# Os repositórios que cada etapa compila: com a etapa ok, viram "compilado"
# no COMPLEMENTOS.txt e saem da lista "Só código" do STATUS.txt.
declare -A ADDON_REPOS=(
  [anaconda]="Anaconda AnacondaDecompiler"
  [blutter]=blutter
  [ghidramcp]=GhidraMCP
  [ctfak2]=CTFAK2.0
  [ctfak1]=CTFAK
  [nuclearrt]=nuclearrt
  [sourceexplorer]=SourceExplorer
  [gdsdecomp]=gdsdecomp
  [ruffle]=ruffle
  [fex]=FEX
  [libwap32]=libwap32
  [openclaw]=OpenClaw
  [smacker]="libsmacker smk"
  [cncddraw]=cnc-ddraw
  [unpackerr]="unpackerr xt"
  [ouch]=ouch
  [patool]=patool
  [7zip]=7zip
  [libarchive]=libarchive
  [minizip]=minizip-ng
  [javaarchive]="zip4j commons-compress"
  [dumper7]=Dumper-7
  [binwalk]=binwalk
  [kaitai]=kaitai_struct
  [unreal]="UEViewer repak"
  [unreal5]="repak retoc CUE4Parse kismet-analyzer uesave jmap marauder"
  [switch]="hactool nstool 4NXCI-2026 nsz NSC_BUILDER NxExtractor"
  [apple]="carutil ipa-metadata"
  [pbdump]=pbdump.cpp
  [repkg]=repkg
  [ffmpeg]=FFmpeg
  [midia]="vgmstream MediaInfo Bento4"
  [mpv]=mpv
  [gdb]="pwndbg gef gdb-dashboard gdb-frontend"
  [gdbgui]="gf seer"
  [rastreio]="strace heaptrack ProcDump-Linux tracy"
  [pince]=PINCE
  [graficos]="renderdoc apitrace"
  [rr]=rr
  [bpf]="bcc bpftrace drgn"
  [imhex]="ImHex ImHex-Patterns"
  [love]=love
  [easyrpg]=Player
  [scummvm]=scummvm
  [retroarch]=RetroArch
  [decompilar]="pycdc unrpyc"
  [abridores]="luajit-decompiler-v2 unluac hlbc ProjectorRays"
  [novela]=msg-tool
  [ps2]=PS2Recomp
  [notas]=universal-modder
  [gameboy]=gb-recompiled
  [apks]=bundletool
  [ffdec]=jpexs-decompiler
)

# As etapas de que cada uma precisa (padrão: apt). O pacote de uma etapa só
# vale por cima destas: se uma delas muda, a etapa é compilada de novo.
# shellcheck disable=SC2034 # lido pelo addon_pieces.py
declare -A ADDON_DEPS=(
  [apt]=""
  [repos]=""
  [anaconda]="apt python2"
  # As que levam consigo só as bibliotecas que o apt e o apt2 não têm.
  [binwalk]="apt apt2" [unreal]="apt apt2" [unreal5]="apt apt2 unreal" [ffmpeg]="apt apt2" [gdb]="apt apt2" [gdbgui]="apt apt2" [rastreio]="apt apt2"
  [pince]="apt apt2" [graficos]="apt apt2" [rr]="apt apt2" [bpf]="apt apt2" [imhex]="apt apt2" [love]="apt apt2"
  [easyrpg]="apt apt2" [scummvm]="apt apt2" [retroarch]="apt apt2"
  [midia]="apt apt2 ffmpeg" [legendas]="apt apt2 ffmpeg" [mpv]="apt apt2 ffmpeg" [clonar]="apt apt2"
  [documentos]="apt apt2" [letras]="apt apt2" [unity]="apt apt2"
  [depurar]="apt gdb rastreio"
  [tela]=apt2
  [abridores]="apt apt2"
  [novela]="apt apt2"
  [ps2]="apt apt2"
  [prontas]="apt"
  [gameboy]="apt"
  [motor]="apt zig"
  # Só baixam ou copiam: nada do sistema entra na peça.
  [repos2]="" [notas]="" [dirplayer]="" [zig]="" [apks]="" [ffdec]="" [modelos]="" [windows]=""
)

# Os que continuam só como código depois dos complementos, e por quê.
STILL_SOURCE=(
  "darling=compila e roda num Linux ARM64 (pacote na release darling-arm64 do bancada-workbench-apk), mas cria namespaces do Linux, que o Android não dá a um app sem root"
  "Vajra=precisa dos arquivos do jogo de PS3 (o submódulo ps3recomp está vazio)"
  "winlator=app Android à parte (APK próprio, não roda dentro do Linux)"
  "touchHLE=app Android à parte (APK próprio, não roda dentro do Linux)"
  "winlator-app=app Android à parte (APK próprio, não roda dentro do Linux)"
  "WapMap=editor de mapas de Windows (HGE + Direct3D 9); o libwap32 lê e grava os mesmos .WWD"
  "DDrawCompat=DLL de Windows (MSVC) que não funciona no Wine; para o Wine/winlator é o cnc-ddraw"
  "REPENTOGON=extensão do Isaac para Windows (DLL do Visual Studio): roda com o jogo, no winlator"
  "nxdumptool=roda dentro do Switch; o que ele copia entra no nxextractor, no nsz e no nsc-builder"
  "SAK=o repositório só tem programas de Windows, sem o código; o comando sak faz as mesmas funções com as ferramentas daqui"
  "d2recomp=recompila o Diablo II 1.13c a partir dos seus arquivos do jogo (PROJETOS.md)"
  "saboteur-android=recompilação do The Saboteur; o repositório só tem a documentação (PROJETOS.md)"
  "Mewgatitos=recompila o Mewgenics a partir do seu executável da Steam (PROJETOS.md)"
  "tboi-recomp=recompila o Isaac: Repentance+ para Android a partir da sua cópia da Steam (PROJETOS.md)"
  "tboi-recomp-cleanroom=abandonado pelo autor; virou o tboi-recomp"
  "the-browsing-of-isaac=recompila o Isaac: Repentance+ para o navegador a partir da sua cópia (PROJETOS.md)"
  "isaac-repentance-plus-native-aarch64=recompila o Isaac: Repentance+ para Linux ARM64 a partir da sua cópia (PROJETOS.md)"
  "repentogxm=recompila o Isaac: Repentance para o PS Vita a partir da sua cópia (PROJETOS.md)"
  "linux-debugging=guias de depuração para ler, não é um programa"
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

# O commit que o build-rootfs-addons-arm64.sh fixou para cada repositório
# (ADDON_REVS="Nome=sha …"): o mais novo do fork quando o pacote foi montado.
declare -A ADDON_REV=()
for _rev in ${ADDON_REVS:-}; do ADDON_REV[${_rev%%=*}]=${_rev#*=}; done
unset _rev

# Cópia descartável do código de um repositório em /tmp/src-NOME: o commit de
# ADDON_REVS, baixado do fork; sem ele (à mão), a cópia da bancada.
scratch_copy() {
  local r=$1 dir=/tmp/src-$1 rev=${ADDON_REV[$1]:-} try
  rm -rf "$dir"
  if [[ -z $rev && -n ${REPO_BRANCH[$r]:-} ]]; then
    clone_repo "$r" "$dir" >&2 || return 1
    echo "$dir"
    return
  elif [[ -z $rev ]]; then
    cp -a "/opt/workbench/$r" "$dir"
    echo "$dir"
    return
  fi
  for try in 1 2 3; do
    rm -rf "$dir"
    git init -q "$dir" &&
      git -C "$dir" remote add origin "https://github.com/${REPO_SOURCE[$r]:-$GITHUB_OWNER/$r}.git" &&
      git -C "$dir" fetch -q --depth 1 origin "$rev" >&2 &&
      git -C "$dir" -c advice.detachedHead=false checkout -q FETCH_HEAD >&2 && break
    echo "tentativa $try de baixar $r $rev falhou" >&2
    [[ $try == 3 ]] && return 1
    sleep $((try * 15))
  done
  if [[ " ${SUBMODULE_REPOS[*]} " == *" $r "* ]]; then
    git -C "$dir" submodule update -q --init --recursive --depth 1 --jobs 4 >&2
  fi
  drop_files "$r" "$dir"
  git -C "$dir" log -1 --format="$r %h %s" >&2
  echo "$dir"
}

# O código de NOME existe: o commit fixado ou a cópia da bancada.
need_repo() {
  [[ -n ${ADDON_REV[$1]:-} || -d /opt/workbench/$1 ]] || { echo "sem o código de $1 (nem ADDON_REVS nem /opt/workbench/$1)"; return 1; }
}

# As etapas de ADDON_STEPS (ou todas), cada uma no run_step; uma que deu ok
# ganha uma linha "compilado NOME" por repositório.
addons_steps() {
  local s r
  for s in ${ADDON_STEPS:-$ADDON_ALL_STEPS}; do
    declare -F "addon_${s//-/_}" >/dev/null || die "etapa desconhecida em ADDON_STEPS: $s"
    run_step "$s"
    if tail -n 1 "$FULL_STATUS" | grep -q '^ok '; then
      for r in ${ADDON_REPOS[$s]:-}; do record "compilado $r"; done
    fi
  done
}

addons_cleanup() {
  dotnet build-server shutdown >/dev/null 2>&1 || true
  rm -rf /tmp/src-* /tmp/cargo-target /tmp/cargo-home /tmp/nuget-packages /tmp/addon-home
}

addons_header() {
  mkdir -p "$FULL_LOGS"
  : >"$FULL_STATUS"
  record "# Complementos da bancada: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  record "# Logs de cada etapa: $FULL_LOGS/<etapa>.log"
}

# A lista "Só código" do STATUS.txt e o fim do COMPLEMENTOS.txt.
addons_footer() {
  full_source_only
  record ""
  record "# Continuam só código (em /opt/workbench):"
  local e
  for e in "${STILL_SOURCE[@]}"; do
    [[ -d /opt/workbench/${e%%=*} ]] && record "codigo  ${e%%=*}: ${e#*=}"
  done
  if grep -q '^FALHOU' "$FULL_STATUS"; then
    log "etapas com falha: $(grep -c '^FALHOU' "$FULL_STATUS")"
  fi
}

# NOME URL COMMIT de cada projeto da bancada, para o repo-git: o commit é o que
# foi compilado, ou "-" para os que nenhuma etapa compila.
addons_projetos() {
  local r
  for r in "${FULL_REPOS[@]}" "${MESA_REPOS[@]}"; do
    echo "$r https://github.com/${REPO_SOURCE[$r]:-$GITHUB_OWNER/$r}.git ${ADDON_REV[$r]:--}"
  done | sort -f
}

install_addons() {
  case ${ADDON_MODE:-all} in
    all)
      addons_header
      addon_env
      addons_steps
      addons_cleanup
      addons_footer
      ;;
    step)
      # O resultado fica em /tmp, fora da peça; o COMPLEMENTOS.txt sai no finish.
      FULL_STATUS=/tmp/addon-status.txt
      : >"$FULL_STATUS"
      mkdir -p "$FULL_LOGS"
      addon_env
      addons_steps
      addons_cleanup
      ;;
    finish)
      # ADDON_RESULTS: as linhas de cada etapa (as compiladas agora e as
      # reaproveitadas do pacote anterior), na ordem das peças.
      addons_header
      cat "${ADDON_RESULTS:?}" >>"$FULL_STATUS"
      addons_footer
      addons_projetos >/opt/workbench/repositorios.txt
      ;;
    lib) ;;
    *) die "ADDON_MODE desconhecido: $ADDON_MODE" ;;
  esac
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
    libx11-xcb-dev libxcb1-dev libxrandr-dev libxkbcommon-dev libwayland-dev wayland-protocols libcairo2-dev
    libsdl2-dev libsdl2-image-dev libsdl2-mixer-dev libsdl2-gfx-dev
    gcc-mingw-w64-i686 binutils-mingw-w64-i686 autoconf automake libtool
    liblzma-dev libzstd-dev liblz4-dev libssl-dev libxml2-dev libacl1-dev libattr1-dev libb2-dev maven
    mono-devel mono-xbuild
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
  # A suíte de testes do CPython traz chaves PEM de teste (e não serve aqui).
  rm -rf /opt/python2.7/lib/python2.7/test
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
  local dest=$BENCH/$2 src f
  src=$(scratch_copy "$1")
  rm -rf "$dest"
  mv "$src" "$dest"
  rm -rf "$dest/.git"
  find "$dest" \( -name '*.pyd' -o -name '*.pyc' -o -name '*.exe' -o -name '*.msi' -o -name '*.dll' \) -delete
  while IFS= read -r -d '' f; do
    rm -f "${f%.pyx}.cpp" "${f%.pyx}.c"
  done < <(find "$dest" -name '*.pyx' -print0)
  # Os loaders x86 do modo standalone não rodam aqui (e a bancada é só AArch64).
  drop_foreign_elf "$dest"
  # Options.directive_defaults saiu no Cython 0.29: o dicionário vem da função.
  sed -i 's/^directive_defaults = Options\.directive_defaults$/directive_defaults = getattr(Options, "directive_defaults", None) or Options.get_directive_defaults()/' "$dest/build.py"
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
    need_repo "$r" >/dev/null || continue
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
  local dest=$BENCH/blutter src
  src=$(scratch_copy blutter)
  rm -rf "$dest"
  mv "$src" "$dest"
  rm -rf "$dest/.git"
  /opt/venv/bin/python3 -m pip install -q pyelftools requests
  fix_venv_shebangs
  wrapper blutter "exec /opt/venv/bin/python3 $dest/blutter.py \"\$@\""
  blutter --help
}

# Apaga de DIR os ELF que não são AArch64.
drop_foreign_elf() {
  /opt/venv/bin/python3 -I - "$1" <<'PY'
import os, struct, sys
for raiz, _, arquivos in os.walk(sys.argv[1]):
    for a in arquivos:
        p = os.path.join(raiz, a)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        with open(p, "rb") as f:
            h = f.read(20)
        if len(h) == 20 and h[:4] == b"\x7fELF" and struct.unpack("<H" if h[5] == 1 else ">H", h[18:20])[0] != 183:
            print("ELF de outra arquitetura apagado:", p)
            os.unlink(p)
PY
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
  # O Ghidra 12 compila só com o Java 25 (application.java.min=25).
  export JAVA_HOME=/opt/jdk-25
  [[ -x $JAVA_HOME/bin/javac ]] || JAVA_HOME=$(jdk21_home)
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
  local src dest=$BENCH/ctfak2 p
  src=$(scratch_copy CTFAK2.0)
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

# CTFAK 1: a linha de comando roda no Mono. O branch do port troca a DLL do
# Windows (Decrypter) por código gerenciado; o build-linux.sh do repositório
# baixa os pacotes NuGet e compila com o compilador C# do .NET SDK.
addon_ctfak1() {
  local src dest=$BENCH/ctfak1 out monobin
  # O /usr/bin/xbuild é o do Mono; a bancada tem outro xbuild (o do Python,
  # para pacotes de iOS e Android) antes dele no PATH.
  if ! command -v mono >/dev/null || [[ ! -x /usr/bin/xbuild ]]; then
    echo "o trixie não instalou o mono e o xbuild (etapa apt)"
    return 1
  fi
  src=$(scratch_copy CTFAK)
  git -C /opt/workbench/CTFAK fetch -q --depth 1 origin "$CTFAK1_BRANCH:$CTFAK1_BRANCH" ||
    echo "AVISO: o clone da bancada não recebeu o branch $CTFAK1_BRANCH"
  monobin=$(mktemp -d)
  ln -s /usr/bin/xbuild "$monobin/xbuild"
  PATH=$monobin:$PATH "$src/build-linux.sh" "$dest"
  rm -rf "$monobin"
  # Só servem no Windows: a zlib e a DLL de decodificação de x86/x64.
  rm -rf "$dest/x86" "$dest/x64"
  wrapper ctfak1 "exec mono $dest/CTFAK.exe \"\$@\""
  # O APK de exemplo do repositório: o jogo tem de ser lido e virar .mfa.
  rm -rf /tmp/ctfak1-test
  mkdir -p /tmp/ctfak1-test
  out=$(cd /tmp/ctfak1-test && ctfak1 "$src/asodnioq.apk" 2>&1)
  echo "$out" | tail -n 3
  cp /tmp/ctfak1-test/Dumps/asodnioq/Unpacked/res/raw/application.ccn /tmp/ctfak1-test/jogo.ccn
  (cd /tmp/ctfak1-test && ctfak1 jogo.ccn) | tail -n 3
  if [[ ! -s /tmp/ctfak1-test/Dumps/jogo/out.mfa ]]; then
    echo "o CTFAK 1 não gerou o out.mfa"
    return 1
  fi
  ls -la /tmp/ctfak1-test/Dumps/jogo/out.mfa
  rm -rf "$src" /tmp/ctfak1-test
}

# nuclearrt: o runtime em C++ (SDL2 do Debian) que compila o projeto que o
# exportador gera. O exportador ainda é Windows (Avalonia + System.Drawing).
addon_nuclearrt() {
  local dest=$BENCH/nuclearrt src
  src=$(scratch_copy nuclearrt)
  rm -rf "$dest"
  mkdir -p "$dest"
  cp -a "$src/runtime" "$dest/runtime"
  rm -rf "$src"
  wrapper nuclearrt-build '[ $# -ge 1 ] || { echo "uso: nuclearrt-build PASTA_EXPORTADA (a saída do exportador do nuclearrt)" >&2; exit 2; }
src=$(realpath "$1"); [ -f "$src/CMakeLists.txt" ] || { echo "$src não tem CMakeLists.txt" >&2; exit 2; }
cmake -S "$src" -B "$src/build/linux" -G Ninja -DCMAKE_BUILD_TYPE=Release -DPLATFORM_BACKEND=SDL2 && cmake --build "$src/build/linux" && echo "pronto: $src/build/linux"'
  # Confere que o runtime e as extensões compilam no ARM64 (sem o código
  # gerado do jogo o link não fecha, então só os objetos).
  local b=/tmp/src-nuclearrt-check
  rm -rf "$b"
  cp -a "$dest/runtime" "$b"
  find "$b/source" -name '*.template.cpp' -delete
  # Os headers que o exportador gera saem dos modelos, com os campos vazios;
  # o Frame.template.h vira um header por quadro, e sem jogo não há quadro.
  rm -f "$b/include/Frame.template.h"
  local t
  for t in "$b"/include/*.template.h; do
    sed -E 's/\{\{ *[A-Z_]+ *\}\}//g' "$t" >"${t%.template.h}.h"
    rm "$t"
  done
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
  local src wf repo ref
  src=$(scratch_copy gdsdecomp)
  wf=$src/.github/workflows/all_builds.yml
  repo=$(sed -n 's/^ *GODOT_REPOSITORY: *//p' "$wf" | head -1)
  ref=$(sed -n 's/^ *GODOT_MAIN_SYNC_REF: *//p' "$wf" | head -1)
  [[ -n $repo && -n $ref ]] || { echo "não achei GODOT_REPOSITORY/GODOT_MAIN_SYNC_REF em $wf"; return 1; }
  echo "Godot: $repo@$ref"
  local godot=/tmp/src-godot dest=$BENCH/gdre
  rm -rf "$godot"
  git clone -q --depth 1 --branch "$ref" "https://github.com/$repo" "$godot"
  rm -rf "$src/.git"
  mv "$src" "$godot/modules/gdsdecomp"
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
  # O --version do editor sai com 1 mesmo quando imprime a versão.
  local ver
  ver=$("$dest/godot" --headless --version 2>&1 || true)
  echo "$ver" | tail -n 3
  grep -qi 'godot\|re tools' <<<"$ver"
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
    -DENABLE_LTO=OFF -DBUILD_TESTING=OFF -DBUILD_TESTS=OFF -DBUILD_FEXCONFIG=OFF -DENABLE_CCACHE=OFF \
    -DCMAKE_CXX_SCAN_FOR_MODULES=OFF
  ninja -C "$src/build" -j"$(nproc)"
  ninja -C "$src/build" install
  ls "$dest/bin"
  # O FEXInterpreter (e o FEXLoader) agora se chama FEX.
  local b
  for b in FEX FEXInterpreter FEXLoader FEXServer FEXRootFSFetcher FEXBash; do
    if [[ -x $dest/bin/$b ]]; then ln -sfn "$dest/bin/$b" "/opt/bin/$b"; fi
  done
  [[ -x $dest/bin/FEX || -x $dest/bin/FEXInterpreter ]]
  rm -rf "$src"
}

# ─── Repositórios novos ─────────────────────────────────────────────────────

# Os que entraram no repos.sh depois da bancada publicada: clonados aqui,
# vão no pacote dos complementos (o "Baixar o que falta" clona os mesmos).
addon_repos() {
  local r n=0
  for r in "${FULL_REPOS[@]}"; do
    [[ -e /opt/workbench/$r ]] && continue
    clone_repo "$r" "/opt/workbench/$r" || { echo "não clonei $r (${REPO_SOURCE[$r]:-$GITHUB_OWNER/$r})"; return 1; }
    git -C "/opt/workbench/$r" log -1 --format="$r %h %s"
    n=$((n + 1))
  done
  echo "repositórios novos: $n"
}

# ─── WAP32: Claw, Gruntz, Get Medieval ──────────────────────────────────────

# libwap32 lê e grava os formatos do motor WAP32 (.WWD dos níveis...). A
# biblioteca, os headers e o wwd2html (o nível em HTML) em /opt/bench/libwap32.
addon_libwap32() {
  need_repo libwap32
  local src dest=$BENCH/libwap32
  src=$(scratch_copy libwap32)
  # Apóstrofo tipográfico num #error, que o g++ recusa em C++11 mesmo sem usar.
  sed -i "s/two’s complement/twos complement/" "$src/include/wap32/common.h"
  # Sem -DNDEBUG: os testes são assert.
  cmake -S "$src" -B "$src/_build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE=-O2 \
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_SKIP_BUILD_RPATH=ON
  ninja -C "$src/_build"
  (cd "$src/tests/wwd_files" && LD_LIBRARY_PATH=$src/_build "$src/_build/tests/test_wwd" RETAIL01_nocompress.WWD)
  rm -rf "$dest"
  mkdir -p "$dest/lib"
  cp -a "$src/include" "$src/tools" "$dest/"
  cp "$src/_build/libwap32.so" "$dest/lib/"
  # O pywap32 abre a biblioteca por um caminho de macOS.
  sed -i "s#'../../build/Release/libwap32.dylib'#'../../lib/libwap32.so'#" "$dest/tools/wwd2html/pywap32.py"
  /opt/venv/bin/python3 -m pip install -q cffi mako
  fix_venv_shebangs
  wrapper wwd2html '[ $# -ge 1 ] || { echo "uso: wwd2html NIVEL.WWD [SAIDA.html]  (o HTML usa as imagens em CLAW/, extraídas do CLAW.REZ)" >&2; exit 2; }
in=$(realpath "$1"); out=$(realpath -m "${2:-${1%.*}.html}")
cd '"$dest"'/tools/wwd2html && exec /opt/venv/bin/python3 wwd2html.py -o "$out" "$in"'
  wwd2html "$src/tests/wwd_files/RETAIL01.WWD" /tmp/retail01.html
  [[ -s /tmp/retail01.html ]]
  rm -rf "$src" /tmp/retail01.html
}

# OpenClaw: o Captain Claw reescrito em C++ com SDL2. Precisa do CLAW.REZ do
# jogo original (não vem aqui); o openclaw roda numa pasta com ele.
addon_openclaw() {
  need_repo OpenClaw
  local src dest=$BENCH/openclaw f
  src=$(scratch_copy OpenClaw)
  cmake -S "$src" -B "$src/_build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_VERSION_MINIMUM=3.5
  ninja -C "$src/_build" -j"$(nproc)"
  rm -rf "$dest"
  mkdir -p "$dest"
  install -m 755 "$src/Build_Release/openclaw" "$dest/openclaw"
  strip "$dest/openclaw"
  for f in ASSETS.ZIP clacon.ttf console02.tga config.xml MENU.xml SAVES.XML startup_commands.txt; do
    cp "$src/Build_Release/$f" "$dest/"
  done
  wrapper openclaw 'dir=$(realpath "${1:-.}")
[ -f "$dir/CLAW.REZ" ] || { echo "uso: openclaw [PASTA]  (a PASTA precisa do CLAW.REZ do Captain Claw original; é ali que ficam config e saves)" >&2; exit 2; }
[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || echo "openclaw: precisa de um servidor X (DISPLAY), como o Termux:X11" >&2
for f in ASSETS.ZIP clacon.ttf console02.tga config.xml MENU.xml SAVES.XML startup_commands.txt; do
  [ -e "$dir/$f" ] || cp "'"$dest"'/$f" "$dir/"
done
cd "$dir" && exec '"$dest"'/openclaw "$@"'
  if ldd "$dest/openclaw" | grep 'not found'; then return 1; fi
  rm -rf "$src"
}

# Smacker (.smk, os vídeos dos jogos WAP32 e de muitos outros dos anos 90):
# libsmacker (smk2avi, smk-dump) e o smk em Rust (smk-extract: quadros e áudio).
addon_smacker() {
  need_repo libsmacker
  need_repo smk
  local src dest=$BENCH/smacker
  src=$(scratch_copy libsmacker)
  rm -rf "$dest"
  (cd "$src" && autoreconf -fi && ./configure --prefix="$dest" && make -j"$(nproc)" && make install)
  mkdir -p "$dest/bin"
  # driver e smk2avi são noinst: o libtool deixa o binário de verdade em .libs.
  install -m 755 "$src/.libs/smk2avi" "$dest/bin/smk2avi"
  install -m 755 "$src/.libs/driver" "$dest/bin/smk-dump"
  lib_wrapper smk2avi "$dest"
  lib_wrapper smk-dump "$dest"
  rm -rf "$src"
  src=$(scratch_copy smk)
  (cd "$src" && cargo build --release --example extract)
  install -m 755 "$CARGO_TARGET_DIR/release/examples/extract" "$dest/bin/smk-extract"
  wrapper smk-extract "[ \$# -ge 1 ] || { echo 'uso: smk-extract VIDEO.smk [PASTA]' >&2; exit 2; }
exec $dest/bin/smk-extract \"\$@\""
  rm -rf "$src" "$CARGO_TARGET_DIR"
  if LD_LIBRARY_PATH=$dest/lib ldd "$dest/bin/smk2avi" | grep 'not found'; then return 1; fi
  [[ -x $dest/bin/smk-extract && -f $dest/lib/libsmacker.so ]]
}

# Os binários do libsmacker acham a libsmacker.so pelo LD_LIBRARY_PATH do wrapper.
lib_wrapper() { # nome destino
  wrapper "$1" "LD_LIBRARY_PATH=$2/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH} exec $2/bin/$1 \"\$@\""
}

# cnc-ddraw: o ddraw.dll que troca o DirectDraw dos jogos antigos por
# OpenGL/GDI, feito para o Wine (no winlator também). É uma DLL de Windows
# x86: o mingw-w64 a compila aqui; ela não roda no Linux, vai para o Wine.
addon_cncddraw() {
  need_repo cnc-ddraw
  local src dest=$BENCH/cnc-ddraw
  src=$(scratch_copy cnc-ddraw)
  command -v i686-w64-mingw32-gcc >/dev/null || { echo "sem i686-w64-mingw32-gcc (etapa apt)"; return 1; }
  make -C "$src" -j"$(nproc)"
  rm -rf "$dest"
  mkdir -p "$dest"
  cp "$src/ddraw.dll" "$dest/"
  [[ -f $src/ddraw.ini ]] && cp "$src/ddraw.ini" "$dest/"
  cat >"$dest/LEIA-ME.txt" <<'TXT'
cnc-ddraw (ddraw.dll para Windows x86, compilado com o mingw-w64)

No Wine ou no winlator: copie ddraw.dll (e o ddraw.ini, se quiser ajustar) para
a pasta do .exe do jogo e force a DLL nativa:
    WINEDLLOVERRIDES="ddraw=n,b" wine JOGO.exe
No winlator: Container > Wine Configuration > Libraries, ddraw como "native".
TXT
  # O file do Debian 13 escreve "Intel i386"; os mais antigos, "Intel 80386".
  file "$dest/ddraw.dll" | grep -Eq 'PE32 .*Intel (80386|i386)'
  rm -rf "$src"
}

# ─── Descompactadores ───────────────────────────────────────────────────────

# unpackerr (extrai o que os *arr baixam) e o xt, o extrator de linha de
# comando da mesma biblioteca (xtractr, que recusa entradas fora da pasta).
addon_unpackerr() {
  need_repo unpackerr
  need_repo xt
  local r src dest=$BENCH/unpackerr
  rm -rf "$dest"
  mkdir -p "$dest/bin"
  export GOMODCACHE=/tmp/go-mod GOCACHE=/tmp/go-cache
  for r in unpackerr xt; do
    src=$(scratch_copy "$r")
    (cd "$src" && go build -trimpath -o "$dest/bin/$r" .)
    rm -rf "$src"
    ln -sfn "$dest/bin/$r" "/opt/bin/$r"
  done
  rm -rf /tmp/go-mod /tmp/go-cache
  unpackerr --help 2>&1 | head -3 || true
  xt --help 2>&1 | head -3 || true
  [[ -x $dest/bin/unpackerr && -x $dest/bin/xt ]]
}

addon_ouch() {
  need_repo ouch
  local src dest=$BENCH/ouch
  src=$(scratch_copy ouch)
  # O rust-toolchain.toml fixa uma versão: o stable da bancada evita baixar
  # outro toolchain para dentro do pacote.
  (cd "$src" && RUSTUP_TOOLCHAIN=stable cargo build --release --locked)
  rm -rf "$dest"
  mkdir -p "$dest/bin"
  install -m 755 "$CARGO_TARGET_DIR/release/ouch" "$dest/bin/"
  ln -sfn "$dest/bin/ouch" /opt/bin/ouch
  rm -rf "$src" "$CARGO_TARGET_DIR"
  ouch --version
}

# patool: uma interface para dezenas de formatos, chamando os programas da
# bancada (7zz, bsdtar, unzip...).
addon_patool() {
  need_repo patool
  local dest=$BENCH/patool src
  src=$(scratch_copy patool)
  rm -rf "$dest"
  /opt/venv/bin/python3 -m venv "$dest"
  "$dest/bin/python3" -m pip install -q "$src"
  rm -rf "$src"
  wrapper patool "exec $dest/bin/patool \"\$@\""
  patool version
}

# 7-Zip oficial (7zz, com RAR, APFS, VHD...), o makefile de ARM64 do projeto.
addon_7zip() {
  need_repo 7zip
  local src dest=$BENCH/7zip
  src=$(scratch_copy 7zip)
  make -C "$src/CPP/7zip/Bundles/Alone2" -f ../../cmpl_gcc_arm64.mak -j"$(nproc)"
  rm -rf "$dest"
  mkdir -p "$dest/bin"
  install -m 755 "$(find "$src/CPP/7zip/Bundles/Alone2" -type f -name 7zz | head -1)" "$dest/bin/7zz"
  ln -sfn "$dest/bin/7zz" /opt/bin/7zz
  rm -rf "$src"
  # sed lê a lista inteira: com head, o 7zz morre de SIGPIPE e o pipefail derruba o passo.
  7zz i | sed -n 1,4p
}

# libarchive: bsdtar, bsdcpio, bsdcat e bsdunzip.
addon_libarchive() {
  need_repo libarchive
  local src dest=$BENCH/libarchive b
  src=$(scratch_copy libarchive)
  rm -rf "$dest"
  cmake -S "$src" -B "$src/_build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" \
    -DENABLE_TEST=OFF -DCMAKE_INSTALL_RPATH="$dest/lib"
  ninja -C "$src/_build" -j"$(nproc)"
  ninja -C "$src/_build" install
  for b in bsdtar bsdcpio bsdcat bsdunzip; do
    [[ -x $dest/bin/$b ]] && ln -sfn "$dest/bin/$b" "/opt/bin/$b"
  done
  rm -rf "$src"
  bsdtar --version
}

# minizip-ng: o minizip (zip com AES, zstd, lzma, bzip2) e a biblioteca.
addon_minizip() {
  need_repo minizip-ng
  local src dest=$BENCH/minizip-ng
  src=$(scratch_copy minizip-ng)
  rm -rf "$dest"
  cmake -S "$src" -B "$src/_build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" \
    -DMZ_BUILD_TESTS=ON -DMZ_COMPAT=OFF -DMZ_FETCH_LIBS=ON
  ninja -C "$src/_build" -j"$(nproc)"
  ninja -C "$src/_build" install
  mkdir -p "$dest/bin"
  install -m 755 "$src/_build/minizip" "$dest/bin/minizip"
  ln -sfn "$dest/bin/minizip" /opt/bin/minizip
  rm -rf "$src"
  minizip -h 2>&1 | head -2
}

# zip4j e Apache Commons Compress: bibliotecas Java (os .jar e as dependências
# em /opt/bench/java-archive). commons-compress-list lista um arquivo pelo
# Lister do próprio Commons Compress.
addon_javaarchive() {
  need_repo zip4j
  need_repo commons-compress
  local dest=$BENCH/java-archive src jar
  export JAVA_HOME
  JAVA_HOME=$(jdk21_home)
  local mvn=(mvn -B -q -Dmaven.repo.local=/tmp/m2 -DskipTests)
  rm -rf "$dest"
  mkdir -p "$dest/lib"
  src=$(scratch_copy zip4j)
  (cd "$src" && "${mvn[@]}" package)
  jar=$(find "$src/target" -maxdepth 1 -name 'zip4j-*.jar' ! -name '*-sources.jar' ! -name '*-javadoc.jar' | head -1)
  cp "$jar" "$dest/"
  rm -rf "$src"
  src=$(scratch_copy commons-compress)
  (cd "$src" && "${mvn[@]}" -Drat.skip -Djapicmp.skip -Danimal.sniffer.skip -Dmaven.javadoc.skip -Dcyclonedx.skip -Dspdx.skip \
    -Dmaven.source.skip package &&
    "${mvn[@]}" dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory="$dest/lib")
  jar=$(find "$src/target" -maxdepth 1 -name 'commons-compress-*.jar' ! -name '*-sources.jar' ! -name '*-tests.jar' ! -name '*-test-sources.jar' ! -name '*-javadoc.jar' | head -1)
  cp "$jar" "$dest/"
  rm -rf "$src" /tmp/m2
  chmod 644 "$dest"/*.jar "$dest"/lib/*.jar
  wrapper commons-compress-list "[ \$# -ge 1 ] || { echo 'uso: commons-compress-list ARQUIVO [FORMATO]' >&2; exit 2; }
exec java -cp '$dest/*:$dest/lib/*' org.apache.commons.compress.archivers.Lister \"\$@\""
  ls "$dest" "$dest/lib"
}

# extrair: descompacta qualquer formato numa pasta, recusando Zip Slip (nada
# sai da pasta, nem por link) e bomba de descompressão (limite de tamanho).
addon_extrair() {
  local dest=$BENCH/extrair t=/tmp/extrair-teste
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  install -m 755 "$HERE/extrair.py" "$dest/extrair.py"
  wrapper extrair "exec /opt/venv/bin/python3 -I $dest/extrair.py \"\$@\""
  # Um zip com "../" tem de ser recusado, e um normal, extraído.
  /opt/venv/bin/python3 -I - "$t" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1] + "/ok.zip", "w") as z:
    z.writestr("a/b.txt", "ok")
with zipfile.ZipFile(sys.argv[1] + "/mal.zip", "w") as z:
    z.writestr("../fora.txt", "mal")
PY
  extrair "$t/ok.zip" "$t/ok"
  [[ -f $t/ok/a/b.txt ]]
  if extrair "$t/mal.zip" "$t/mal"; then echo "o zip com ../ não foi recusado"; return 1; fi
  [[ ! -e $t/fora.txt && ! -e $t/mal ]]
  rm -rf "$t"
}

# motor: identifica um arquivo (APK, jogos Unity, Godot, GameMaker, Ren'Py,
# Clickteam, SWF, pacotes...) e roda a receita da bancada para ele, sem IA.
# O app também traz o motor.py e o grava aqui quando o dele é mais novo.
addon_motor() {
  local dest=$BENCH/motor t=/tmp/motor-teste
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  # Um por um: a chave da peça só vê os arquivos escritos por extenso.
  install -m 755 "$HERE/motor.py" "$dest/"
  install -m 644 "$HERE/nucleo.py" "$HERE/esforco.py" "$HERE/diario.py" "$HERE/identidade.py" "$HERE/receitas.py" "$HERE/fontes.py" "$HERE/documentos.py" "$HERE/destinos.py" "$HERE/modulos.py" \
    "$HERE/provas.py" "$HERE/plano.py" "$HERE/formatos.py" "$HERE/apk.py" "$HERE/jogos.py" "$HERE/windows.py" "$HERE/pacotes.py" "$HERE/antigos.py" "$HERE/abridores.py" "$HERE/limpa.py" "$HERE/clone.py" "$HERE/porte.py" "$HERE/idioma.py" "$HERE/textos.py" "$HERE/textos_jogos.py" "$HERE/textos_pacotes.py" "$HERE/textos_godot.py" "$HERE/textos_unity.py" "$HERE/traducao.py" "$HERE/traducao.lua" "$HERE/cerebro.py" "$HERE/cerebro.pesos" \
    "$HERE/compat.h" "$HERE/console.html" "$HERE/modelo-web.apk" "$HERE/injetor.dex" "$dest/"
  wrapper motor "exec /opt/venv/bin/python3 -I $dest/motor.py \"\$@\""
  # A memória e a chave de assinatura desta prova não podem ir para o celular.
  export MOTOR_CEREBRO=$t/memoria MOTOR_CHAVE=$t/chave.json
  motor --versao
  motor receitas >/dev/null
  motor cerebro | grep -q 'olho, medico'
  # Amostras feitas na hora: um .rpa, um APK Unity IL2CPP, um programa em C, uma
  # página e um arquivo escondido em base64.
  /opt/venv/bin/python3 -I - "$t" <<'EOF'
import base64, os, pickle, sys, zipfile, zlib
t = sys.argv[1]
corpo = bytearray(b"\0" * 34)
off = len(corpo)
corpo += b"conteudo"
indice = len(corpo)
corpo += zlib.compress(pickle.dumps({"game/a.txt": [(off ^ 7, 8 ^ 7, b"")]}, protocol=2))
corpo[:34] = b"RPA-3.0 %016x %08x\n" % (indice, 7)
open(os.path.join(t, "a.rpa"), "wb").write(corpo)
with zipfile.ZipFile(os.path.join(t, "jogo.apk"), "w") as z:
    z.writestr("AndroidManifest.xml", b"")
    z.writestr("classes.dex", b"dex")
    z.writestr("lib/arm64-v8a/libil2cpp.so", b"elf")
    z.writestr("assets/bin/Data/Managed/Metadata/global-metadata.dat", b"meta")
open(os.path.join(t, "soma.c"), "w").write('#include <stdio.h>\nint main(void){int a,b;scanf("%d %d",&a,&b);printf("soma %d\\n",a+b);return 0;}\n')
with zipfile.ZipFile(os.path.join(t, "pagina.zip"), "w") as z:
    z.writestr("index.html", "<!doctype html><title>Prova</title><h1>oi</h1>")
open(os.path.join(t, "escondido.txt"), "wb").write(base64.b64encode(open(os.path.join(t, "pagina.zip"), "rb").read()))
EOF
  motor "$t/a.rpa" --saida "$t/rpa" >/dev/null
  [[ $(cat "$t/rpa/renpy/game/a.txt") == conteudo ]]
  motor identificar "$t/jogo.apk" --json | grep -q '"motor_jogo": "unity_il2cpp"'
  motor "$t/jogo.apk" --saida "$t/apk" --sem-reempacotar --eventos >"$t/eventos.txt"
  grep -q '^MOTOR {"ev": "fim"' "$t/eventos.txt"
  [[ -f $t/apk/unity/libil2cpp.so && -f $t/apk/RELATORIO.txt ]]
  motor converter "$t/pagina.zip" --para apk --saida "$t/pagina" >/dev/null
  apksigner verify --min-sdk-version 24 "$t"/pagina/pronto/*.apk
  # Sem o zig (a etapa dele pode falhar) o motor sai assim mesmo.
  if [[ -x /opt/bin/zig ]]; then
    motor converter "$t/soma.c" --para linux --saida "$t/soma" >/dev/null
    unzip -q -o "$t"/soma/pronto/*.zip -d "$t/soma/rodar"
    chmod 755 "$t"/soma/rodar/*-arm64
    [[ $(uname -m) != aarch64 || $(echo 2 3 | "$t"/soma/rodar/*-arm64) == *'soma 5'* ]]
  fi
  motor "$t/escondido.txt" --saida "$t/escondido" >/dev/null
  find "$t/escondido/achados" -type f | grep -q .
  motor ferramentas
  unset MOTOR_CEREBRO MOTOR_CHAVE
  rm -rf "$t"
}

# ─── Dumper-7 ───────────────────────────────────────────────────────────────

# Dumper-7: gera o SDK (classes, structs, offsets, .usmap) de um jogo Unreal
# de dentro do processo do jogo. O port do fork compila a libDumper-7.so para
# Android (com o clang do Debian e o sysroot do NDK) e para Linux ARM64; os
# self-tests (leitor de ELF, decodificação AArch64, tabelas de nomes, .ini)
# rodam aqui mesmo: o do Android é estático e roda no kernel Linux.
addon_dumper7() {
  local src dest=$BENCH/dumper7 ndk=/tmp/dumper7-ndk zip=/tmp/dumper7-ndk.zip b lib exports
  src=$(scratch_copy Dumper-7)
  git -C /opt/workbench/Dumper-7 fetch -q --depth 1 origin "$DUMPER7_BRANCH:$DUMPER7_BRANCH" ||
    echo "AVISO: o clone da bancada não recebeu o branch $DUMPER7_BRANCH"
  fetch "https://dl.google.com/android/repository/android-ndk-$DUMPER7_NDK-linux.zip" "$zip"
  sha_check "$DUMPER7_NDK_SHA256" "$zip"
  rm -rf "$ndk"
  mkdir -p "$ndk"
  local prebuilt=android-ndk-$DUMPER7_NDK/toolchains/llvm/prebuilt/linux-x86_64
  unzip -q "$zip" "$prebuilt/sysroot/*" "$prebuilt/lib/clang/*" -d "$ndk" \
    -x "$prebuilt/sysroot/usr/lib/arm-linux-androideabi/*" "$prebuilt/sysroot/usr/lib/i686-linux-android/*" \
    "$prebuilt/sysroot/usr/lib/x86_64-linux-android/*" "$prebuilt/sysroot/usr/lib/riscv64-linux-android/*"
  rm -f "$zip"

  cmake -S "$src" -B "$src/build-android" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_TOOLCHAIN_FILE="$src/cmake/AndroidSystemClang.cmake" -DANDROID_NDK="$ndk/android-ndk-$DUMPER7_NDK" \
    -DCMAKE_EXE_LINKER_FLAGS=-static -DDUMPER7_BUILD_LINUX_SELFTEST=ON
  cmake --build "$src/build-android" -j"$(nproc)"
  cmake -S "$src" -B "$src/build-linux" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DDUMPER7_BUILD_LINUX_SELFTEST=ON
  cmake --build "$src/build-linux" -j"$(nproc)"
  rm -rf "$ndk"

  (cd /tmp && "$src/build-android/Dumper-7-SelfTest")
  (cd /tmp && DUMPER7_SELFTEST_LIBC=libc.so.6 "$src/build-linux/Dumper-7-SelfTest")
  for b in build-android build-linux; do
    lib=$src/$b/libDumper-7.so
    file "$lib"
    # A biblioteca entra no processo do jogo: só o Dumper7Start pode ficar visível.
    exports=$(readelf --dyn-syms -W "$lib" | awk '$5 == "GLOBAL" && $7 != "UND" { print $8 }')
    [[ $exports == Dumper7Start ]] || { echo "símbolos exportados por $b: $exports"; return 1; }
  done
  readelf -d "$src/build-android/libDumper-7.so" | grep NEEDED

  rm -rf "$dest"
  mkdir -p "$dest/android-arm64" "$dest/linux-arm64"
  install -m 755 "$src/build-android/libDumper-7.so" "$dest/android-arm64/"
  install -m 755 "$src/build-linux/libDumper-7.so" "$dest/linux-arm64/"
  cp -r "$src/Loaders" "$src/Android.md" "$dest/"
  chmod 755 "$dest/Loaders/Android/dumper7-android.sh"
  {
    echo "Dumper-7 para Android e Linux ($(git -C "$src" log -1 --format='%h %cs'), branch $DUMPER7_BRANCH)"
    cat <<'TXT'

Gera o SDK de um jogo Unreal Engine (UE4/UE5) de dentro do processo do jogo:
classes, structs, enums e offsets (CppSDK), o mapeamento .usmap (FModel,
CUE4Parse), Dumpspace e IDAMappings.

  android-arm64/libDumper-7.so        jogos Android (arm64-v8a, Android 7+)
  linux-arm64/libDumper-7.so          jogos de Linux ARM64
  Loaders/Frida/dumper7.js            carrega no jogo pelo Frida (celular com root + PC)
  Loaders/Android/dumper7-android.sh  copia para a pasta do jogo (adb + root) e traz o resultado
  Android.md                          o guia completo (em inglês)

Sem root, a Mesa faz sozinha: abra o APK do jogo na tela Mesa e escolha "APK
com o Dumper-7" (no terminal: motor jogo.apk --para dumper7). Sai um APK do
mesmo jogo, já assinado, que carrega a biblioteca ao abrir. Desinstale o
original, instale esse e entre numa partida: o dump começa quando o jogo
completa 60 s aberto (StartupDelay no Dumper-7.ini).

O resultado aparece em Download/Dumper-7/<pacote> (se o Android não deixar,
em Android/data/<pacote>/files/Dumper-7), com o Dumper-7.log; no logcat, a tag
é Dumper-7.
TXT
  } >"$dest/LEIA-ME.txt"
  ls -la "$dest" "$dest/android-arm64" "$dest/linux-arm64"
  rm -rf "$src"
}

install_addons
