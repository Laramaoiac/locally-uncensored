#!/usr/bin/env bash
# Gera o Debian 13 (trixie) ARM64 que o Trecompi embarca, nativo, sem QEMU:
# roda num host aarch64 (runner ubuntu-24.04-arm do GitHub, Linux ARM, Mac
# Apple Silicon) com Docker.
#
#   build-rootfs-arm64.sh [--out DIR] [--repo-dir NOME=CAMINHO]...
#                         [--allow-missing NOME]... [--allow-emulation]
#
#   --out DIR            onde gravar o resultado (padrão: ./rootfs-out)
#   --repo-dir N=DIR     usa um checkout local como /opt/workbench/N (é assim
#                        que entram os repositórios privados; o .git sai)
#   --allow-missing N    não falha se N (de --repo-dir) não foi dado
#   --allow-emulation    aceita host não-ARM (Docker com binfmt/QEMU)
#
# Variáveis: PBS_TAG (release do python-build-standalone, padrão: a mais
# recente), PBS_PYTHON (3.12), JAVA_VERSION (21, cai para 17 se faltar),
# COLAB_CLI_VERSION (0.8.1), APKTOOL_VERSION (2.9.3), UBER_VERSION (1.3.0),
# IMAGE (debian:trixie-slim), GITHUB_TOKEN (opcional, só para a API).
#
# Saída em DIR:
#   debian-trixie-arm64.tar.zst          zstd -9 --long=26 (janela 64 MiB)
#   debian-trixie-arm64.tar.zst.sha256
#   debian-trixie-arm64.version          16 hex do sha256 (o trecompi.version)
#   debian-trixie-arm64.manifest.txt     versões, commits e verificações
#
# Depois: prepare-android-assets.sh --rootfs DIR/debian-trixie-arm64.tar.zst
#
# Por dentro o script roda de novo no container com --inside: instala os
# pacotes, o Python, o colab, as ferramentas e a bancada, roda o doctor.sh e
# procura segredos. O container vira tar com `docker export`, e
# rootfs/finalize_rootfs.py ajusta /etc e confere symlinks e arquiteturas.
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

# Symlinks quebrados conhecidos nos repositórios: caminho=novo-alvo ou caminho=remove.
#   claude-skills renomeou research/dsh-deepread para research/deepread, que
#   .codex/skills/deepread já aponta; o link antigo ficou para trás.
LINK_FIXES=(
  "claude-skills/.codex/skills/dsh-deepread=remove"
)

# Segredos que não podem ir para dentro do APK (nome:regex).
SECRET_PATTERNS=(
  'github-token:(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}'
  'github-pat:github_pat_[A-Za-z0-9_]{60,}'
  'aws-key:AKIA[0-9A-Z]{16}'
  'private-key:-----BEGIN (RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----'
  'google-access-token:ya29\.[0-9A-Za-z_-]{30,}'
  'google-refresh-token:1//0[0-9A-Za-z_-]{30,}'
  'slack-token:xox[abprs]-[0-9A-Za-z-]{20,}'
  'anthropic-key:sk-ant-[A-Za-z0-9_-]{30,}'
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
  fix_links
  install_profile

  log "limpeza"
  apt-get clean
  rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/cache/debconf/*-old /root/.cache /tmp/* /var/tmp/*
  find /var/log -type f -name '*.log' -delete

  write_manifest
  scan_secrets
  log "doctor.sh"
  bash /opt/workbench/scripts/doctor.sh | tee -a /etc/trecompi-rootfs.manifest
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
  # Shebang fixo em /opt/venv/bin/python3 (o pip grava o caminho do python3.12).
  local f
  for f in /opt/venv/bin/*; do
    [[ -f $f && ! -L $f ]] || continue
    head -c 2 "$f" | grep -q '^#!' || continue
    sed -i '1s|^#!.*/python[0-9.]*$|#!/opt/venv/bin/python3|' "$f"
  done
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
    # .git em qualquer nível; testes e docs só na raiz de cada repositório.
    find "/opt/workbench/$n" -name .git -prune -exec rm -rf {} +
    rm -rf "/opt/workbench/$n"/{tests,test,docs}
  done
  chown -R root:root /opt/workbench
  install -m 644 "$B/rootfs/env.sh" /opt/workbench/scripts/env.sh
  install -m 755 "$B/rootfs/doctor.sh" /opt/workbench/scripts/doctor.sh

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
    target=$(readlink "$link")
    local mapped=${target/#\/home\/antigravity\/tools/\/opt\/workbench}
    mapped=${mapped/#\/home\/antigravity\/work/\/workspace}
    if [[ $mapped != "$target" && -e $mapped ]]; then
      ln -sfn "$(realpath --relative-to="$(dirname "$link")" "$mapped")" "$link"
      log "  $link: $target -> $(readlink "$link")"
    fi
  done < <(find /opt/workbench -type l -lname '/home/*' -print0)
  local broken
  broken=$(find /opt /root/.local /usr/local -xtype l -printf '%p -> %l\n')
  [[ -z $broken ]] || die "symlinks quebrados:"$'\n'"$broken"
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
    dpkg-query -W -f='pkg ${Package}=${Version}\n' 'openjdk-*-jre-headless' git gcc cmake curl ca-certificates 2>/dev/null  || true
    cat "$B/repos.txt"
  } >"$m"
}

scan_secrets() {
  log "procurando segredos"
  local entry label regex hits found=0
  for entry in "${SECRET_PATTERNS[@]}"; do
    label=${entry%%:*} regex=${entry#*:}
    hits=$(grep -rIlE -- "$regex" /opt/workbench /root /etc 2>/dev/null || true)
    if [[ -n $hits ]]; then
      printf 'segredo (%s) em:\n%s\n' "$label" "$hits" >&2
      found=1
    fi
  done
  ((found == 0)) || die "o rootfs tem segredos: remova-os do repositório de origem"
}

# ═════════════════════════════════════════════════════════════════════════════
# No host
# ═════════════════════════════════════════════════════════════════════════════
host() {
  local out=./rootfs-out allow_emulation=0
  local -a repo_dirs=() allow_missing=()
  while (($#)); do
    case $1 in
      --out) out=${2:?}; shift ;;
      --repo-dir) repo_dirs+=("${2:?}"); shift ;;
      --allow-missing) allow_missing+=("${2:?}"); shift ;;
      --allow-emulation) allow_emulation=1 ;;
      -h | --help) sed -n '2,31p' "$0"; exit 0 ;;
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
  cp "$HERE/rootfs/env.sh" "$HERE/rootfs/doctor.sh" "$work/rootfs/"
  : >"$work/repos.txt"

  local r spec n dir sha
  for r in "${PUBLIC_REPOS[@]}"; do
    log "clonando $GITHUB_OWNER/$r"
    git clone -q --depth 1 "https://github.com/$GITHUB_OWNER/$r.git" "$work/repos/$r"
    echo "repo $r=$(git -C "$work/repos/$r" rev-parse HEAD)" >>"$work/repos.txt"
  done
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

  log "container $IMAGE (linux/arm64)"
  docker run --name "$cname" --platform linux/arm64 -v "$work:/build:ro" \
    -e PBS_TAG="$PBS_TAG" -e PBS_PYTHON="$PBS_PYTHON" -e JAVA_VERSION="$JAVA_VERSION" \
    -e COLAB_CLI_VERSION="$COLAB_CLI_VERSION" -e APKTOOL_VERSION="$APKTOOL_VERSION" \
    -e UBER_VERSION="$UBER_VERSION" -e IMAGE="$IMAGE" \
    "$IMAGE" bash /build/build-rootfs-arm64.sh --inside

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

if [[ ${1:-} == --inside ]]; then
  B=/build
  # Linhas extras do manifesto (python, jars); /tmp é limpo antes de gravá-lo.
  MANIFEST_EXTRA=
  inside
else
  host "$@"
fi
