#!/usr/bin/env bash
# Roda dentro da bancada (o bancada.sh chama, ou o terminal do app):
#   por-dentro.sh bateria [FILTRO…]   o motor em cada amostra, com as ferramentas instaladas
#   por-dentro.sh depurar             gdb, strace, heaptrack e o comando depurar num programa que cai, num que vaza e num que trava
#   por-dentro.sh tela                um programa com janela, visto pelo navegador
#   por-dentro.sh tudo [FILTRO…]      os três
AQUI=$(cd "$(dirname "$0")" && pwd)
# shellcheck disable=SC1091
[[ -f /opt/workbench/scripts/env.sh ]] && . /opt/workbench/scripts/env.sh
PY=/opt/venv/bin/python3
[[ -x $PY ]] || PY=python3
T=$(mktemp -d /tmp/por-dentro.XXXXXX)
trap 'rm -rf "$T"' EXIT
ruins=0

# prova NOME ARQUIVO TEXTO…: ARQUIVO tem todos os TEXTOs (expressões regulares)
prova() {
  local nome=$1 arq=$2 t
  shift 2
  for t; do
    if ! grep -qE -- "$t" "$arq"; then
      ruins=$((ruins + 1))
      echo "ERRO   $nome: falta «$t»"
      sed 's/^/         /' "$arq" | tail -n 45
      return
    fi
  done
  echo "ok     $nome"
}

bateria() {
  local d=$PWD/bateria
  "$PY" "$AQUI/rodar.py" "$d" "$@" || ruins=$((ruins + 1))
}

depurar_tudo() {
  cd "$T" || return
  cat >cai.c <<'C'
#include <stdio.h>
#include <stdlib.h>
struct jogador { int vida; };
static int vida(struct jogador *j) {
  return j->vida;
}
int main(void) {
  for (int i = 0; i < 100; i++) if (!malloc(5000)) return 9;
  if (!fopen("fase1.dat", "rb")) puts("sem fase");
  return vida(0);
}
C
  cat >solto.cpp <<'C'
#include <stdexcept>
#include <string>
#include <thread>
void abre(const std::string &n) { throw std::runtime_error("mapa ruim: " + n); }
int main() { std::thread t([]{ abre("fase2"); }); t.join(); }
C
  cat >gira.c <<'C'
static volatile long n; static void espera(void) { for (;;) n++; }
int main(void) { espera(); }
C
  cat >conta.c <<'C'
#include <stdio.h>
int total;
static void soma(int x) { total += x; }
int main(void) { for (int i = 1; i <= 4; i++) soma(i); printf("total %d\n", total); return 0; }
C
  gcc -g -O0 -w -o cai cai.c && g++ -g -O0 -pthread -o solto solto.cpp && gcc -g -O0 -o gira gira.c && gcc -g -O0 -o conta conta.c || { ruins=$((ruins + 1)); echo "ERRO   os programas de prova não compilaram"; return; }
  local tempo=60
  depurar --tempo $tempo ./cai >cai.txt 2>&1
  prova "depurar: queda" cai.txt 'O programa CAIU \(SIGSEGV\)' 'Parou em vida, em .*cai\.c:5' '1\. main, em .*cai\.c:10'
  prova "depurar: arquivo que faltou" cai.txt 'fase1\.dat'
  depurar --tempo $tempo --so queda ./solto >solto.txt 2>&1
  prova "depurar: exceção numa thread" solto.txt 'CAIU \(SIGABRT\)' 'abre' 'solto\.cpp:4'
  depurar --tempo 8 --so queda ./gira >gira.txt 2>&1
  prova "depurar: programa travado" gira.txt 'NÃO TERMINOU em 8 segundos' 'espera, em .*gira\.c:1'
  depurar --tempo $tempo --so memoria ./conta >memoria.txt 2>&1
  prova "depurar: memória" memoria.txt 'Memória: chegou a'
  gdb -q -nx -batch -ex 'break soma if x == 3' -ex run -ex 'print total' -ex 'watch total' -ex continue -ex 'print total' ./conta >gdb.txt 2>&1
  prova "gdb: ponto de parada e observação" gdb.txt '^\$1 = 3' 'Old value = 3' 'New value = 6'
  strace -D -f -o strace.txt ./conta >/dev/null 2>&1
  sleep 1
  prova "strace" strace.txt 'write\(1, "total 10'
  cd / || return
}

tela_tudo() {
  cd "$T" || return
  timeout 90 tela xterm -e sleep 60 >aberta.txt 2>&1
  prova "tela: abre" aberta.txt 'http://127\.0\.0\.1:'
  curl -fsS -m 20 -o pagina.html "$(sed -nE 's|.*(http://127\.0\.0\.1:[0-9]+/[^#? ]*).*|\1|p' aberta.txt | sed -n 1p)" 2>>pagina.html
  prova "tela: página" pagina.html '[nN]o?VNC'
  tela estado >estado.txt 2>&1
  prova "tela: ligada" estado.txt 'http://127'
  tela parar >parar.txt 2>&1
  tela estado >depois.txt 2>&1
  if grep -q 'http://127' depois.txt; then ruins=$((ruins + 1)); echo "ERRO   tela: não desligou"; else echo "ok     tela: desliga"; fi
  cd / || return
}

o_que=${1:-tudo}
shift
case $o_que in
  bateria) bateria "$@" ;;
  depurar) depurar_tudo ;;
  tela) tela_tudo ;;
  tudo) (exit 0); depurar_tudo; tela_tudo; cd /workspace && bateria "$@" ;;
  *) sed -n '2,6s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
((ruins == 0))
