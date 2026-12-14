#!/usr/bin/env python3
"""Empacota os complementos: o que o addons.sh mudou por cima da bancada.

O build-rootfs-addons-arm64.sh roda o addons.sh num overlay (lower = a
bancada completa publicada, upper = vazio). Este script lê o upper e escreve
no stdout um tar (PAX, nomes sem "./") só com o que mudou:

* arquivos, symlinks e pastas novos ou diferentes da bancada (o overlay copia
  para o upper até o que só foi aberto para escrita; igual ao lower não entra);
* o que o overlay marcou como apagado (whiteout) e o que some numa pasta
  opaca vão para a lista "removed" (--removed ARQ, JSON), que o app apaga
  antes de extrair;
* caches, /tmp, /root, /home e os pontos de montagem do chroot ficam de fora.

Confere como o finalize_rootfs.py: todo ELF de usr/ e opt/ tem de ser
AArch64, e nenhum segredo de verdade nos arquivos de texto. O relatório vai
para stderr; sai com 1 se alguma verificação falhar.
"""

import argparse
import json
import os
import stat
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from finalize_rootfs import ARM64_EXEMPT, EM_AARCH64, SCAN_MAX, elf_machine, secrets_in  # noqa: E402

EXCLUDE = (
    "tmp",
    "var/tmp",
    "var/cache/apt",
    "var/lib/apt/lists",
    "var/log",
    "root",
    "home",
    "mnt",
    "proc",
    "sys",
    "dev",
    "run",
    "etc/resolv.conf",
    "etc/hosts",
    "etc/hostname",
)
ARM64_ONLY = ("usr/", "opt/")
SCAN = ("opt/", "etc/", "usr/local/")
OPAQUE_XATTRS = ("trusted.overlay.opaque", "user.overlay.opaque")


def excluded(rel):
    return any(rel == p or rel.startswith(p + "/") for p in EXCLUDE)


def log(*args):
    print(*args, file=sys.stderr)


def lstat(path):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def whiteout(st):
    return stat.S_ISCHR(st.st_mode) and st.st_rdev == 0


def opaque(path):
    for name in OPAQUE_XATTRS:
        try:
            if os.getxattr(path, name, follow_symlinks=False) == b"y":
                return True
        except OSError:
            pass
    return False


def same_meta(a, b):
    return stat.S_IFMT(a.st_mode) == stat.S_IFMT(b.st_mode) and (a.st_mode, a.st_uid, a.st_gid) == (b.st_mode, b.st_uid, b.st_gid)


def same_content(p, q):
    with open(p, "rb") as f, open(q, "rb") as g:
        while True:
            a = f.read(1 << 20)
            if a != g.read(1 << 20):
                return False
            if not a:
                return True


def unchanged(up, low, st, lst):
    """O arquivo do upper é igual ao da bancada (cópia do overlay sem mudança)?"""
    if lst is None or not same_meta(st, lst):
        return False
    if stat.S_ISDIR(st.st_mode):
        return True
    if stat.S_ISLNK(st.st_mode):
        return os.readlink(up) == os.readlink(low)
    if stat.S_ISREG(st.st_mode):
        return st.st_size == lst.st_size and same_content(up, low)
    return False


def head_and_secrets(path, size, scan):
    with open(path, "rb") as f:
        if scan and size <= SCAN_MAX:
            data = f.read()
            return data[:20], secrets_in(data)
        return f.read(20), []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lower", required=True)
    ap.add_argument("--upper", required=True)
    ap.add_argument("--removed", required=True, help="JSON com os caminhos apagados")
    ap.add_argument("--allow-foreign", action="append", default=[], help="prefixo com ELF de outra arquitetura")
    opts = ap.parse_args()
    lower, upper = os.path.abspath(opts.lower), os.path.abspath(opts.upper)
    exempt = ARM64_EXEMPT + tuple(opts.allow_foreign)

    out = tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT)
    removed, foreign, leaks = [], [], []
    added = skipped = 0
    total = 0

    def add(rel, up, st):
        nonlocal added, total
        ti = out.gettarinfo(up, arcname=rel)
        ti.uname = ti.gname = ""
        if ti.isreg():
            scan = rel.startswith(SCAN)
            head, found = head_and_secrets(up, st.st_size, scan)
            machine = elf_machine(head)
            if machine is not None and machine != EM_AARCH64 and rel.startswith(ARM64_ONLY) and not rel.startswith(exempt):
                foreign.append(f"{rel} (e_machine {machine})")
            for label in found:
                leaks.append(f"{rel}: {label}")
            with open(up, "rb") as f:
                out.addfile(ti, f)
            total += st.st_size
        else:
            out.addfile(ti)
        added += 1

    for root, dirs, files in os.walk(upper):
        rel_root = os.path.relpath(root, upper)
        rel_root = "" if rel_root == "." else rel_root
        keep = []
        for name in sorted(dirs):
            rel = f"{rel_root}/{name}" if rel_root else name
            if excluded(rel):
                continue
            up, low = os.path.join(root, name), os.path.join(lower, rel)
            st, lst = os.lstat(up), lstat(low)
            if stat.S_ISLNK(st.st_mode):
                # os.walk lista symlinks de pasta em dirs; entram como arquivo.
                files.append(name)
                continue
            if opaque(up) and lst is not None and stat.S_ISDIR(lst.st_mode):
                present = set(os.listdir(up))
                removed.extend(f"{rel}/{n}" for n in sorted(os.listdir(low)) if n not in present)
            if lst is not None and not stat.S_ISDIR(lst.st_mode):
                removed.append(rel)
            if unchanged(up, low, st, lst):
                skipped += 1
            else:
                add(rel, up, st)
            keep.append(name)
        dirs[:] = keep
        for name in sorted(files):
            rel = f"{rel_root}/{name}" if rel_root else name
            if excluded(rel):
                continue
            up, low = os.path.join(root, name), os.path.join(lower, rel)
            st, lst = os.lstat(up), lstat(low)
            if whiteout(st):
                if lst is not None:
                    removed.append(rel)
                continue
            if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                log(f"ignorado (nem arquivo nem symlink): {rel}")
                continue
            if lst is not None and stat.S_ISDIR(lst.st_mode):
                removed.append(rel)
            if unchanged(up, low, st, lst):
                skipped += 1
                continue
            add(rel, up, st)
    out.close()

    with open(opts.removed, "w") as f:
        json.dump(removed, f, indent=1)

    log(f"complementos: {added} entradas ({total >> 20} MiB em arquivos), {skipped} iguais à bancada, {len(removed)} apagadas")
    bad = False
    if foreign:
        bad = True
        log(f"ELF que não é AArch64 ({len(foreign)}):")
        for e in foreign[:50]:
            log(f"  {e}")
    if leaks:
        bad = True
        log(f"possíveis segredos ({len(leaks)}):")
        for e in leaks[:50]:
            log(f"  {e}")
    if bad:
        sys.exit(1)
    log("verificações ok")


if __name__ == "__main__":
    main()
