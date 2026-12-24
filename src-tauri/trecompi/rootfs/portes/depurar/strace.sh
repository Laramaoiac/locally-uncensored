#!/bin/sh
# strace: dentro do PRoot (o Linux do celular) são precisos dois desvios.
# Sem -D, que inverte quem é filho de quem, o programa trava ao abrir em cerca
# de 3 de cada 10 vezes. Com ele, e sem o semfiltro, quase nenhuma chamada aparece.
bin=/opt/bench/rastreio/bin
d=-D pula=
for a in "$@"; do
  if [ -n "$pula" ]; then pula=; continue; fi
  case $a in
    # Preso a um processo que já existe, ou só mostrando a ajuda: nada a desviar.
    -p* | -[!-]*p | --attach* | -h | --help | -V | --version) exec $bin/strace "$@" ;;
    -D* | --daemon*) d= ;;
    --*) ;;
    -*[abeEIoOPsSuUX]) pula=1 ;;
    -*) ;;
    *) break ;;
  esac
done
if grep -q '^TracerPid:[[:space:]]*[1-9]' /proc/self/status; then
  exec $bin/semfiltro $bin/strace $d "$@"
fi
exec $bin/strace "$@"
