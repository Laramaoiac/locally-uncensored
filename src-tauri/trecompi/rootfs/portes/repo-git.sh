#!/usr/bin/env bash
# repo-git NOME...: o código de um projeto da bancada, com git, em
# /opt/workbench. O que veio nos complementos sem o histórico ganha o git de
# volta (o que você já mudou continua lá e aparece no git diff); o que veio só
# como programa pronto é baixado, no commit que foi compilado.
# Sem nome, lista os projetos.
set -euo pipefail
base=${REPO_GIT_BASE:-/opt/workbench}
lista=$base/repositorios.txt # NOME URL COMMIT (ou -), escrito pelos complementos

if (($# == 0)); then
  echo "uso: repo-git NOME..."
  [[ -f $lista ]] || exit 0
  while read -r r _; do
    if [[ -e $base/$r/.git ]]; then
      echo "  $r"
    elif [[ -d $base/$r ]]; then
      echo "  $r (código sem o git)"
    else
      echo "  $r (o código ainda não está aqui)"
    fi
  done <"$lista"
  exit 0
fi

traz() { # PASTA URL COMMIT
  git init -q "$1"
  git -C "$1" remote add origin "$2"
  git -C "$1" fetch -q --depth 1 origin "${3/#-/HEAD}"
  echo .origem >>"$1/.git/info/exclude"
}

for r; do
  r=${r%/}
  dir=$base/$r
  if [[ -e $dir/.git ]]; then
    echo "$r: já tem git"
    continue
  fi
  url='' commit=''
  if [[ -f $dir/.origem ]]; then
    { read -r url; read -r commit; } <"$dir/.origem"
  elif [[ -d $dir ]]; then
    echo "repo-git: $dir não diz de onde veio (sem .origem)" >&2
    exit 1
  elif [[ -f $lista ]]; then
    read -r url commit < <(awk -v r="$r" '$1 == r { print $2, $3; exit }' "$lista") || true
  fi
  [[ -n $url ]] || { echo "repo-git: não conheço '$r' (repo-git sozinho mostra a lista)" >&2; exit 1; }
  if [[ -d $dir ]]; then
    # Um fetch que falha não pode deixar um .git vazio: o próximo diria "já tem git".
    traz "$dir" "$url" "$commit" || { rm -rf "$dir/.git"; echo "repo-git: não consegui baixar $url" >&2; exit 1; }
    git -C "$dir" reset -q FETCH_HEAD
    # Os binários de Windows ficaram de fora de propósito: voltam com git checkout.
  else
    novo=$base/.baixando-$r
    rm -rf "$novo"
    traz "$novo" "$url" "$commit" || { rm -rf "$novo"; echo "repo-git: não consegui baixar $url" >&2; exit 1; }
    git -C "$novo" -c advice.detachedHead=false checkout -q FETCH_HEAD
    mv "$novo" "$dir"
  fi
  echo "$r: $url em $(git -C "$dir" log -1 --format='%h %cs')"
  if [[ -f $dir/.gitmodules ]]; then
    echo "  para compilar, traga também os submódulos: git -C $dir submodule update --init --recursive --depth 1"
  fi
done
