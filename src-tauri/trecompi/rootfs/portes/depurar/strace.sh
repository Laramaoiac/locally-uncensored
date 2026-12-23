#!/bin/sh
# strace: dentro do PRoot (o Linux do celular) ele trava ao abrir o programa em
# cerca de 3 de cada 10 vezes. Com -D, que inverte quem é filho de quem, não.
real=/opt/bench/rastreio/bin/strace
for a in "$@"; do
  case $a in
    # Preso a um processo que já existe, ou só mostrando a ajuda: -D não serve.
    -p* | --attach* | -D* | --daemon* | -h | --help | -V | --version) exec "$real" "$@" ;;
  esac
done
if grep -q '^TracerPid:[[:space:]]*[1-9]' /proc/self/status; then
  exec "$real" -D "$@"
fi
exec "$real" "$@"
