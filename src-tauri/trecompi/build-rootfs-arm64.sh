#!/usr/bin/env bash
# Gera o Debian 13 (trixie) ARM64 que o Trecompi embarca, nativo, sem QEMU:
# roda num host aarch64 (runner ubuntu-24.04-arm do GitHub, Linux ARM, Mac
# Apple Silicon) com Docker.
#
#   build-rootfs-arm64.sh [--out DIR] [--repo-dir NOME=CAMINHO]...
#                         [--allow-missing NOME]... [--allow-emulation] [--full]
#
#   --out DIR            onde gravar o resultado (padrão: ./rootfs-out)
#   --full               bancada completa: todos os repositórios da lista de
#                        recompilação (com .git, clone raso) e as ferramentas
#                        compiladas ou baixadas para ARM64 (rootfs/full.sh);
#                        sai em partes de até 1900 MiB com um manifesto JSON
#   --repo-dir N=DIR     usa um checkout local como /opt/workbench/N (é assim
#                        que entram os repositórios privados; o .git sai)
#   --allow-missing N    não falha se N (de --repo-dir) não foi dado
#   --allow-emulation    aceita host não-ARM (Docker com binfmt/QEMU)
#
# Variáveis: PBS_TAG (release do python-build-standalone, padrão: a mais
# recente), PBS_PYTHON (3.12), JAVA_VERSION (21, cai para 17 se faltar),
# COLAB_CLI_VERSION (0.8.1), APKTOOL_VERSION (2.9.3), UBER_VERSION (1.3.0),
# IMAGE (debian:trixie-slim), GITHUB_TOKEN (opcional, só para a API).
# Com --full: FULL_STEPS (etapas do rootfs/full.sh; padrão: todas) e
# WORKBENCH_TOKEN (opcional: clona os repositórios privados da lista; o token
# só vai no ambiente do git, nunca para o .git/config).
#
# Saída em DIR:
#   debian-trixie-arm64.tar.zst          zstd -9 --long=26 (janela 64 MiB)
#   debian-trixie-arm64.tar.zst.sha256
#   debian-trixie-arm64.version          16 hex do sha256 (o trecompi.version)
#   debian-trixie-arm64.manifest.txt     versões, commits e verificações
#
# Com --full, em vez do .tar.zst:
#   debian-trixie-arm64-full.tar.zst.part-00 …   o mesmo tar.zst fatiado
#   debian-trixie-arm64-full.manifest.json       partes, tamanhos e sha256
#   debian-trixie-arm64-full.manifest.txt        e debian-trixie-arm64-full.status.txt
# O app importa essas partes (Linux → Bancada completa).
#
# Depois: prepare-android-assets.sh --rootfs DIR/debian-trixie-arm64.tar.zst
#
# Por dentro o script roda de novo no container com --inside: instala os
# pacotes, o Python, o colab, as ferramentas e a bancada e roda o doctor.sh.
# O container vira tar com `docker export`, e rootfs/finalize_rootfs.py ajusta
# /etc e confere symlinks, arquiteturas e segredos.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
NAME=debian-trixie-arm64
MAX_WINDOW=$((64 << 20))

IMAGE=${IMAGE:-debian:trixie-slim}
PBS_TAG=${PBS_TAG:-latest}
PBS_PYTHON=${PBS_PYTHON:-3.12}
JAVA_VERSION=${JAVA_VERSION:-21}
COLAB_CLI_VERSION=${COLAB_CLI_VERSION:-0.8.1}
APKTOOL_VERSION=${APKTOOL_VERSION:-2.9.3}
UBER_VERSION=${UBER_VERSION:-1.3.0}

# Repositórios públicos da bancada; os privados entram com --repo-dir.
GITHUB_OWNER=Laramaoiac
PUBLIC_REPOS=(PortBridge claude-skills GhidraMCP IPA-Decrypt ipadecrypt fairplay-decrypt FairPlayed
  unfair carutil ipa-metadata AnacondaDecompiler blutter hermes-dec)

# Bancada completa: a lista do regen-repo-archives (antigravity-workbench-backup)
# mais o claude-skills. bancada-workbench-apk e antigravity-workbench-backup
# entram com --repo-dir (ou, no celular, vêm do Linux que já está lá).
FULL_REPOS=(
  Anaconda AnacondaDecompiler CTFAK CTFAK2.0 NebulaFD SourceExplorer
  Cpp2IL Il2CppDumper AssetRipper gdsdecomp UndertaleModTool Dumper-7 ILSpy hermes-dec blutter
  jadx Apktool AntiSplit-M asar
  IPA-Decrypt ipadecrypt fairplay-decrypt FairPlayed unfair carutil ipa-metadata ipsw
  ghidra GhidraMCP radare2 rea LIEF frida craft-anything
  N64Recomp Vajra PortBridge
  box64 FEX winlator darling touchHLE
  nuclearrt ruffle renpy love-android
  cargo-ndk xbuild SDL tauri capacitor cordova-android bubblewrap buildozer briefcase python-for-android
  uber-apk-signer locally-uncensored claude-skills
)
# Privados: só com WORKBENCH_TOKEN; sem ele ficam de fora sem falhar.
FULL_PRIVATE=(pbdump.cpp zorbie-engine-kt android-compose-template antigravity-workbench-backup)
# Clonados com submódulos (o build do N64Recomp precisa; o love-android é modelo).
SUBMODULE_REPOS=(N64Recomp love-android)
# Branch que a bancada usa quando não é a padrão.
declare -A REPO_BRANCH=([locally-uncensored]=trecompi-studio)

# Symlinks quebrados conhecidos nos repositórios: caminho=novo-alvo ou caminho=remove.
#   claude-skills renomeou research/dsh-deepread para research/deepread, que
#   .codex/skills/deepread já aponta; o link antigo ficou para trás.
LINK_FIXES=(
  "claude-skills/.codex/skills/dsh-deepread=remove"
)

log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'build-rootfs-arm64: %s\n' "$*" >&2; exit 1; }

# ═════════════════════════════════════════════════════════════════════════════
# Dentro do container (root, debian:trixie-slim arm64)
# ═════════════════════════════════════════════════════════════════════════════
inside() {
  export DEBIAN_FRONTEND=noninteractive
  [[ $(uname -m) == aarch64 ]] || die "o container não é aarch64 ($(uname -m))"
  [[ $(dpkg --print-architecture) == arm64 ]] || die "dpkg não é arm64"

  log "apt: pacotes"
  apt-get update -qq
  local java=openjdk-$JAVA_VERSION-jre-headless
  if ! apt-cache show "$java" >/dev/null 2>&1; then
    log "$java não existe no trixie, usando openjdk-17-jre-headless"
    java=openjdk-17-jre-headless
  fi
  local dns sevenzip
  dns=$(pick dnsutils bind9-dnsutils)
  sevenzip=$(pick p7zip-full 7zip)
  local pkgs=(
    ca-certificates openssl curl wget openssh-client "$dns" iputils-ping tzdata bash procps
    "$java"
    git build-essential cmake pkg-config unzip zip "$sevenzip" file binutils patchelf xz-utils zstd sqlite3
  )
  # zipalign nativo para o uber-apk-signer (o que vem no jar é x86-64).
  if apt-cache show zipalign >/dev/null 2>&1; then pkgs+=(zipalign); fi
  apt-get install -y -qq --no-install-recommends "${pkgs[@]}" >/dev/null
  update-ca-certificates >/dev/null
  # O OpenSSL do python-build-standalone procura /etc/ssl/cert.pem.
  ln -sf certs/ca-certificates.crt /etc/ssl/cert.pem

  install_python
  install_tools
  install_workbench
  if [[ ${FULL:-0} == 1 ]]; then
    # shellcheck source=rootfs/full.sh
    . "$B/rootfs/full.sh"
    install_full
  fi
  fix_links
  install_profile

  log "limpeza"
  apt-get clean
  rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/cache/debconf/*-old /root/.cache /tmp/* /var/tmp/* \
    /root/.npm /root/.dotnet /root/.nuget /root/.wget-hsts /root/.lesshst
  find /var/log -type f -name '*.log' -delete

  write_manifest
  log "doctor.sh"
  bash /opt/workbench/scripts/doctor.sh | tee -a /etc/trecompi-rootfs.manifest
  if [[ ${FULL:-0} == 1 ]]; then
    log "doctor-full.sh"
    bash /opt/workbench/scripts/doctor-full.sh | tee -a /etc/trecompi-rootfs.manifest || true
  fi
}

# Shebangs do pip fixos em /opt/venv/bin/python3 (ele grava o caminho do python3.12).
fix_venv_shebangs() {
  local f
  for f in /opt/venv/bin/*; do
    [[ -f $f && ! -L $f ]] || continue
    head -c 2 "$f" | grep -q '^#!' || continue
    sed -i '1s|^#!.*/python[0-9.]*$|#!/opt/venv/bin/python3|' "$f"
  done
}

# Repositórios clonados do GitHub como estão (públicos): nesses, symlinks
# quebrados e textos que parecem segredo são do próprio projeto.
public_tree() {
  local n
  [[ -f $B/public-trees.txt ]] || return 1
  while IFS= read -r n; do
    [[ -n $n && $1 == /opt/workbench/$n/* ]] && return 0
  done <"$B/public-trees.txt"
  return 1
}

# Primeiro nome que existe no apt (pacotes de transição podem sumir no trixie).
pick() {
  local p
  for p in "$@"; do
    apt-cache show "$p" >/dev/null 2>&1 && { echo "$p"; return; }
  done
  die "nenhum destes pacotes existe: $*"
}

install_python() {
  log "python-build-standalone $PBS_PYTHON ($PBS_TAG)"
  local base=https://github.com/astral-sh/python-build-standalone/releases tag=$PBS_TAG
  if [[ $tag == latest ]]; then
    tag=$(curl -fsSI "$base/latest" | tr -d '\r' | sed -n 's|^[Ll]ocation: .*/tag/||p')
    [[ -n "$tag" ]] || die "não achei a release mais recente do python-build-standalone (defina PBS_TAG)"
  fi
  local sums asset sha
  sums=$(curl -fsSL "$base/download/$tag/SHA256SUMS") || die "release $tag sem SHA256SUMS (defina outro PBS_TAG)"
  read -r sha asset < <(grep -E "  cpython-${PBS_PYTHON//./\\.}\.[0-9]+\+$tag-aarch64-unknown-linux-gnu-install_only_stripped\.tar\.gz$" <<<"$sums" | tail -1) ||
    die "release $tag não tem CPython $PBS_PYTHON aarch64 install_only_stripped"
  curl -fsSL "$base/download/$tag/${asset//+/%2B}" -o /tmp/python.tar.gz
  echo "$sha  /tmp/python.tar.gz" | sha256sum -c --quiet - || die "sha256 do $asset não confere"
  mkdir -p /opt/venv
  tar -xzf /tmp/python.tar.gz -C /opt/venv --strip-components=1
  rm /tmp/python.tar.gz
  ln -sf python3 /opt/venv/bin/python
  MANIFEST_EXTRA+="python=$asset sha256=$sha"$'\n'

  log "pip: google-colab-cli==$COLAB_CLI_VERSION keyrings.alt"
  /opt/venv/bin/python3 -m pip install -q --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
    "google-colab-cli==$COLAB_CLI_VERSION" keyrings.alt
  fix_venv_shebangs
  mkdir -p /root/.local/bin
  ln -sf /opt/venv/bin/colab /root/.local/bin/colab
  ln -sf /opt/venv/bin/colab /usr/local/bin/colab
  PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring \
    /opt/venv/bin/python3 -c 'import keyring, keyrings.alt.file; assert "Plaintext" in type(keyring.get_keyring()).__name__' ||
    die "keyrings.alt não carrega como backend do keyring"
}

install_tools() {
  log "apktool $APKTOOL_VERSION e uber-apk-signer $UBER_VERSION"
  mkdir -p /opt/tools
  curl -fsSL "https://github.com/iBotPeaches/Apktool/releases/download/v$APKTOOL_VERSION/apktool_$APKTOOL_VERSION.jar" \
    -o /opt/tools/apktool.jar
  curl -fsSL "https://github.com/patrickfav/uber-apk-signer/releases/download/v$UBER_VERSION/uber-apk-signer-$UBER_VERSION.jar" \
    -o /opt/tools/uber-apk-signer.jar
  local j
  for j in /opt/tools/apktool.jar /opt/tools/uber-apk-signer.jar; do
    unzip -tq "$j" >/dev/null || die "$j não é um jar válido"
    MANIFEST_EXTRA+="$(basename "$j") sha256=$(sha256sum "$j" | cut -d' ' -f1)"$'\n'
  done
  cat >/usr/local/bin/apktool <<'SH'
#!/bin/sh
exec java -jar /opt/tools/apktool.jar "$@"
SH
  cat >/usr/local/bin/uber-apk-signer <<'SH'
#!/bin/sh
# O zipalign embutido no jar é x86-64: usa o do Debian quando existe.
case " $* " in
  *" --zipAlignPath "*) ;;
  *) [ -x /usr/bin/zipalign ] && set -- --zipAlignPath /usr/bin/zipalign "$@" ;;
esac
exec java -jar /opt/tools/uber-apk-signer.jar "$@"
SH
  chmod 755 /usr/local/bin/apktool /usr/local/bin/uber-apk-signer
}

install_workbench() {
  log "bancada em /opt/workbench"
  mkdir -p /opt/workbench/scripts /opt/bin
  local d n
  for d in "$B/repos"/*/; do
    n=$(basename "$d")
    cp -a "$d" "/opt/workbench/$n"
    # Na completa os repositórios ficam inteiros, com .git (git pull funciona).
    [[ ${FULL:-0} == 1 ]] && continue
    # .git em qualquer nível; testes e docs só na raiz de cada repositório.
    find "/opt/workbench/$n" -name .git -prune -exec rm -rf {} +
    rm -rf "/opt/workbench/$n"/{tests,test,docs}
  done
  chown -R root:root /opt/workbench
  install -m 644 "$B/rootfs/env.sh" /opt/workbench/scripts/env.sh
  install -m 755 "$B/rootfs/doctor.sh" /opt/workbench/scripts/doctor.sh
  if [[ ${FULL:-0} == 1 ]]; then
    install -m 755 "$B/rootfs/doctor-full.sh" /opt/workbench/scripts/doctor-full.sh
  fi

  # Ajudantes da bancada do desktop, com os caminhos do Debian embarcado.
  # O bootstrap_workbench.sh fica só no repositório: instala pacotes x86-64
  # com sudo apt e não serve aqui.
  local src=/opt/workbench/antigravity-workbench-backup/bin f
  if [[ -d $src ]]; then
    for f in "$src"/*; do
      [[ -f $f ]] || continue
      sed -e 's|/home/antigravity/tools/env\.sh|/opt/workbench/scripts/env.sh|g' \
        -e 's|/home/antigravity/tools/android-bin|/usr/local/bin|g' \
        -e 's|/home/antigravity/tools/bin|/opt/workbench/scripts|g' \
        -e 's|/home/antigravity/tools|/opt/workbench|g' \
        -e 's|/home/antigravity/work|/workspace|g' \
        -e 's|/home/antigravity/\.secrets|/root/.secrets|g' \
        -e 's|/home/antigravity/app-android|/opt/workbench/bancada-workbench-apk|g' \
        "$f" >"/opt/workbench/scripts/$(basename "$f")"
      chmod 755 "/opt/workbench/scripts/$(basename "$f")"
    done
    if grep -l /home/antigravity /opt/workbench/scripts/* >/dev/null 2>&1; then
      log "aviso: ainda citam /home/antigravity: $(grep -l /home/antigravity /opt/workbench/scripts/* | xargs -n1 basename | tr '\n' ' ')"
    fi
  fi
}

fix_links() {
  log "symlinks da bancada"
  local fix path target link
  # Na completa os repositórios têm .git: mexer nos links deixaria o git sujo.
  [[ ${FULL:-0} == 1 ]] && LINK_FIXES=()
  for fix in "${LINK_FIXES[@]}"; do
    path=/opt/workbench/${fix%%=*} target=${fix#*=}
    [[ -L $path && ! -e $path ]] || continue
    if [[ $target == remove ]]; then
      rm -f "$path"
    else
      ln -sfn "$target" "$path"
    fi
    log "  $path -> ${target}"
  done
  # Links absolutos para o desktop: viram relativos quando o alvo existe aqui.
  while IFS= read -r -d '' link; do
    public_tree "$link" && continue
    target=$(readlink "$link")
    local mapped=${target/#\/home\/antigravity\/tools/\/opt\/workbench}
    mapped=${mapped/#\/home\/antigravity\/work/\/workspace}
    if [[ $mapped != "$target" && -e $mapped ]]; then
      ln -sfn "$(realpath --relative-to="$(dirname "$link")" "$mapped")" "$link"
      log "  $link: $target -> $(readlink "$link")"
    fi
  done < <(find /opt/workbench -type l -lname '/home/*' -print0)
  local broken="" line
  while IFS= read -r -d '' link; do
    public_tree "$link" && continue
    line="$link -> $(readlink "$link")"
    broken+=$line$'\n'
  done < <(find /opt /root/.local /usr/local -xtype l -print0)
  [[ -z $broken ]] && return
  if [[ ${FULL:-0} == 1 ]]; then
    log "aviso: symlinks quebrados fora dos repositórios:"$'\n'"$broken"
    printf 'aviso   symlink quebrado: %s\n' "${broken%$'\n'}" >>/opt/workbench/STATUS.txt
  else
    die "symlinks quebrados:"$'\n'"$broken"
  fi
}

install_profile() {
  # bash -l lê o /etc/profile, que no root zera o PATH: o env.sh repõe.
  cat >/etc/profile.d/trecompi-workbench.sh <<'SH'
. /opt/workbench/scripts/env.sh
SH
}

write_manifest() {
  local m=/etc/trecompi-rootfs.manifest
  {
    echo "built=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "image=$IMAGE"
    echo "debian=$(cat /etc/debian_version)"
    echo "arch=$(dpkg --print-architecture)"
    printf '%s' "$MANIFEST_EXTRA"
    echo "colab=$(/opt/venv/bin/python3 -m pip show google-colab-cli 2>/dev/null | sed -n 's/^Version: //p')"
    echo "keyrings.alt=$(/opt/venv/bin/python3 -m pip show keyrings.alt 2>/dev/null | sed -n 's/^Version: //p')"
    dpkg-query -W -f='${db:Status-Status} pkg ${Package}=${Version}\n' \
      'openjdk-*-jre-headless' git gcc cmake curl ca-certificates 2>/dev/null | sed -n 's/^installed //p' || true
    cat "$B/repos.txt"
  } >"$m"
}

# ═════════════════════════════════════════════════════════════════════════════
# No host
# ═════════════════════════════════════════════════════════════════════════════
host() {
  local out=./rootfs-out allow_emulation=0 full=0
  local -a repo_dirs=() allow_missing=()
  while (($#)); do
    case $1 in
      --out) out=${2:?}; shift ;;
      --repo-dir) repo_dirs+=("${2:?}"); shift ;;
      --allow-missing) allow_missing+=("${2:?}"); shift ;;
      --allow-emulation) allow_emulation=1 ;;
      --full) full=1 ;;
      -h | --help) sed -n '2,45p' "$0"; exit 0 ;;
      *) die "opção desconhecida: $1" ;;
    esac
    shift
  done
  command -v docker >/dev/null || die "docker não encontrado"
  for t in git zstd python3 sha256sum; do command -v "$t" >/dev/null || die "$t não encontrado"; done
  case $(uname -m) in
    aarch64 | arm64) ;;
    *) ((allow_emulation)) || die "host $(uname -m): rode num host ARM64 (ou --allow-emulation, com QEMU)" ;;
  esac

  mkdir -p "$out"
  out=$(cd "$out" && pwd)
  # Globais: o trap roda depois que host() já saiu.
  WORK=$(mktemp -d)
  CNAME=trecompi-rootfs-$$
  trap 'docker rm -f "$CNAME" >/dev/null 2>&1 || true; rm -rf "$WORK"' EXIT
  local work=$WORK cname=$CNAME
  mkdir -p "$work/repos" "$work/rootfs"
  cp "$0" "$work/build-rootfs-arm64.sh"
  cp "$HERE/rootfs/env.sh" "$HERE/rootfs/doctor.sh" "$HERE/rootfs/full.sh" "$HERE/rootfs/doctor-full.sh" "$work/rootfs/"
  : >"$work/repos.txt"
  : >"$work/public-trees.txt"
  export GIT_TERMINAL_PROMPT=0

  local r spec n dir sha
  if ((full)); then
    for r in "${FULL_REPOS[@]}"; do
      log "clonando $GITHUB_OWNER/$r"
      clone_repo "$r" "$work/repos/$r" || die "não consegui clonar $GITHUB_OWNER/$r"
      echo "repo $r=$(git -C "$work/repos/$r" rev-parse HEAD) ($(git -C "$work/repos/$r" rev-parse --abbrev-ref HEAD))" >>"$work/repos.txt"
      echo "$r" >>"$work/public-trees.txt"
    done
    for r in "${FULL_PRIVATE[@]}"; do
      if [[ -z ${WORKBENCH_TOKEN:-} ]] || [[ " ${repo_dirs[*]} " == *" $r="* ]]; then continue; fi
      log "clonando $GITHUB_OWNER/$r (privado)"
      if private_clone "$r" "$work/repos/$r"; then
        echo "repo $r=$(git -C "$work/repos/$r" rev-parse HEAD) (privado)" >>"$work/repos.txt"
      else
        log "aviso: $r não clonou com o WORKBENCH_TOKEN"
      fi
    done
  else
    for r in "${PUBLIC_REPOS[@]}"; do
      log "clonando $GITHUB_OWNER/$r"
      git clone -q --depth 1 "https://github.com/$GITHUB_OWNER/$r.git" "$work/repos/$r"
      echo "repo $r=$(git -C "$work/repos/$r" rev-parse HEAD)" >>"$work/repos.txt"
    done
  fi
  for spec in "${repo_dirs[@]}"; do
    n=${spec%%=*} dir=${spec#*=}
    [[ -d $dir ]] || die "--repo-dir $n: $dir não existe"
    sha=$(git -C "$dir" rev-parse HEAD 2>/dev/null || echo desconhecido)
    log "copiando $n ($sha)"
    mkdir -p "$work/repos/$n"
    tar -C "$dir" --exclude=.git -cf - . | tar -C "$work/repos/$n" -xf -
    echo "repo $n=$sha" >>"$work/repos.txt"
  done
  for n in "${allow_missing[@]}"; do
    [[ -d $work/repos/$n ]] || { log "aviso: $n ficou de fora"; echo "repo $n=AUSENTE" >>"$work/repos.txt"; }
  done
  if ((full)); then
    for n in "${FULL_PRIVATE[@]}"; do
      [[ -d $work/repos/$n ]] || grep -q "^repo $n=" "$work/repos.txt" || echo "repo $n=AUSENTE (privado)" >>"$work/repos.txt"
    done
    log "repositórios: $(du -sh "$work/repos" | cut -f1)"
    df -h "$work" >&2
  fi

  log "container $IMAGE (linux/arm64)"
  docker run --name "$cname" --platform linux/arm64 -v "$work:/build:ro" \
    -e PBS_TAG="$PBS_TAG" -e PBS_PYTHON="$PBS_PYTHON" -e JAVA_VERSION="$JAVA_VERSION" \
    -e COLAB_CLI_VERSION="$COLAB_CLI_VERSION" -e APKTOOL_VERSION="$APKTOOL_VERSION" \
    -e UBER_VERSION="$UBER_VERSION" -e IMAGE="$IMAGE" -e FULL="$full" -e FULL_STEPS="${FULL_STEPS:-}" \
    "$IMAGE" bash /build/build-rootfs-arm64.sh --inside

  if ((full)); then
    # O container já tem a sua cópia: os clones só ocupariam disco no export.
    rm -rf "$work/repos"
    host_output_full "$out" "$work" "$cname"
    return
  fi

  log "export + finalize_rootfs.py + zstd -9 --long=26"
  local tarzst=$out/$NAME.tar.zst
  docker export "$cname" | python3 -I "$HERE/rootfs/finalize_rootfs.py" 2>"$work/finalize.log" |
    zstd -q -9 --long=26 -T0 -f -o "$tarzst" || { cat "$work/finalize.log" >&2; die "finalize_rootfs.py falhou"; }
  cat "$work/finalize.log" >&2
  docker cp "$cname:/etc/trecompi-rootfs.manifest" "$out/$NAME.manifest.txt"
  cat "$work/finalize.log" >>"$out/$NAME.manifest.txt"

  log "conferindo $tarzst"
  zstd -tq "$tarzst" || die "zstd -t falhou"
  local window
  window=$(zstd -lv "$tarzst" 2>/dev/null | sed -n 's/^Window Size:.*(\([0-9]*\) B)$/\1/p' | sort -n | tail -1)
  [[ -n $window ]] || die "não consegui ler a janela do zstd"
  ((window <= MAX_WINDOW)) || die "janela zstd de $((window >> 20)) MiB, acima de 64 MiB"
  sha=$(sha256sum "$tarzst" | cut -d' ' -f1)
  echo "$sha  $NAME.tar.zst" >"$tarzst.sha256"
  echo "${sha:0:16}" >"$out/$NAME.version"
  {
    echo "tar.zst sha256=$sha bytes=$(stat -c %s "$tarzst") window=$window"
    echo "uncompressed bytes=$(zstd -dcq --long=26 "$tarzst" | wc -c)"
  } >>"$out/$NAME.manifest.txt"
  log "pronto: $tarzst ($(du -h "$tarzst" | cut -f1), janela $((window >> 20)) MiB, versão ${sha:0:16})"
}

clone_repo() { # nome destino
  local r=$1 dst=$2 b=${REPO_BRANCH[$1]:-} try
  local -a args=(-q --depth 1)
  [[ " ${SUBMODULE_REPOS[*]} " == *" $r "* ]] && args+=(--recurse-submodules --shallow-submodules --jobs 4)
  for try in 1 2 3; do
    rm -rf "$dst"
    if [[ -n $b ]] && git clone "${args[@]}" --branch "$b" "https://github.com/$GITHUB_OWNER/$r.git" "$dst"; then
      return 0
    fi
    rm -rf "$dst"
    git clone "${args[@]}" "https://github.com/$GITHUB_OWNER/$r.git" "$dst" && return 0
    log "  tentativa $try de $r falhou"
    sleep $((try * 15))
  done
  return 1
}

# Clone de repositório privado com o WORKBENCH_TOKEN só no ambiente do git:
# nada vai para o .git/config do clone (que o finalize_rootfs.py também confere).
private_clone() { # nome destino
  local auth
  auth=$(printf 'x-access-token:%s' "$WORKBENCH_TOKEN" | base64 -w0)
  rm -rf "$2"
  GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader \
    GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $auth" \
    git clone -q --depth 1 "https://github.com/$GITHUB_OWNER/$1.git" "$2" 2>/dev/null
}

# Bancada completa: o mesmo tar.zst, fatiado em partes que cabem como asset
# de release (limite de 2 GiB) e com um manifesto que o app confere.
host_output_full() { # out work container
  local out=$1 work=$2 cname=$3 base=$NAME-full
  local prefix=$out/$base.tar.zst.part-
  local -a args=(--public-trees "$work/public-trees.txt" --lenient
    --require opt/workbench/STATUS.txt --require opt/workbench/scripts/doctor-full.sh)
  rm -f "$prefix"*
  log "export + finalize_rootfs.py + zstd -9 --long=26 + split 1900 MiB"
  docker export "$cname" | python3 -I "$HERE/rootfs/finalize_rootfs.py" "${args[@]}" 2>"$work/finalize.log" |
    zstd -q -9 --long=26 -T0 | split -b 1900M -d -a 2 - "$prefix" ||
    { cat "$work/finalize.log" >&2; die "export/finalize_rootfs.py/zstd falhou"; }
  cat "$work/finalize.log" >&2
  docker cp "$cname:/etc/trecompi-rootfs.manifest" "$out/$base.manifest.txt"
  docker cp "$cname:/opt/workbench/STATUS.txt" "$out/$base.status.txt"
  docker rm -f "$cname" >/dev/null
  cat "$work/finalize.log" >>"$out/$base.manifest.txt"

  local -a parts=("$prefix"*)
  ((${#parts[@]})) || die "nenhuma parte gerada"
  log "conferindo ${#parts[@]} partes (zstd -t com janela até 64 MiB)"
  cat "${parts[@]}" | zstd -t -q --long=26 -M64MB - || die "zstd -t falhou (ou janela acima de 64 MiB)"
  local sha bytes raw
  sha=$(cat "${parts[@]}" | sha256sum | cut -d' ' -f1)
  bytes=$(cat "${parts[@]}" | wc -c)
  raw=$(cat "${parts[@]}" | zstd -dcq --long=26 | wc -c)
  python3 -I - "$out/$base.manifest.json" "$sha" "$bytes" "$raw" "${parts[@]}" <<'PY'
import hashlib, json, os, sys, time
dest, sha, size, raw, *parts = sys.argv[1:]
def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()
json.dump({
    "format": 1,
    "kind": "trecompi-rootfs-full",
    "name": "debian-trixie-arm64-full",
    "version": sha[:16],
    "sha256": sha,
    "bytes": int(size),
    "uncompressed_bytes": int(raw),
    "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "parts": [{"name": os.path.basename(p), "bytes": os.path.getsize(p), "sha256": digest(p)} for p in parts],
}, open(dest, "w"), indent=2)
PY
  {
    echo "tar.zst sha256=$sha bytes=$bytes partes=${#parts[@]}"
    echo "uncompressed bytes=$raw"
  } >>"$out/$base.manifest.txt"
  log "pronto: ${#parts[@]} partes, $((bytes >> 20)) MiB compactado, $((raw >> 20)) MiB extraído, versão ${sha:0:16}"
}

if [[ ${1:-} == --inside ]]; then
  B=/build
  # Linhas extras do manifesto (python, jars); /tmp é limpo antes de gravá-lo.
  MANIFEST_EXTRA=
  inside
else
  host "$@"
fi
