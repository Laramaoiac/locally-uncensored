"""Módulos de conversão feitos por quem usa, no contrato da Mesa.

Um módulo é um arquivo .py numa das PASTAS com:

  ROUTES = {"rota": "o que ela faz"}
  identificar(caminho, nome, comeco) -> [rotas que servem]
  gerar(rota, caminho, nome, destino, alvo, sha256) -> texto; escreve o .zip DESTINO
  alvos(rota) -> ("linux", ...)      opcional
  disponivel() -> bool               opcional

O .zip traz um compilacao.json com origem_sha256, alvo e o sha256 de cada arquivo. O motor confere os três
antes de entregar. Os módulos rodam num processo à parte: um que quebre ou trave não derruba o motor.
"""

import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import zipfile

AQUI = os.path.dirname(os.path.realpath(__file__))
PASTAS = [p for p in (os.environ.get("MOTOR_MODULOS"), os.path.join(AQUI, "modulos"), "/workspace/modulos") if p]
MAX_COMECO = 8192
_vistos = {}


def _arquivos():
    r = {}
    for p in PASTAS:
        if os.path.isdir(p):
            for a in sorted(os.listdir(p)):
                c = os.path.join(p, a)
                if a.endswith(".py") and not a.startswith("_") and os.path.isfile(c):
                    with open(c, "rb") as f:
                        if re.search(rb"^ROUTES\s*=", f.read(), re.M):  # os outros .py são ajudantes dos módulos
                            r.setdefault(a[:-3], c)
    return r


def que_servem(alvo):
    """[{modulo, rota, texto, alvo}] dos módulos que aceitam o arquivo ALVO."""
    if not os.path.isfile(alvo) or not _arquivos():
        return []
    if alvo not in _vistos:
        try:
            r = subprocess.run([sys.executable, "-I", os.path.realpath(__file__), "identificar", alvo], capture_output=True, stdin=subprocess.DEVNULL, timeout=60,
                               env={**os.environ, "MOTOR_MODULOS": os.environ.get("MOTOR_MODULOS", "")})
            _vistos[alvo] = json.loads(r.stdout) if r.returncode == 0 else []
        except (OSError, ValueError, subprocess.SubprocessError):
            _vistos[alvo] = []
    return _vistos[alvo]


def comando(modulo, rota, alvo_maquina, arquivo, destino, sha):
    return [sys.executable, "-I", os.path.realpath(__file__), "gerar", modulo, rota, alvo_maquina, arquivo, destino, sha]


def conferir(pacote, alvo_maquina, sha, digest):
    """Confere o .zip de um módulo com o compilacao.json dele. DIGEST(bytes) é o SHA-256. Devolve os nomes."""
    with zipfile.ZipFile(pacote) as z:
        ruim = z.testzip()
        if ruim:
            raise ValueError(f"{ruim} está danificado")
        nomes = [i.filename for i in z.infolist() if not i.is_dir()]
        if "compilacao.json" not in nomes:
            raise ValueError("o módulo não deixou o compilacao.json")
        rel = json.loads(z.read("compilacao.json"))
        if rel.get("origem_sha256") != sha:
            raise ValueError("o produto diz que veio de outro arquivo")
        if rel.get("alvo") != alvo_maquina:
            raise ValueError(f"o produto é para {rel.get('alvo')}, e não para {alvo_maquina}")
        marcas = rel.get("sha256") or {}
        if not isinstance(marcas, dict) or not marcas:
            raise ValueError("o compilacao.json não traz o sha256 dos arquivos")
        for n, marca in marcas.items():
            if n not in nomes or digest(z.read(n)) != marca:
                raise ValueError(f"{n} não é o que o módulo registrou")
        return sorted(marcas)


# ─── no processo à parte ────────────────────────────────────────────────────


def _abrir(caminho):
    nome = os.path.basename(caminho)[:-3]
    sys.path.insert(0, os.path.dirname(caminho))
    espec = importlib.util.spec_from_file_location(nome, caminho)
    m = importlib.util.module_from_spec(espec)
    sys.modules[nome] = m
    espec.loader.exec_module(m)
    return m


def _identificar(alvo):
    with open(alvo, "rb") as f:
        comeco = f.read(MAX_COMECO)
    p, r = pathlib.Path(alvo), []
    for nome, caminho in _arquivos().items():
        try:
            m = _abrir(caminho)
            if hasattr(m, "disponivel") and not m.disponivel():
                continue
            for rota in m.identificar(p, p.name, comeco) or ():
                for a in m.alvos(rota) if hasattr(m, "alvos") else ("linux",):
                    r.append({"modulo": nome, "rota": rota, "texto": str(m.ROUTES[rota]), "alvo": a})
        except Exception as x:  # um módulo ruim não esconde os outros
            print(f"{nome}: {x!r}", file=sys.stderr)
    print(json.dumps(r, ensure_ascii=False))


def _principal(argv):
    if argv[0] == "identificar":
        return _identificar(argv[1])
    _, modulo, rota, alvo, arquivo, destino, sha = argv
    texto = _abrir(_arquivos()[modulo]).gerar(rota, pathlib.Path(arquivo), os.path.basename(arquivo), pathlib.Path(destino), alvo, sha)
    print(texto or "")
    return None


if __name__ == "__main__":
    sys.path[:] = [p for p in sys.path if os.path.realpath(p or ".") != AQUI]  # os nomes do motor não são os dos módulos
    _principal(sys.argv[1:])
