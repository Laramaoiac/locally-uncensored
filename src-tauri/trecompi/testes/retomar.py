"""Derruba o motor no meio do trabalho, manda continuar e compara com o trabalho feito de uma vez só.

uso: python3 retomar.py PASTA [-n VEZES] [--semente S] [filtro...]    como root (usa um espaço de PIDs para derrubar tudo junto)
PASTA é a mesma do rodar.py: usa as amostras e os casos dele.
"""

import concurrent.futures
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import zipfile

arg = sys.argv[1:]
VEZES = int(arg.pop(arg.index("-n") + 1)) if "-n" in arg else 3
SEMENTE = int(arg.pop(arg.index("--semente") + 1)) if "--semente" in arg else 1
FILTRO = [a for a in arg[1:] if a not in ("-n", "--semente")]
sys.argv = [sys.argv[0], arg[0]]

import rodar  # noqa: E402

BASE = os.path.join(rodar.PASTA, "retomar")
# O que muda de uma rodada para outra sem ninguém interromper: hora, tempo gasto, porta, pasta de trabalho.
MIDIA = (".mp4", ".webm", ".ogg", ".mp3")
RUIDO = re.compile(r"\d+[.,]\d+ s|\d+ ms|\d\d:\d\d(:\d\d)?|\d{4}-\d\d-\d\d|/tmp/\S+|\bpid \d+")


def ambiente(pasta):
    return {**rodar.AMBIENTE, "MOTOR_CEREBRO": os.path.join(pasta, "memoria")}


def ler(caminho):
    """O conteúdo que importa. Mudam sem ninguém interromper: a hora e a assinatura num zip, a hora numa ficha, e os bytes de
    um vídeo ou som conforme o número de tarefas."""
    if zipfile.is_zipfile(caminho):
        with zipfile.ZipFile(caminho) as z:
            return hashlib.sha256(json.dumps(sorted((i.filename, 0 if i.filename.endswith(MIDIA) else i.CRC) for i in z.infolist()
                                                    if not i.filename.startswith("META-INF/"))).encode()).hexdigest()
    if caminho.endswith(MIDIA):
        return round(os.path.getsize(caminho) / 4096)
    with open(caminho, "rb") as f:
        b = f.read()
    if caminho.endswith(".json"):
        b = re.sub(rb'"(Timestamp|segundos|inicio|criado)": [^,}]+', b"", b)
    return hashlib.sha256(b).hexdigest()


def retrato(saida):
    r = {}
    for base, _, fs in os.walk(saida):
        for a in fs:
            c = os.path.join(base, a)
            rel = os.path.relpath(c, saida)
            # Do diário pode sobrar um pedaço, se a queda foi enquanto o motor o apagava: sem o trabalho.json não vale nada.
            if rel.startswith(("logs/", ".andamento/")) or rel in ("RELATORIO.txt", "relatorio.json") or rel.endswith(".idsig"):
                continue
            r[rel] = os.readlink(c) if os.path.islink(c) else ler(c)
    with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
        rel = json.load(f)
    etapas = [(e["id"], e["estado"], RUIDO.sub("#", e["resumo"].replace(saida, "@")), e["saida"], e["principal"], e["log"]) for e in rel["etapas"]]
    return r, etapas, rel


def diferenca(a, b):
    (fa, ea, _), (fb, eb, _) = a, b
    if ea != eb:
        return "etapas: " + "; ".join(f"{x} em vez de {y}" for x, y in zip(eb, ea) if x != y)[:600] + ("" if len(ea) == len(eb) else f" ({len(eb)} em vez de {len(ea)})")
    muda = sorted(k for k in fa.keys() | fb.keys() if fa.get(k) != fb.get(k))
    return f"{len(muda)} arquivos: " + ", ".join(f"{k} ({'sobra' if k not in fa else 'falta' if k not in fb else 'outro'})" for k in muda[:6]) if muda else ""


def motor(argv, pasta, matar=None):
    """Roda o motor; com MATAR, derruba ele e tudo o que ele abriu depois desse tempo. Devolve (código, texto)."""
    p = subprocess.Popen([*(["unshare", "-p", "-f", "--mount-proc", "--kill-child"] if matar else []), sys.executable, "-I", rodar.MOTOR, *argv], env=ambiente(pasta),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    try:
        t = p.communicate(timeout=matar or 900)[0]
    except subprocess.TimeoutExpired:
        p.kill()
        t = p.communicate()[0]
        if not matar:
            raise
    return p.returncode, t.decode(errors="replace")


def caso(c):
    amostra, para, *_, precisa = c
    nome = amostra + (f" → {para}" if para else "")
    alvo = os.path.join(rodar.PASTA, "amostras", amostra)
    if rodar.ha(precisa) or not os.path.exists(alvo):
        return nome, "pulado", "", 0, 0
    pasta = os.path.join(BASE, re.sub(r"\W+", "-", nome))
    shutil.rmtree(pasta, ignore_errors=True)
    os.makedirs(pasta)
    saida, sorte = os.path.join(pasta, "saida"), random.Random(f"{SEMENTE} {nome}")

    def inteiro():
        shutil.rmtree(saida, ignore_errors=True)
        shutil.rmtree(os.path.join(pasta, "memoria"), ignore_errors=True)
        t0 = time.time()
        rc, t = motor([alvo, *(["--para", para] if para else []), "--saida", saida], pasta)
        if rc:
            raise rodar.Falhou(f"o motor saiu com {rc}: {t[-600:]}")
        return retrato(saida), time.time() - t0
    try:
        a, dura = inteiro()
        natural = diferenca(a, inteiro()[0])
        if natural:
            return nome, "pulado", "duas rodadas inteiras já saem diferentes: " + natural[:200], 0, 0
        retomadas = reusados = 0
        for v in range(VEZES):
            shutil.rmtree(saida, ignore_errors=True)
            shutil.rmtree(os.path.join(pasta, "memoria"), ignore_errors=True)
            motor([alvo, *(["--para", para] if para else []), "--saida", saida], pasta, matar=sorte.uniform(0.1, 1) * dura)
            quedas = 1
            while os.path.isfile(os.path.join(saida, ".andamento", "trabalho.json")):
                de_novo = quedas < 2 and sorte.random() < 0.4  # na terceira queda no mesmo ponto o motor pula a etapa
                rc, t = motor(["continuar", saida], pasta, matar=sorte.uniform(0.1, 1) * dura if de_novo else None)
                if de_novo:
                    quedas += 1
                    continue
                if rc:
                    raise rodar.Falhou(f"continuar saiu com {rc}: {t[-600:]}")
                retomadas += 1
            if not os.path.isfile(os.path.join(saida, "relatorio.json")):
                continue  # caiu antes de o trabalho começar
            b = retrato(saida)
            d = diferenca(a, b)
            if d:
                shutil.copytree(saida, os.path.join(pasta, "errada"), symlinks=True, dirs_exist_ok=True)
                raise rodar.Falhou(f"vez {v + 1}, {quedas} quedas: {d}")
            reusados += b[2]["aproveitados"]
    except (rodar.Falhou, OSError, ValueError, KeyError, subprocess.SubprocessError) as x:
        return nome, "ERRO", f"{type(x).__name__}: {x}", 0, 0
    return nome, "ok", "", retomadas, reusados


def main():
    if not os.path.isdir(os.path.join(rodar.PASTA, "amostras")):
        rodar.amostras.criar(os.path.join(rodar.PASTA, "amostras"))
    casos = [c for c in rodar.CASOS if not FILTRO or any(f in c[0] or f == c[1] for f in FILTRO)]
    with concurrent.futures.ThreadPoolExecutor(int(os.environ.get("TESTES_JUNTOS", os.cpu_count() or 2))) as ex:
        r = list(ex.map(caso, casos))
    for nome, estado, porque, *_ in r:
        if porque:
            print(f"{estado:<7}{nome:<32}{porque}")
    print(f"{sum(x[1] == 'ok' for x in r)} certos, {sum(x[1] == 'ERRO' for x in r)} errados, {sum(x[1] == 'pulado' for x in r)} pulados; "
          f"{sum(x[3] for x in r)} trabalhos continuados, {sum(x[4] for x in r)} comandos aproveitados")
    return any(x[1] == "ERRO" for x in r)


if __name__ == "__main__":
    sys.exit(main())
