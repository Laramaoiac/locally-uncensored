#!/bin/sh
# nsc-builder OPÇÕES: o NSC_BUILDER pela linha de comando (nsc-builder --help).
# Ele trabalha dentro da própria pasta e lê as chaves de um keys.txt nela.
d=/opt/bench/switch/nsc-builder/ztools
for k in "${SWITCH_KEYS:-}" /workspace/.switch "$HOME/.switch"; do
  if [ -n "$k" ] && [ -f "$k/prod.keys" ]; then cp "$k/prod.keys" "$d/keys.txt"; break; fi
done
# Os caminhos relativos valem para a pasta de quem chamou.
n=$#
while [ "$n" -gt 0 ]; do
  a=$1; shift
  if [ -e "$a" ]; then a=$(realpath "$a"); fi
  set -- "$@" "$a"
  n=$((n - 1))
done
cd "$d" && exec /opt/bench/switch/venv/bin/python3 squirrel.py "$@"
