#!/usr/bin/env bash
# Confere o Debian do Trecompi: arquitetura, Java, apktool, Python, colab,
# git, gcc e TLS até o Google. Sai com 1 se alguma verificação falhar.
# shellcheck source=env.sh
. /opt/workbench/scripts/env.sh

fail=0
check() {
  local name=$1 out
  shift
  if out=$("$@" 2>&1); then
    printf 'ok     %-8s %s\n' "$name" "$(printf '%s\n' "$out" | sed -n '/[^[:space:]]/{s/^[[:space:]]*//;p;q}')"
  else
    printf 'FALHA  %-8s %s\n' "$name" "$(printf '%s\n' "$out" | tail -n 1)"
    fail=1
  fi
}

# shellcheck disable=SC2317 # chamada por check
machine() {
  local m
  m=$(uname -m)
  echo "$m"
  [[ $m == aarch64 ]]
}

check arch machine
check java java -version
check apktool apktool --version
check python3 python3 --version
check colab colab --help
check keyring python3 -c 'import keyring; print(type(keyring.get_keyring()).__name__)'
check git git --version
check gcc gcc --version
check tls curl -sSfI --max-time 20 https://accounts.google.com
exit "$fail"
