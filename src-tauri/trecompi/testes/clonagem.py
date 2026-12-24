#!/usr/bin/env python3
"""Testes do clonar (rootfs/portes/clonar) com o site inventado de site_falso.py: nada sai da máquina.

uso: python3 -I clonagem.py      (o rodar.py também roda isto, com o filtro "clonar")"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.realpath(__file__))
CASA = {**{k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}, "CLONAR_NAVEGADOR_OPCOES": ""}


def comando():
    achado = shutil.which("clonar")
    return [achado] if achado else [sys.executable, "-I", os.path.join(os.path.dirname(AQUI), "rootfs", "portes", "clonar", "clonar.py")]


def roda(argv, prazo=300):
    r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=CASA, timeout=prazo)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def exige(certo, visto):
    if not certo:
        raise AssertionError(str(visto)[-1500:])


def tem_navegador():
    rc, t = roda([*comando(), "--provar"])
    exige(rc == 0, t)


def site_inteiro(pasta):
    """O site inventado: a cópia tem de abrir igual e os mecanismos dela têm de funcionar com a internet fechada."""
    sys.path.insert(0, AQUI)
    import site_falso
    a, _, pedidos, parar = site_falso.servidor()
    try:
        rc, t = roda([*comando(), a, "--saida", pasta])
    finally:
        parar()
    exige(rc == 0, t)
    with open(os.path.join(pasta, "clone.json")) as f:
        r = json.load(f)
    exige(r["programa"] and len(r["provadas"]) >= 5 and all(x["texto"] > 0.99 for x in r["provadas"]), r)
    exige(not [p for p in pedidos if "sair" in p[2] or "privado" in p[2]], "leu o que não devia")
    rc, t = roda([sys.executable, os.path.join(AQUI, "clone_vivo.py"), os.path.join(pasta, "www")])
    exige(rc == 0 and t.count("certo ") >= 24, t)


def so_pela_rede(pasta):
    """Sem navegador, as páginas que não dependem dele vêm do mesmo jeito."""
    sys.path.insert(0, AQUI)
    import site_falso
    a, _, _, parar = site_falso.servidor()
    try:
        rc, t = roda([*comando(), a, "--saida", pasta, "--navegador", "0"])
    finally:
        parar()
    exige(rc in (0, 3), t)
    with open(os.path.join(pasta, "clone.json")) as f:
        r = json.load(f)
    exige(r["paginas"] > 20 and not r["programa"], r)


def tudo():
    r, base = [], tempfile.mkdtemp(prefix="clonagem-")
    try:
        for nome, f in (("prova", tem_navegador), ("site", lambda: site_inteiro(os.path.join(base, "site"))), ("rede", lambda: so_pela_rede(os.path.join(base, "rede")))):
            t0 = time.time()
            try:
                f()
                r.append((f"clonar {nome}", "ok", "", time.time() - t0))
            except Exception as x:
                r.append((f"clonar {nome}", "ERRO", f"{type(x).__name__} {x}", time.time() - t0))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return r


if __name__ == "__main__":
    feitos = tudo()
    for nome, estado, porque, s in feitos:
        print(f"{estado:<5} {nome} ({s:.0f} s) {porque}")
    sys.exit(any(e != "ok" for _, e, _, _ in feitos))
