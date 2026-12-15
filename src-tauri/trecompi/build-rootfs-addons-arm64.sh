#!/usr/bin/env bash
# Complementos da bancada completa (ARM64): roda o rootfs/addons.sh por cima
# de uma bancada completa publicada (rootfs-full-arm64-N) e empacota só o que
# mudou, em peças. O app aplica as peças por cima da bancada instalada (Linux
# → Baixar complementos), sem baixar a bancada de novo, e de um pacote para o
# seguinte baixa só as peças que mudaram.
#
#   sudo build-rootfs-addons-arm64.sh --base DIR [--out DIR] [--work DIR]
#        [--prev DIR] [--force] [--drop-base]
#
#   --base DIR    as partes .tar.zst.part-NN e o -full.manifest.json da bancada
#   --out DIR     onde gravar o resultado (padrão: ./rootfs-out)
#   --work DIR    área de trabalho, com espaço para a bancada extraída e os
#                 builds (padrão: DIR de --out/../addons-work)
#   --prev DIR    o pacote anterior (manifesto e partes): as peças iguais
#                 voltam dele sem compilar
#   --force       compila todas as etapas mesmo com --prev
#   --drop-base   apaga as partes da bancada depois de extraí-las (libera
#                 espaço no runner do GitHub)
#
# Precisa de root (overlayfs, chroot) num host aarch64 com zstd, python3, git
# e tar. ADDON_STEPS escolhe as etapas compiladas (padrão: as que mudaram);
# as outras vêm do --prev, e sem ele ficam de fora.
#
# Como funciona (rootfs/addon_pieces.py): cada etapa do addons.sh roda em
# chroot num overlay com a própria camada por cima da bancada e das camadas
# das etapas anteriores; o rootfs/pack_addons.py lê a camada, deixa de fora o
# que é igual ao de baixo, caches e /tmp, confere ELF e segredos e escreve a
# peça. A chave de cada etapa (o código dela, os commits dos forks que ela
# compila, a bancada e as etapas de que depende) diz se a peça do --prev
# serve.
#
# Saída em DIR:
#   debian-trixie-arm64-addons.ETAPA.tar.zst.part-NN  uma peça por etapa
#                                                     (zstd -9 --long=26)
#   debian-trixie-arm64-addons.manifest.json      formato 2: as peças em ordem,
#                                                 com sha256, chave e removed
#   debian-trixie-arm64-addons.status.txt         o COMPLEMENTOS.txt
#   debian-trixie-arm64-addons.logs.tar.gz        os logs das etapas compiladas
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
NAME=debian-trixie-arm64

log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'build-rootfs-addons-arm64: %s\n' "$*" >&2; exit 1; }

base='' out=rootfs-out work='' prev='' force=() drop_base=0
while (($#)); do
  case $1 in
    --base) base=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --work) work=$2; shift 2 ;;
    --prev) prev=$2; shift 2 ;;
    --force) force=(--force); shift ;;
    --drop-base) drop_base=1; shift ;;
    *) die "opção desconhecida: $1" ;;
  esac
done
[[ -n $base ]] || die "falta --base DIR (as partes da bancada completa)"
((EUID == 0)) || die "precisa de root (overlayfs e chroot)"
[[ $(uname -m) == aarch64 ]] || die "host $(uname -m): os complementos são compilados num host ARM64"
for t in zstd python3 git tar sha256sum split chroot mount; do command -v "$t" >/dev/null || die "$t não encontrado"; done
mkdir -p "$out"
out=$(cd "$out" && pwd)
base=$(cd "$base" && pwd)
work=${work:-$(dirname "$out")/addons-work}
mkdir -p "$work"
work=$(cd "$work" && pwd)
lower=$work/lower

# ─── A bancada ──────────────────────────────────────────────────────────────

shopt -s nullglob
manifests=("$base"/*-full.manifest.json)
shopt -u nullglob
((${#manifests[@]} == 1)) || die "esperava um *-full.manifest.json em $base, achei ${#manifests[@]}"
log "conferindo as partes da bancada"
base_version=$(python3 -I - "${manifests[0]}" <<'PY'
import hashlib, json, os, sys
m = json.load(open(sys.argv[1]))
assert m.get("kind") == "trecompi-rootfs-full", "o manifesto não é de bancada completa"
d = os.path.dirname(sys.argv[1])
whole = hashlib.sha256()
for p in m["parts"]:
    h = hashlib.sha256()
    with open(os.path.join(d, p["name"]), "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
            whole.update(block)
    if h.hexdigest() != p["sha256"]:
        sys.exit(f"sha256 de {p['name']} não confere")
if whole.hexdigest() != m["sha256"]:
    sys.exit("sha256 da bancada inteira não confere")
print(m["version"])
PY
) || die "a bancada em $base não confere com o manifesto"
mapfile -t parts < <(python3 -I -c 'import json,os,sys; m=json.load(open(sys.argv[1])); [print(os.path.join(os.path.dirname(sys.argv[1]), p["name"])) for p in m["parts"]]' "${manifests[0]}")
log "bancada $base_version (${#parts[@]} partes)"

rm -rf "$lower" "$work/layers"
mkdir -p "$lower"
log "extraindo a bancada em $lower"
cat "${parts[@]}" | zstd -dcq --long=31 | tar -x --numeric-owner -p -C "$lower"
[[ -f $lower/opt/workbench/STATUS.txt ]] || die "a bancada extraída não tem /opt/workbench/STATUS.txt"
if ((drop_base)); then
  rm -f "${parts[@]}"
fi
df -h "$work" >&2

# ─── Os complementos, em peças ──────────────────────────────────────────────

prev_args=()
if [[ -n $prev ]]; then
  prev=$(cd "$prev" && pwd)
  prev_args=(--prev "$prev")
fi
rm -f "$out/$NAME-addons".*
python3 -I "$HERE/rootfs/addon_pieces.py" build --scripts "$HERE/rootfs" --base-version "$base_version" \
  --lower "$lower" --work "$work" --out "$out" "${prev_args[@]}" "${force[@]}" --only "${ADDON_STEPS:-}"
cat "$out/$NAME-addons.status.txt" >&2
rm -rf "$lower" "$work/layers"
