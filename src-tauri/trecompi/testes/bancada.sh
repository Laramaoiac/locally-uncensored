#!/usr/bin/env bash
# A bancada publicada, montada numa pasta como o app faz, e testada por dentro.
#
#   sudo bancada.sh montar BASE PECAS RAIZ      extrai a bancada completa e aplica as peças dos complementos
#   sudo bancada.sh chroot RAIZ [FILTRO…]       a bateria do motor com as ferramentas de verdade
#   sudo bancada.sh proot RAIZ PROOT [FILTRO…]  como no celular: usuário comum, dentro do PRoot, com o comando do app
#
# BASE e PECAS são as pastas com as partes e o manifesto das releases
# rootfs-full-arm64-N e rootfs-addons-arm64-N. Só num Linux ARM64. O que roda lá
# dentro é o por-dentro.sh; FILTRO escolhe casos do rodar.py.
set -euo pipefail

AQUI=$(cd "$(dirname "$0")" && pwd)
# As variáveis que o app dá a todo comando (proot_bridge.rs).
AMBIENTE=(HOME=/root USER=root LANG=C.UTF-8 LC_ALL=C.UTF-8 TERM=dumb TMPDIR=/tmp
  PATH=/opt/venv/bin:/opt/tools:/opt/workbench/bin:/opt/workbench/scripts:/opt/bin:/opt/tools/bin:/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
  DOTNET_EnableWriteXorExecute=0 COMPlus_EnableDiagnostics=0 DOTNET_GCHeapHardLimit=0x40000000
  DOTNET_CLI_TELEMETRY_OPTOUT=1 SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt)

montar() {
  local base=$1 pecas=$2 raiz=$3 nome
  mkdir -p "$raiz"
  cat "$base"/*-full.tar.zst.part-* | zstd -dcq --long=31 | tar -x --numeric-owner -p -C "$raiz"
  python3 -I - "$base" "$pecas" <<'PY'
import glob, json, sys
base, pecas = (json.load(open(glob.glob(f"{d}/*.manifest.json")[0])) for d in sys.argv[1:])
if pecas["base_version"] != base["version"]:
    sys.exit(f"os complementos são da bancada {pecas['base_version']}, e esta é a {base['version']}")
for p in pecas["pieces"]:
    with open(f"{sys.argv[2]}/{p['name']}.apagar", "w") as f:
        f.write("".join(f"/{r}\0" for r in p["removed"]))
    print(p["name"], *(f"{sys.argv[2]}/{x['name']}" for x in p["parts"]), file=open(f"{sys.argv[2]}/ordem.txt", "a"))
PY
  while read -r nome partes; do
    xargs -0 -r chroot "$raiz" rm -rf -- <"$pecas/$nome.apagar"
    # shellcheck disable=SC2086
    cat $partes | zstd -dcq --long=31 | tar -x --numeric-owner -p -C "$raiz"
  done <"$pecas/ordem.txt"
  sed -n 1,200p "$raiz/opt/workbench/COMPLEMENTOS.txt"
  du -sh "$raiz"
}

testes_dentro() {
  rm -rf "$1/root/trecompi"
  mkdir -p "$1/root/trecompi"
  cp -r "$AQUI" "$AQUI/../rootfs" "$1/root/trecompi/"
  rm -f "$1/etc/resolv.conf"
  cp -L /etc/resolv.conf "$1/etc/resolv.conf"
}

soltar() {
  for d in dev sys proc; do
    while mountpoint -q "$1/$d"; do umount -R "$1/$d" || umount -Rl "$1/$d"; done
  done
}

em_chroot() {
  local raiz=$1
  shift
  testes_dentro "$raiz"
  # shellcheck disable=SC2064
  trap "soltar '$raiz'" EXIT
  for d in proc sys dev; do
    mount --rbind "/$d" "$raiz/$d"
    mount --make-rslave "$raiz/$d"
  done
  mkdir -p "$raiz/workspace"
  chroot "$raiz" /usr/bin/env -i "${AMBIENTE[@]}" /bin/bash /root/trecompi/testes/por-dentro.sh bateria "$@"
}

em_proot() {
  local raiz=$1 proot=$2 dono=${SUDO_USER:?rode com sudo a partir de um usuário comum} d
  shift 2
  for d in dev sys proc; do
    if mountpoint -q "$raiz/$d"; then echo "$raiz/$d ainda está montado"; return 1; fi
  done
  testes_dentro "$raiz"
  rm -rf "$raiz/workspace" "$raiz.trabalho"
  mkdir -p "$raiz/workspace" "$raiz.trabalho/tmp" "$raiz.trabalho/workspace"
  # No celular todos os arquivos são do app, um usuário comum.
  find "$raiz" "$raiz.trabalho" -xdev -exec chown -h "$dono" {} +
  sudo -u "$dono" env -i PROOT_TMP_DIR="$raiz.trabalho/tmp" "$proot" --kill-on-exit --link2symlink -0 -r "$raiz" \
    -b /dev -b /proc -b /sys -b "$raiz/tmp:/dev/shm" -b "$raiz.trabalho/workspace:/workspace" -w /workspace \
    /usr/bin/env -i "${AMBIENTE[@]}" /bin/bash /root/trecompi/testes/por-dentro.sh tudo "$@" </dev/null
}

((EUID == 0)) || { echo "bancada.sh: precisa de root" >&2; exit 1; }
case ${1:-} in
  montar) montar "${@:2}" ;;
  chroot) em_chroot "${@:2}" ;;
  proot) em_proot "${@:2}" ;;
  *) sed -n '2,11s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
