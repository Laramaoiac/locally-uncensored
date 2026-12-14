#!/bin/bash
# Bancada de recompilação na VM do Colab (x86-64), pelo bootstrap_workbench.sh
# do antigravity-workbench-backup, que chega pelo stdin junto com o
# bancada-workbench-apk (tar do /opt/workbench do celular; os dois são privados
# e a VM não os baixa do GitHub). O que o script supõe da VM original e o Colab
# não traz (sudo, sdkmanager, Node 22, Rust, gh, cmake, ninja, JDK 21) entra antes.
#
# A instalação roda solta na VM: se o SSH cair, tocar de novo volta a acompanhar.
# Saída: [bancada] ... no registro, TRECOMPI_BENCH_READY no fim, ou
# ERRO_BANCADA: <motivo> (saída 33) com o último bloco do bootstrap.
#
# Variáveis para teste: TRECOMPI_BENCH_DIR, TRECOMPI_BENCH_RUNNER.

D=${TRECOMPI_BENCH_DIR:-/root/trecompi-bench}
say() { printf '[bancada] %s\n' "$*"; }

if [[ ${1:-} == run ]]; then
  # ─── Instalação (desacoplada do SSH) ───
  trap 'echo $? >"$D/done"' EXIT
  set -euo pipefail
  if [[ -n ${TRECOMPI_BENCH_RUNNER:-} ]]; then
    "$TRECOMPI_BENCH_RUNNER" "$D"
    touch "$D/ok"
    exit 0
  fi
  export DEBIAN_FRONTEND=noninteractive HOME=/root
  NODE_DIR=/opt/node
  CMDLINE_TOOLS=https://dl.google.com/android/repository/commandlinetools-linux-13114758_latest.zip

  say "pré-requisitos que o Colab não traz"
  if ! command -v sudo >/dev/null; then
    printf '#!/bin/sh\nexec "$@"\n' >/usr/local/bin/sudo
    chmod 755 /usr/local/bin/sudo
  fi
  apt-get update -qq
  jdk=openjdk-21-jdk-headless
  apt-cache show "$jdk" >/dev/null 2>&1 || jdk=openjdk-17-jdk-headless
  apt-get install -y -qq --no-install-recommends ca-certificates curl git unzip xz-utils cmake ninja-build "$jdk" >/dev/null
  JAVA_HOME=$(dirname "$(dirname "$(readlink -f "$(ls /usr/lib/jvm/java-2[1-9]-openjdk-amd64/bin/java /usr/lib/jvm/java-17-openjdk-amd64/bin/java 2>/dev/null | head -1)")")")
  [[ -x $JAVA_HOME/bin/java ]] || { say "o apt não instalou um JDK 17+"; exit 1; }
  update-alternatives --set java "$JAVA_HOME/bin/java" >/dev/null 2>&1 || true
  export JAVA_HOME PATH="$JAVA_HOME/bin:$PATH"

  export ANDROID_HOME=/opt/android-sdk ANDROID_SDK_ROOT=/opt/android-sdk
  if [[ ! -x $ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager ]]; then
    say "Android cmdline-tools (sdkmanager)"
    curl -fsSL --retry 3 -o /tmp/cmdline-tools.zip "$CMDLINE_TOOLS"
    rm -rf /tmp/cmdline-tools "$ANDROID_HOME/cmdline-tools/latest"
    unzip -q /tmp/cmdline-tools.zip -d /tmp/cmdline-tools
    mkdir -p "$ANDROID_HOME/cmdline-tools"
    mv /tmp/cmdline-tools/cmdline-tools "$ANDROID_HOME/cmdline-tools/latest"
    rm -rf /tmp/cmdline-tools /tmp/cmdline-tools.zip
  fi
  export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"

  if ! node -v 2>/dev/null | grep -qE '^v(2[2-9]|[3-9][0-9])\.'; then
    say "Node.js 22"
    base=https://nodejs.org/dist/latest-v22.x
    read -r sha tarball < <(curl -fsSL "$base/SHASUMS256.txt" | grep -E ' node-v22\.[0-9.]+-linux-x64\.tar\.xz$')
    curl -fsSL --retry 3 -o "/tmp/$tarball" "$base/$tarball"
    echo "$sha  /tmp/$tarball" | sha256sum -c --quiet -
    rm -rf "$NODE_DIR" && mkdir -p "$NODE_DIR"
    tar -xJf "/tmp/$tarball" -C "$NODE_DIR" --strip-components=1
    rm -f "/tmp/$tarball"
  fi
  [[ -d $NODE_DIR/bin ]] && export PATH="$NODE_DIR/bin:$PATH"

  if ! command -v cargo >/dev/null && [[ ! -x $HOME/.cargo/bin/cargo ]]; then
    say "Rust (rustup)"
    curl -fsSL --retry 3 https://sh.rustup.rs | sh -s -- -y -q --profile minimal
  fi
  export PATH="$HOME/.cargo/bin:$PATH"

  # O bootstrap clona o PortBridge com `gh repo clone`; ele é público.
  if ! command -v gh >/dev/null; then
    cat >/usr/local/bin/gh <<'SH'
#!/bin/sh
if [ "$1 $2" = "repo clone" ]; then
  repo=$3; shift 3
  exec git clone "https://github.com/$repo.git" "$@"
fi
echo "gh: nesta VM só existe 'gh repo clone'" >&2
exit 1
SH
    chmod 755 /usr/local/bin/gh
  fi

  # Os ajudantes da bancada procuram o app Android em /home/antigravity/app-android.
  mkdir -p /home/antigravity/work
  [[ -e /home/antigravity/app-android ]] || cp -a "$D/src/bancada-workbench-apk" /home/antigravity/app-android

  cat >/etc/profile.d/trecompi-workbench.sh <<SH
export JAVA_HOME=$JAVA_HOME ANDROID_HOME=$ANDROID_HOME ANDROID_SDK_ROOT=$ANDROID_SDK_ROOT
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$NODE_DIR/bin:\$HOME/.cargo/bin:\$PATH"
[ -f /home/antigravity/tools/env.sh ] && . /home/antigravity/tools/env.sh
SH

  say "rodando o bootstrap_workbench.sh do antigravity-workbench-backup"
  cd "$D/src/antigravity-workbench-backup"
  TOOLS_DIR=/home/antigravity/tools WORK_DIR=/home/antigravity/work bash ./bootstrap_workbench.sh
  install -m 755 bin/* /home/antigravity/tools/bin/
  touch "$D/ok"
  exit 0
fi

# ─── Chamada pelo app (SSH) ───
mkdir -p "$D"
if [[ -f $D/ok ]]; then
  cat >/dev/null
  say "a bancada já está instalada nesta VM"
  echo TRECOMPI_BENCH_READY
  exit 0
fi

if [[ -f $D/pid && ! -f $D/done ]] && kill -0 "$(cat "$D/pid")" 2>/dev/null; then
  cat >/dev/null
  say "a instalação já está rodando; acompanhando"
else
  rm -rf "$D/src" "$D/done" "$D/log"
  mkdir -p "$D/src"
  if ! tar -xf - -C "$D/src"; then
    echo "ERRO_BANCADA: os arquivos da bancada não chegaram inteiros do celular"
    exit 33
  fi
  if [[ ! -f $D/src/antigravity-workbench-backup/bootstrap_workbench.sh ]]; then
    echo "ERRO_BANCADA: o bootstrap_workbench.sh não veio junto"
    exit 33
  fi
  printf '%s' "$BASH_EXECUTION_STRING" >"$D/bench.sh"
  : >"$D/log"
  # Fora da sessão SSH: o subshell sai e a instalação fica com o init.
  (setsid bash "$D/bench.sh" run >>"$D/log" 2>&1 </dev/null & echo $! >"$D/pid")
  say "instalação começou; leva uns 20 a 40 minutos numa VM nova"
fi

tail -n +1 -f "$D/log" &
follower=$!
while [[ ! -f $D/done ]]; do sleep 3; done
sleep 1
kill "$follower" 2>/dev/null
wait "$follower" 2>/dev/null

if [[ -f $D/ok ]]; then
  echo TRECOMPI_BENCH_READY
  exit 0
fi
block=$(grep -E '^=== \[' "$D/log" | tail -1 | sed -E 's/^=== (.*) ===$/\1/')
echo "ERRO_BANCADA: parou${block:+ em $block} (saída $(cat "$D/done")); toque em Instalar bancada para continuar de onde parou"
exit 33
