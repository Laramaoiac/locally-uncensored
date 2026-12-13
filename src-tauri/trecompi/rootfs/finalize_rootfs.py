#!/usr/bin/env python3
"""Transforma o tar do `docker export` no rootfs do Trecompi e confere o resultado.

Lê o tar no stdin e escreve o rootfs no stdout (PAX, nomes sem "./"):

* /etc/resolv.conf, /etc/hosts e /etc/hostname ganham conteúdo próprio (no
  container eles são montados pelo Docker e saem vazios no export);
* .dockerenv, dispositivos e FIFOs saem (o PRoot usa os do Android);
* symlinks quebrados em opt/, root/ e usr/local/ fazem falhar, nos outros
  lugares só aparecem no relatório;
* todo ELF de usr/, opt/venv/ e opt/tools/ tem de ser AArch64;
* os caminhos de REQUIRED têm de existir (seguindo symlinks).

O relatório vai para stderr. Sai com 1 se alguma verificação falhar.
"""

import io
import posixpath
import struct
import sys
import tarfile
import time

RESOLV_CONF = b"nameserver 8.8.8.8\nnameserver 1.1.1.1\n"
REPLACE = {
    "etc/resolv.conf": RESOLV_CONF,
    "etc/hostname": b"trecompi\n",
    "etc/hosts": b"127.0.0.1\tlocalhost\n127.0.1.1\ttrecompi\n::1\tlocalhost ip6-localhost ip6-loopback\n",
}
DROP = {".dockerenv"}
STRICT_LINK_DIRS = ("opt/", "root/", "usr/local/")
ARM64_ONLY_DIRS = ("usr/", "opt/venv/", "opt/tools/")
EM_AARCH64 = 183
REQUIRED = [
    "usr/bin/env",
    "usr/bin/bash",
    "usr/bin/java",
    "usr/bin/git",
    "usr/bin/gcc",
    "usr/bin/curl",
    "etc/ssl/certs/ca-certificates.crt",
    "opt/venv/bin/python3",
    "opt/venv/bin/python",
    "opt/venv/bin/colab",
    "root/.local/bin/colab",
    "usr/local/bin/colab",
    "usr/local/bin/apktool",
    "usr/local/bin/uber-apk-signer",
    "opt/tools/apktool.jar",
    "opt/tools/uber-apk-signer.jar",
    "opt/workbench/scripts/env.sh",
    "opt/workbench/scripts/doctor.sh",
]


class Sniff:
    """Repassa um arquivo do tar guardando os primeiros 20 bytes (cabeçalho ELF)."""

    def __init__(self, f):
        self.f = f
        self.head = b""

    def read(self, n=-1):
        data = self.f.read(n)
        if len(self.head) < 20:
            self.head += data[: 20 - len(self.head)]
        return data


def elf_machine(head):
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    fmt = "<H" if head[5] == 1 else ">H"
    return struct.unpack(fmt, head[18:20])[0]


def norm(name):
    name = name[2:] if name.startswith("./") else name
    return name.rstrip("/")


def resolve(path, kinds, links, depth=0):
    """Segue symlinks dentro do rootfs; devolve o caminho final ou None."""
    if depth > 40:
        return None
    parts = [p for p in path.split("/") if p]
    cur = ""
    for i, part in enumerate(parts):
        if part == "..":
            cur = posixpath.dirname(cur)
            continue
        nxt = f"{cur}/{part}" if cur else part
        if nxt in links:
            target = links[nxt]
            base = "" if target.startswith("/") else posixpath.dirname(nxt)
            joined = posixpath.normpath(posixpath.join("/" + base, target)).lstrip("/")
            nxt = resolve(joined, kinds, links, depth + 1)
            if nxt is None:
                return None
        elif nxt not in kinds and nxt != "":
            return None
        cur = nxt
    return cur


def log(*args):
    print(*args, file=sys.stderr)


def main():
    src = tarfile.open(fileobj=sys.stdin.buffer, mode="r|")
    dst = tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT)
    kinds, links, elf = {}, {}, {}
    seen_replace = set()
    count = 0
    for m in src:
        name = norm(m.name)
        if not name or name in DROP or m.ischr() or m.isblk() or m.isfifo():
            continue
        if name in REPLACE:
            seen_replace.add(name)
            continue
        m.name = name
        kinds[name] = m.type
        if m.islnk():
            # Hardlink: mesmo conteúdo (e mesmo ELF) do arquivo de origem.
            m.linkname = norm(m.linkname)
            kinds[name] = kinds.get(m.linkname, tarfile.REGTYPE)
            if m.linkname in elf:
                elf[name] = elf[m.linkname]
        if m.issym():
            links[name] = m.linkname
        if m.isreg():
            f = Sniff(src.extractfile(m))
            dst.addfile(m, f)
            mach = elf_machine(f.head)
            if mach is not None:
                elf[name] = mach
        else:
            dst.addfile(m)
        count += 1
    for name, data in REPLACE.items():
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = int(time.time())
        dst.addfile(info, io.BytesIO(data))
        kinds[name] = tarfile.REGTYPE
        links.pop(name, None)
    dst.close()

    ok = True
    log(f"rootfs: {count} entradas, {len(elf)} ELF; reescritos: {', '.join(sorted(REPLACE))}")

    dangling = sorted(n for n in links if resolve(n, kinds, links) is None)
    strict = [n for n in dangling if n.startswith(STRICT_LINK_DIRS)]
    for n in dangling:
        log(f"{'ERRO' if n in strict else 'aviso'}: symlink quebrado /{n} -> {links[n]}")
    ok &= not strict

    wrong = sorted(n for n, mach in elf.items() if mach != EM_AARCH64 and n.startswith(ARM64_ONLY_DIRS))
    for n in wrong[:20]:
        log(f"ERRO: /{n} é ELF de outra arquitetura (e_machine {elf[n]})")
    other = sum(1 for n, mach in elf.items() if mach != EM_AARCH64 and not n.startswith(ARM64_ONLY_DIRS))
    if other:
        log(f"aviso: {other} ELF não-AArch64 fora de usr/, opt/venv/ e opt/tools/ (binários dentro de repositórios)")
    ok &= not wrong

    for path in REQUIRED:
        final = resolve(path, kinds, links)
        if final is None or kinds.get(final) != tarfile.REGTYPE:
            log(f"ERRO: falta /{path}")
            ok = False
    java = resolve("usr/bin/java", kinds, links)
    python = resolve("opt/venv/bin/python3", kinds, links)
    for label, path in (("java", java), ("python3", python), ("bash", "usr/bin/bash")):
        if path and elf.get(path) != EM_AARCH64:
            log(f"ERRO: {label} (/{path}) não é ELF AArch64")
            ok = False
        elif path:
            log(f"ok: {label} -> /{path} (AArch64)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
