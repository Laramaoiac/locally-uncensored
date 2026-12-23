#!/bin/bash
# Bancada no celular (botão "Baixar o que falta" do Trecompi Studio): clona em
# /opt/workbench os repositórios da bancada completa que ainda não estão lá e
# instala as ferramentas do full.sh que ainda não deram ok no STATUS.txt.
#
#   bench-local.sh repos|tools|all
#
# O app grava este script, o repos.sh e o full.sh em
# /opt/workbench/scripts/local e roda dentro do PRoot. O token do GitHub
# (opcional, só para os privados) chega na primeira linha do stdin: nem argv,
# nem arquivo.
#
# Linhas para o app:
#   [bancada] ...                          registro legível
#   TRECOMPI_LOCAL progress <fase> <i> <n> <nome>
#   TRECOMPI_LOCAL repo_ok|repo_fail|repo_private <nome>
#   TRECOMPI_LOCAL step_ok|step_fail <etapa>
#   TRECOMPI_LOCAL done
#   ERRO_BANCADA_LOCAL: <motivo>           parou antes do fim
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
log() { printf '[bancada] %s\n' "$*"; }
die() {
  printf 'ERRO_BANCADA_LOCAL: %s\n' "$*"
  exit 1
}
mark() { printf 'TRECOMPI_LOCAL %s\n' "$*"; }

# shellcheck source=repos.sh
. "$HERE/repos.sh"
# shellcheck source=full.sh
. "$HERE/full.sh"

MODE=${1:-all}
case $MODE in repos | tools | all) ;; *) die "modo desconhecido: $MODE (repos, tools ou all)" ;; esac

WORKBENCH_TOKEN=
IFS= read -r WORKBENCH_TOKEN || true
WORKBENCH_TOKEN=${WORKBENCH_TOKEN//[[:space:]]/}
export GIT_TERMINAL_PROMPT=0

# Espaço livre em MiB onde fica a bancada (statfs direto: o df precisaria da
# tabela de montagens, que sob o PRoot é a do Android).
free_mib() {
  local avail size
  read -r avail size < <(stat -f -c '%a %S' /opt/workbench 2>/dev/null) || return 1
  echo $((avail * size >> 20))
}

# Para tudo quando sobra menos que $1 MiB: um clone ou build pela metade com o
# disco cheio deixa o Android sem espaço e o app pode nem abrir.
need_space() {
  local free
  free=$(free_mib) || return 0
  ((free >= $1)) || die "pouco espaço no celular: $free MiB livres, preciso de pelo menos $1 MiB. Libere espaço e toque de novo (o que já baixou fica)."
}

is_private() { [[ " ${FULL_PRIVATE[*]} ${EXTRA_PRIVATE[*]} ${LISTED_PRIVATE[*]} " == *" $1 "* ]]; }

# Os outros privados. Os nomes ficam num repositório privado, porque este aqui é
# público: só dá para lê-los depois de baixar aquele.
LISTED_PRIVATE=()
read_private_list() {
  local r
  while IFS= read -r r; do
    r=${r%%#*}
    r=${r//[[:space:]]/}
    [[ $r =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*$ ]] && LISTED_PRIVATE+=("$r")
  done < <(cat /opt/workbench/bancada-workbench-apk/repositorios-privados.txt 2>/dev/null)
}

fetch_repo() { # nome destino
  if is_private "$1"; then
    private_clone "$1" "$2"
  else
    clone_repo "$1" "$2"
  fi
}

do_repos() {
  local r
  local -a public=("${FULL_REPOS[@]}")
  mkdir -p /opt/workbench
  # Sobras de um clone interrompido (app fechado, botão cancelado).
  rm -rf /opt/workbench/.baixando-*
  # Os de MESA_SO_PRONTOS vêm compilados nos complementos; o código, só com o repo-git.
  for r in "${MESA_REPOS[@]}"; do
    [[ " ${MESA_SO_PRONTOS[*]} " == *" $r "* ]] || public+=("$r")
  done
  get_repos "${public[@]}" "${FULL_PRIVATE[@]}" "${EXTRA_PRIVATE[@]}"
  read_private_list
  ((${#LISTED_PRIVATE[@]} == 0)) || get_repos "${LISTED_PRIVATE[@]}"
}

get_repos() { # nome...
  local r tmp i=0 got=0
  local -a missing=() failed=() private=()
  for r in "$@"; do
    [[ -e /opt/workbench/$r ]] || missing+=("$r")
  done
  if ((${#missing[@]} == 0)); then
    log "todos os repositórios já estão em /opt/workbench"
    return 0
  fi
  log "repositórios faltando: ${#missing[@]}"
  for r in "${missing[@]}"; do
    i=$((i + 1))
    mark progress repos "$i" "${#missing[@]}" "$r"
    if is_private "$r" && [[ -z $WORKBENCH_TOKEN ]]; then
      log "$r ($i/${#missing[@]}): privado, fica de fora sem token do GitHub"
      private+=("$r")
      mark repo_private "$r"
      continue
    fi
    need_space 1024
    log "$r ($i/${#missing[@]}): baixando"
    tmp=/opt/workbench/.baixando-$r
    if fetch_repo "$r" "$tmp" && mv "$tmp" "/opt/workbench/$r"; then
      got=$((got + 1))
      log "$r ($i/${#missing[@]}): ok"
      mark repo_ok "$r"
    else
      rm -rf "$tmp"
      failed+=("$r")
      log "$r ($i/${#missing[@]}): falhou"
      mark repo_fail "$r"
    fi
  done
  log "repositórios: $got baixados, ${#failed[@]} com falha, ${#private[@]} privados sem token"
  ((${#failed[@]} == 0)) || log "falharam: ${failed[*]}"
}

# apt dentro do PRoot: o sandbox do apt troca para o usuário _apt, o que o
# PRoot não faz; a lista de pacotes não vem no rootfs (ocupa espaço à toa).
apt_ready() {
  printf 'APT::Sandbox::User "root";\n' >/etc/apt/apt.conf.d/99trecompi-proot
  export DEBIAN_FRONTEND=noninteractive
  log "apt-get update"
  apt-get update -qq || die "apt-get update falhou: confira a internet do celular"
}

step_ok() { grep -qE "^ok +$1 \(" "$FULL_STATUS" 2>/dev/null; }

do_tools() {
  local s i=0 good=0
  local -a todo=() failed=()
  mkdir -p "$FULL_LOGS"
  if [[ ! -s $FULL_STATUS ]]; then
    record "# Bancada completa (no celular): $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    record "# Logs de cada etapa: $FULL_LOGS/<etapa>.log"
  fi
  for s in $FULL_ALL_STEPS; do
    step_ok "$s" || todo+=("$s")
  done
  if ((${#todo[@]} == 0)); then
    log "todas as ferramentas já estão instaladas (veja $FULL_STATUS)"
    return 0
  fi
  log "ferramentas a instalar: ${#todo[@]} (${todo[*]})"
  [[ " ${todo[*]} " == *" apt "* ]] && apt_ready
  full_env
  for s in "${todo[@]}"; do
    i=$((i + 1))
    mark progress tools "$i" "${#todo[@]}" "$s"
    need_space 2048
    # A linha antiga da etapa sai: o run_step grava a nova no fim.
    sed -i -E "/^(ok|FALHOU) +$s \(/d" "$FULL_STATUS"
    log "$s ($i/${#todo[@]}): instalando"
    run_step "$s"
    if step_ok "$s"; then
      good=$((good + 1))
      log "$s ($i/${#todo[@]}): ok"
      mark step_ok "$s"
    else
      failed+=("$s")
      log "$s ($i/${#todo[@]}): falhou (log em $FULL_LOGS/$s.log)"
      mark step_fail "$s"
    fi
  done
  full_finish
  log "ferramentas: $good instaladas, ${#failed[@]} com falha"
  ((${#failed[@]} == 0)) || log "falharam: ${failed[*]}"
}

[[ $MODE == tools ]] || do_repos
[[ $MODE == repos ]] || do_tools
mark 'done'
