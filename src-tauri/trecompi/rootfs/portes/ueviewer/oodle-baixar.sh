#!/bin/sh
# oodle-baixar: baixa a biblioteca Oodle (da Epic) do mesmo endereço que o
# repak usa e confere o sha256. O repak faz isso sozinho; o umodel precisa que
# ela já esteja aqui.
set -eu
dir=/opt/bench/unreal
{ read -r url; read -r nome; read -r sha; } <"$dir/oodle.txt"
arq=$dir/bin/$nome
if [ -s "$arq" ]; then echo "a Oodle já está em $arq"; exit 0; fi
curl -fL --retry 3 -o "$arq.parte" "$url"
if ! echo "$sha  $arq.parte" | sha256sum -c --quiet -; then
  rm -f "$arq.parte"
  echo "oodle-baixar: o arquivo baixado não é o esperado" >&2
  exit 1
fi
mv "$arq.parte" "$arq"
echo "Oodle em $arq"
