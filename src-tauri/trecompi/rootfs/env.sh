# Ambiente da bancada no Debian ARM64 do Trecompi.
# Uso: . /opt/workbench/scripts/env.sh (o /etc/profile.d já faz isso no bash -l).

export WORKBENCH_DIR=/opt/workbench
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
export REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
# O mesmo backend que o app usa: guarda o token OAuth do colab em arquivo.
export PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring
export APKTOOL_JAR=/opt/tools/apktool.jar
export UBER_APK_SIGNER_JAR=/opt/tools/uber-apk-signer.jar

# Bancada completa (build com --full): cada bloco só vale se a pasta existe.
[ -d /opt/jdk-25 ] && export GHIDRA_JAVA_HOME=/opt/jdk-25
[ -d /opt/ghidra ] && export GHIDRA_INSTALL_DIR=/opt/ghidra
if [ -d /opt/android-sdk ]; then
  export ANDROID_HOME=/opt/android-sdk ANDROID_SDK_ROOT=/opt/android-sdk
fi
if [ -d /opt/dotnet ]; then
  export DOTNET_ROOT=/opt/dotnet DOTNET_ROLL_FORWARD=Major DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
  export NUGET_PACKAGES=/opt/nuget-packages
  # O PRoot não deixa o JIT do .NET alternar páginas W^X.
  export DOTNET_EnableWriteXorExecute=0
fi
[ -d /opt/rust ] && export RUSTUP_HOME=/opt/rust/rustup CARGO_HOME=/opt/rust/cargo
[ -d /opt/go ] && export GOROOT=/opt/go GOPATH=/opt/go-path
[ -d /opt/bench/jadx ] && export JADX_HOME=/opt/bench/jadx
[ -d /opt/bench/renpy-sdk ] && export RENPY_SDK=/opt/bench/renpy-sdk
if [ -d /opt/bench/sdl3 ]; then
  export SDL3_DIR=/opt/bench/sdl3/lib/cmake/SDL3
  case ":${PKG_CONFIG_PATH:-}:" in
    *:/opt/bench/sdl3/lib/pkgconfig:*) ;;
    *) export PKG_CONFIG_PATH=/opt/bench/sdl3/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH} ;;
  esac
fi

# Na frente do PATH, nesta ordem, sem duplicar se for lido duas vezes.
# POSIX: o /etc/profile.d também é lido por sh -l. Pastas que não existem
# (a bancada básica não tem as da completa) ficam de fora.
_p=":${PATH:+$PATH:}"
for _d in /opt/workbench/scripts /opt/bin /usr/local/bin /opt/venv/bin /root/.local/bin \
  /opt/node/bin /opt/rust/cargo/bin /opt/go/bin /opt/go-path/bin /opt/dotnet /opt/bench/dotnet-tools \
  /opt/ghidra/support /opt/android-sdk/cmdline-tools/latest/bin /opt/android-sdk/platform-tools; do
  [ -d "$_d" ] || continue
  while :; do
    case $_p in
      *":$_d:"*) _p="${_p%%":$_d:"*}:${_p#*":$_d:"}" ;;
      *) break ;;
    esac
  done
  _p=":$_d$_p"
done
_p=${_p#:}
PATH=${_p%:}
unset _d _p
export PATH

if [ -z "${JAVA_HOME:-}" ] && command -v java >/dev/null 2>&1; then
  JAVA_HOME=$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")
  export JAVA_HOME
fi
