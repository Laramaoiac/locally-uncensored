#!/usr/bin/env bash
# Complementos da bancada completa (ARM64): roda o rootfs/addons.sh por cima
# de uma bancada completa publicada (rootfs-full-arm64-N) e empacota só o que
# mudou. O app aplica o pacote por cima da bancada instalada (Linux → Baixar
# complementos), sem baixar a bancada de novo.
#
#   sudo build-rootfs-addons-arm64.sh --base DIR [--out DIR] [--work DIR] [--drop-base]
#
#   --base DIR    as partes .tar.zst.part-NN e o -full.manifest.json da bancada
#   --out DIR     onde gravar o resultado (padrão: ./rootfs-out)
#   --work DIR    área de trabalho, com espaço para a bancada extraída e os
#                 builds (padrão: DIR de --out/../addons-work)
#   --drop-base   apaga as partes da bancada depois de extraí-las (libera
#                 espaço no runner do GitHub)
#
# Precisa de root (overlayfs, chroot) num host aarch64 com zstd, python3 e
# tar. ADDON_STEPS escolhe as etapas do addons.sh (padrão: todas).
#
# Como funciona: a bancada vira o lower de um overlay; o addons.sh roda em
# chroot no merged, com /proc, /sys, /dev e o resolv.conf do host; o que ele
# grava fica no upper. O rootfs/pack_addons.py lê o upper, deixa de fora o que
# é igual à bancada, caches e /tmp, confere ELF e segredos e escreve o tar.
#
# Saída em DIR:
#   debian-trixie-arm64-addons.tar.zst.part-00 …  zstd -9 --long=26, fatiado
#   debian-trixie-arm64-addons.manifest.json      partes, sha256, base_version
#                                                 (a bancada exigida) e removed
#   debian-trixie-arm64-addons.status.txt         o COMPLEMENTOS.txt
#   debian-trixie-arm64-addons.logs.tar.gz        os logs de cada etapa
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
NAME=debian-trixie-arm64

log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'build-rootfs-addons-arm64: %s\n' "$*" >&2; exit 1; }

base='' out=rootfs-out work='' drop_base=0
while (($#)); do
  case $1 in
    --base) base=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --work) work=$2; shift 2 ;;
    --drop-base) drop_base=1; shift ;;
    *) die "opção desconhecida: $1" ;;
  esac
done
[[ -n $base ]] || die "falta --base DIR (as partes da bancada completa)"
((EUID == 0)) || die "precisa de root (overlayfs e chroot)"
[[ $(uname -m) == aarch64 ]] || die "host $(uname -m): os complementos são compilados num host ARM64"
for t in zstd python3 tar sha256sum split chroot mount; do command -v "$t" >/dev/null || die "$t não encontrado"; done
mkdir -p "$out"
out=$(cd "$out" && pwd)
base=$(cd "$base" && pwd)
work=${work:-$(dirname "$out")/addons-work}
mkdir -p "$work"
work=$(cd "$work" && pwd)
lower=$work/lower upper=$work/upper ovl=$work/ovl-work merged=$work/merged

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

cleanup() {
  [[ -d $merged ]] || return 0
  kill_chroot
  umount -R "$merged" 2>/dev/null || umount -R -l "$merged" 2>/dev/null || true
}
# Processos que ficaram no chroot (servidores do dotnet, daemons do Gradle)
# seguram as montagens.
kill_chroot() {
  local p r
  for p in /proc/[0-9]*; do
    r=$(readlink "$p/root" 2>/dev/null) || continue
    [[ $r == "$merged" || $r == "$merged"/* ]] && kill -9 "${p#/proc/}" 2>/dev/null
  done
  sleep 1
}
trap cleanup EXIT

cleanup
rm -rf "$lower" "$upper" "$ovl" "$merged"
mkdir -p "$lower" "$upper" "$ovl" "$merged"
log "extraindo a bancada em $lower"
cat "${parts[@]}" | zstd -dcq --long=31 | tar -x --numeric-owner -p -C "$lower"
[[ -f $lower/opt/workbench/STATUS.txt ]] || die "a bancada extraída não tem /opt/workbench/STATUS.txt"
if ((drop_base)); then
  rm -f "${parts[@]}"
fi
df -h "$work" >&2

# ─── Os complementos ────────────────────────────────────────────────────────

mount -t overlay overlay -o "lowerdir=$lower,upperdir=$upper,workdir=$ovl" "$merged"
mkdir -p "$merged/proc" "$merged/sys" "$merged/dev" "$merged/mnt/trecompi"
mount -t proc proc "$merged/proc"
mount --rbind /sys "$merged/sys"
mount --make-rslave "$merged/sys"
mount --rbind /dev "$merged/dev"
mount --make-rslave "$merged/dev"
mount --bind "$(readlink -f /etc/resolv.conf)" "$merged/etc/resolv.conf"
mount --bind "$HERE" "$merged/mnt/trecompi"
mount -o remount,bind,ro "$merged/mnt/trecompi"

log "addons.sh no chroot (ADDON_STEPS=${ADDON_STEPS:-todas})"
set +e
chroot "$merged" /usr/bin/env -i \
  HOME=/root TERM=dumb LANG=C.UTF-8 LC_ALL=C.UTF-8 \
  PATH=/opt/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  ADDON_STEPS="${ADDON_STEPS:-}" \
  /bin/bash /mnt/trecompi/rootfs/addons.sh
rc=$?
set -e
cp "$merged/opt/workbench/COMPLEMENTOS.txt" "$out/$NAME-addons.status.txt" 2>/dev/null || true
tar -czf "$out/$NAME-addons.logs.tar.gz" -C "$merged/opt/workbench/logs" complementos 2>/dev/null || true
((rc == 0)) || die "addons.sh saiu com $rc"
[[ -f $out/$NAME-addons.status.txt ]] || die "addons.sh não gravou o COMPLEMENTOS.txt"
cat "$out/$NAME-addons.status.txt" >&2
grep -q '^ok ' "$out/$NAME-addons.status.txt" || die "nenhuma etapa dos complementos deu ok"
cleanup
trap - EXIT

# ─── O pacote ───────────────────────────────────────────────────────────────

prefix=$out/$NAME-addons.tar.zst.part-
rm -f "$prefix"*
log "pack_addons.py + zstd -9 --long=26 + split 1900 MiB"
python3 -I "$HERE/rootfs/pack_addons.py" --lower "$lower" --upper "$upper" --removed "$work/removed.json" 2>"$work/pack.log" |
  zstd -q -9 --long=26 -T0 | split -b 1900M -d -a 2 - "$prefix" ||
  { cat "$work/pack.log" >&2; die "pack_addons.py/zstd falhou"; }
cat "$work/pack.log" >&2
shopt -s nullglob
parts=("$prefix"*)
shopt -u nullglob
((${#parts[@]})) || die "nenhuma parte gerada"
cat "${parts[@]}" | zstd -t -q --long=26 -M64MB - || die "zstd -t falhou (ou janela acima de 64 MiB)"
sha=$(cat "${parts[@]}" | sha256sum | cut -d' ' -f1)
bytes=$(cat "${parts[@]}" | wc -c)
raw=$(cat "${parts[@]}" | zstd -dcq --long=26 | wc -c)
python3 -I - "$out/$NAME-addons.manifest.json" "$sha" "$bytes" "$raw" "$base_version" \
  "$work/removed.json" "$out/$NAME-addons.status.txt" "${parts[@]}" <<'PY'
import hashlib, json, os, sys, time
dest, sha, size, raw, base_version, removed, status, *parts = sys.argv[1:]
def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()
lines = open(status).read().splitlines()
json.dump({
    "format": 1,
    "kind": "trecompi-rootfs-addons",
    "name": "debian-trixie-arm64-addons",
    "version": sha[:16],
    "base_version": base_version,
    "sha256": sha,
    "bytes": int(size),
    "uncompressed_bytes": int(raw),
    "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "compiled": sorted(l.split(None, 1)[1] for l in lines if l.startswith("compilado ")),
    "failed": [l.split()[1] for l in lines if l.startswith("FALHOU")],
    "removed": json.load(open(removed)),
    "parts": [{"name": os.path.basename(p), "bytes": os.path.getsize(p), "sha256": digest(p)} for p in parts],
}, open(dest, "w"), indent=2)
PY
rm -rf "$lower" "$upper" "$ovl" "$merged"
log "pronto: ${#parts[@]} partes, $((bytes >> 20)) MiB compactado, $((raw >> 20)) MiB extraído, versão ${sha:0:16} (bancada $base_version)"
