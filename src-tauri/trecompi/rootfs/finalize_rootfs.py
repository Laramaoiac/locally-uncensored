#!/usr/bin/env python3
"""Transforma o tar do `docker export` no rootfs do Trecompi e confere o resultado.

Lê o tar no stdin e escreve o rootfs no stdout (PAX, nomes sem "./"):

* /etc/resolv.conf, /etc/hosts e /etc/hostname ganham conteúdo próprio (no
  container eles são montados pelo Docker e saem vazios no export);
* .dockerenv, dispositivos e FIFOs saem (o PRoot usa os do Android);
* symlinks quebrados em opt/, root/ e usr/local/ fazem falhar, nos outros
  lugares só aparecem no relatório;
* todo ELF de usr/, opt/venv/ e opt/tools/ tem de ser AArch64;
* os caminhos de REQUIRED têm de existir (seguindo symlinks);
* nenhum segredo de verdade em opt/workbench/, root/ e etc/ (valores de
  exemplo da documentação, como AKIAIOSFODNN7EXAMPLE, não contam).

O relatório vai para stderr. Sai com 1 se alguma verificação falhar.

Opções (bancada completa):
  --public-trees ARQ  nomes de repositórios (um por linha) clonados do GitHub
                      como estão em opt/workbench/<nome>/: neles só o
                      .git/config é procurado por segredos (o resto já é
                      público), e symlinks quebrados só geram aviso
  --lenient           symlinks quebrados viram aviso também fora deles
  --require CAMINHO   mais um caminho obrigatório (repetível)

Os binários x86-64 do box64 (usr/lib/box64-*) são esperados e não contam.
"""

import argparse
import io
import posixpath
import re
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
# Bibliotecas x86-64 que o box64 carrega no lugar das do programa emulado, e o
# bash x86-64 que ele instala para rodar scripts de instaladores emulados.
# A libc que o zig já compilou para os outros alvos também é de outra arquitetura.
ARM64_EXEMPT = ("usr/lib/box64-", "usr/local/bin/box64-bash", "opt/bench/zig/cache/")
EM_AARCH64 = 183
SCAN_DIRS = ("opt/workbench/", "root/", "etc/")
SCAN_MAX = 8 << 20
# Chave privada só conta com o corpo base64; o cabeçalho sozinho aparece em
# scanners e checklists de segredos.
SECRETS = [
    ("github-token", re.compile(rb"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b")),
    ("github-pat", re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{60,}")),
    ("aws-key", re.compile(rb"\bAKIA[0-9A-Z]{16}\b")),
    (
        "private-key",
        re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----\r?\n(?:[A-Za-z0-9+/=]{40,}\r?\n){3}"),
    ),
    ("google-access-token", re.compile(rb"\bya29\.[0-9A-Za-z_-]{30,}")),
    ("google-refresh-token", re.compile(rb"\b1//0[0-9A-Za-z_-]{30,}")),
    ("slack-token", re.compile(rb"\bxox[abprs]-[0-9A-Za-z-]{20,}")),
    ("anthropic-key", re.compile(rb"\bsk-ant-[A-Za-z0-9_-]{30,}")),
]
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
    """Repassa um arquivo do tar guardando o cabeçalho ELF e, se `keep`, o conteúdo."""

    def __init__(self, f, keep):
        self.f = f
        self.head = b""
        self.data = bytearray() if keep else None

    def read(self, n=-1):
        data = self.f.read(n)
        if len(self.head) < 20:
            self.head += data[: 20 - len(self.head)]
        if self.data is not None:
            self.data += data
        return data


def placeholder(value):
    """Valor de documentação/teste: EXAMPLE, poucos caracteres ou repetição longa."""
    body = value.split(b"-----")[-1] if value.startswith(b"-----") else re.split(rb"[_.]", value, maxsplit=1)[-1]
    return b"EXAMPLE" in value.upper() or len(set(body)) <= 4 or re.search(rb"(.)\1{7}", body) is not None


def secrets_in(data):
    if b"\0" in data[:8000]:
        return []
    return sorted({label for label, rx in SECRETS for m in rx.finditer(data) if not placeholder(m.group(0))})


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


def git_config(name):
    return name.endswith("/config") and "/.git/" in name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--public-trees")
    ap.add_argument("--lenient", action="store_true")
    ap.add_argument("--require", action="append", default=[])
    opts = ap.parse_args()
    public = ()
    if opts.public_trees:
        with open(opts.public_trees) as f:
            public = tuple(f"opt/workbench/{n.strip()}/" for n in f if n.strip())
    required = REQUIRED + opts.require

    src = tarfile.open(fileobj=sys.stdin.buffer, mode="r|")
    dst = tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT)
    kinds, links, elf, leaks = {}, {}, {}, []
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
            scan = name.startswith(SCAN_DIRS) and m.size <= SCAN_MAX and (not name.startswith(public) or git_config(name))
            f = Sniff(src.extractfile(m), scan)
            dst.addfile(m, f)
            mach = elf_machine(f.head)
            if mach is not None:
                elf[name] = mach
            if f.data is not None:
                leaks += [(name, label) for label in secrets_in(bytes(f.data))]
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
    strict = [] if opts.lenient else [n for n in dangling if n.startswith(STRICT_LINK_DIRS) and not n.startswith(public)]
    in_repos = sum(1 for n in dangling if n.startswith(public))
    if in_repos:
        log(f"aviso: {in_repos} symlinks quebrados dentro dos repositórios clonados")
    for n in dangling:
        if not n.startswith(public):
            log(f"{'ERRO' if n in strict else 'aviso'}: symlink quebrado /{n} -> {links[n]}")
    ok &= not strict

    wrong = sorted(
        n for n, mach in elf.items() if mach != EM_AARCH64 and n.startswith(ARM64_ONLY_DIRS) and not n.startswith(ARM64_EXEMPT)
    )
    for n in wrong[:20]:
        log(f"ERRO: /{n} é ELF de outra arquitetura (e_machine {elf[n]})")
    other = sum(1 for n, mach in elf.items() if mach != EM_AARCH64 and not n.startswith(ARM64_ONLY_DIRS))
    if other:
        log(f"aviso: {other} ELF não-AArch64 fora de usr/, opt/venv/ e opt/tools/ (binários dentro de repositórios)")
    ok &= not wrong

    for name, label in leaks:
        log(f"ERRO: segredo ({label}) em /{name}")
    ok &= not leaks

    for path in required:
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
