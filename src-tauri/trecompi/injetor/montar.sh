#!/bin/bash
# Compila o injetor e grava rootfs/injetor.dex. Só para quando o .java muda:
# o .dex pronto fica no repositório.
#   ANDROID_HOME=/opt/android-sdk ./montar.sh
set -euo pipefail
cd "$(dirname "$0")"
SDK=${ANDROID_HOME:-/opt/android-sdk}
BT=$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)
JAR=$(ls -d "$SDK"/platforms/android-*/android.jar | sort -V | tail -1)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
javac -nowarn --release 8 -Xlint:-options -cp "$JAR" -d "$T/c" src/org/trecompi/injetor/Inicio.java
"$BT/d8" --release --min-api 21 --lib "$JAR" --output "$T" "$T"/c/org/trecompi/injetor/*.class
install -m 644 "$T/classes.dex" ../rootfs/injetor.dex
ls -l ../rootfs/injetor.dex
