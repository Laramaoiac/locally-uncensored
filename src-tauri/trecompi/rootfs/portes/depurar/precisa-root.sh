#!/bin/sh
# precisa-root.sh NOME: sai com erro, dizendo o que usar no lugar, quando este
# aparelho não deixa a ferramenta funcionar. PULAR_AVISO=1 tenta assim mesmo.
[ -n "${PULAR_AVISO:-}" ] && exit 0
case $1 in
rr)
  # O PRoot do app não tem os contadores do processador que o rr usa.
  p=$(cat /proc/sys/kernel/perf_event_paranoid 2>/dev/null || echo 9)
  [ "$p" -le 1 ] 2>/dev/null && exit 0
  motivo="precisa dos contadores do processador (perf), que o Android não libera sem root"
  troca="gdb com 'record full' e 'reverse-next' volta no tempo sem eles; o comando depurar faz o resto" ;;
drgn)
  if [ -r /proc/kcore ]; then exit 0; fi
  motivo="lê a memória do kernel, que o Android não mostra sem root"
  troca="gdb ou depurar, para um programa; com um arquivo de despejo do kernel: PULAR_AVISO=1 drgn -c ARQ" ;;
*)
  if [ -d /sys/kernel/tracing/events ] && [ -w /sys/kernel/tracing/events ]; then exit 0; fi
  motivo="põe programas dentro do kernel (BPF), o que o Android não permite sem root"
  troca="strace -f -c e strace -f, que mostram as chamadas do programa; heaptrack, para a memória" ;;
esac
echo "$1: não funciona neste aparelho: $motivo." >&2
echo "No lugar: $troca." >&2
exit 1
