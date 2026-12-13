# Ambiente da bancada no Debian ARM64 do Trecompi.
# Uso: . /opt/workbench/scripts/env.sh (o /etc/profile.d já faz isso no bash -l).

export WORKBENCH_DIR=/opt/workbench
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
export REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
# O mesmo backend que o app usa: guarda o token OAuth do colab em arquivo.
export PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring
export APKTOOL_JAR=/opt/tools/apktool.jar
export UBER_APK_SIGNER_JAR=/opt/tools/uber-apk-signer.jar

# Na frente do PATH, nesta ordem, sem duplicar se for lido duas vezes.
# POSIX: o /etc/profile.d também é lido por sh -l.
_p=":${PATH:+$PATH:}"
for _d in /opt/workbench/scripts /opt/bin /usr/local/bin /opt/venv/bin /root/.local/bin; do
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
