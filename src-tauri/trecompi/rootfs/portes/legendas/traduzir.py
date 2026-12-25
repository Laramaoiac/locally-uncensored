#!/usr/bin/env python3
"""traduzir: traduz textos de programas, jogos e documentos entre 101 línguas, sem internet e sem mexer nos códigos deles.

    traduzir "TEXTO"… [--para LÍNGUA]              mostra a tradução
    traduzir --lista ENTRADA.json --saida SAIDA.json [--para LÍNGUA] [--de LÍNGUA] [--modelo auto|leve|forte] [--fios N]
    traduzir linguas [--json]                      as línguas que ele sabe

A ENTRADA é uma lista de textos; a SAIDA, {texto: [tradução, aviso ou null]}. O que já foi traduzido fica guardado: um
trabalho cortado continua de onde parou, e o mesmo texto não é traduzido duas vezes.
"""

import argparse
import contextlib
import fcntl
import json
import os
import sqlite3
import sys
import time

AQUI = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, AQUI)
if not os.path.exists(os.path.join(AQUI, "idioma.py")):  # no código-fonte ele mora com o motor
    sys.path.append(os.path.join(AQUI, "..", ".."))

import idioma  # noqa: E402
import modelos  # noqa: E402
import tradutor  # noqa: E402

VERSAO = 1  # muda quando o mesmo modelo passa a traduzir de outro jeito
MINIMO = 2000  # MB livres para o modelo grande


def diz(texto=""):
    print(texto, flush=True)


def livre_mb():
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            return next(int(x.split()[1]) for x in f if x.startswith("MemAvailable")) >> 10
    except (OSError, StopIteration, ValueError):
        return 2048


def nucleos():
    """Os núcleos fortes entre os que este trabalho pode usar: os econômicos de um celular fazem os outros esperar."""
    f = []
    for n in os.sched_getaffinity(0):
        try:
            with open(f"/sys/devices/system/cpu/cpu{n}/cpufreq/cpuinfo_max_freq", encoding="ascii") as x:
                f.append(int(x.read()))
        except (OSError, ValueError):
            f.append(0)
    return sum(x >= 0.7 * max(f) for x in f)


@contextlib.contextmanager
def a_vez():
    """Dois tradutores grandes juntos não cabem na memória de um celular, e um atrasa o outro."""
    os.makedirs(modelos.pasta(), exist_ok=True)
    with open(os.path.join(modelos.pasta(), ".traduzindo"), "w", encoding="ascii") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            diz("outro trabalho está traduzindo: espero ele terminar")
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def tempo(s):
    return f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min" if s < 5400 else f"{s / 3600:.1f} h".replace(".", ",")


class Memoria:
    """O que já foi traduzido neste aparelho."""

    def __init__(self, para, quem):
        self.para, self.quem = para, f"{quem} {VERSAO}"
        p = os.environ.get("TRADUZIR_MEMORIA") or os.path.expanduser("~/.cache/trecompi-traducoes.sqlite")
        self.b = None
        with contextlib.suppress(OSError, sqlite3.Error):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            self.b = sqlite3.connect(p, timeout=30)
            self.b.execute("CREATE TABLE IF NOT EXISTS feito (para TEXT, quem TEXT, texto TEXT, novo TEXT, aviso TEXT, PRIMARY KEY (para, quem, texto)) WITHOUT ROWID")

    def achar(self, textos):
        r = {}
        with contextlib.suppress(sqlite3.Error, AttributeError):
            for t in textos:
                # A correção de uma pessoa vale mais que qualquer modelo.
                x = self.b.execute("SELECT novo, aviso FROM feito WHERE para=? AND texto=? AND quem IN ('gente', ?) ORDER BY quem='gente' DESC LIMIT 1",
                                   (self.para, t, self.quem)).fetchone()
                if x:
                    r[t] = tuple(x)
        return r

    def guardar(self, prontos, quem=None):
        with contextlib.suppress(sqlite3.Error, AttributeError), self.b:
            self.b.executemany("INSERT OR REPLACE INTO feito VALUES (?, ?, ?, ?, ?)", [(self.para, quem or self.quem, t, n, a) for t, (n, a) in prontos.items()])


def escolher(pedido, para, de):
    """Os modelos a tentar, do melhor para o que gasta menos memória."""
    C = modelos.CATALOGO
    leve = C["ingles"] if (de, para) == ("en", "pt-BR") else C["linguas-leve"]
    if pedido == "leve":
        return [leve]
    if pedido == "forte":
        return [C["tradutor"]]
    if livre_mb() >= MINIMO + (0 if not modelos.falta(C["tradutor"]) else 300):
        return [C["tradutor"], leve]
    diz(f"há {livre_mb()} MB de memória livre: uso o tradutor pequeno (feche outros apps para o grande caber)")
    return [leve]


def abrir(m, de, para, fios):
    pasta = modelos.baixar(m, diz)
    if m.nome == "tradutor":
        return tradutor.Grande(os.path.join(pasta, m.arquivos[0].nome), para, fios, livre_mb())
    if m.nome != "ingles":
        if not de:
            raise modelos.Erro("o tradutor pequeno precisa saber de que língua é o texto: use --de")
        for li in (de, para):
            if not tradutor.conhece(pasta, li):
                raise modelos.Erro(f"o tradutor pequeno não sabe {idioma.nome(li)}, e o grande não coube na memória")
    return tradutor.Pequeno(pasta, de, para, 1, fios)


def traduzir(textos, para, de=None, pedido="auto", fios=4):
    """{texto: (tradução, aviso)}, guardando na memória o que vai ficando pronto."""
    with a_vez():
        return _traduzir(textos, para, de or idioma.detectar(textos), pedido, fios)


def _traduzir(textos, para, de, pedido, fios):
    r, erro = {}, None
    fila = escolher(pedido, para, de)
    for i, m in enumerate(fila):
        memoria = Memoria(para, m.nome)
        r.update(memoria.achar([t for t in textos if t not in r]))
        falta = [t for t in textos if t not in r]
        if not falta:
            break
        if len(falta) < len(textos):
            diz(f"{len(textos) - len(falta)} de {len(textos)} já estavam traduzidos: continuo dos outros")
        motor = None
        try:
            motor = abrir(m, de, para, fios)
            letras, t0 = sum(map(len, falta)), time.monotonic()
            pesos, visto = {}, [t0, 0]
            quantos = f"{len(falta)} texto{'s' if len(falta) > 1 else ''}"
            diz(f"traduzindo {quantos}{f' do {idioma.nome(de)}' if de else ''} para o {idioma.nome(para)} com o {m.titulo}")

            def guardar(prontos, memoria=memoria, pesos=pesos, letras=letras, t0=t0, visto=visto, falta=falta):
                memoria.guardar(prontos)
                r.update(prontos)
                pesos["feito"] = pesos.get("feito", 0) + sum(map(len, prontos))
                agora = time.monotonic()
                if agora - visto[0] > 8 and pesos["feito"] < letras:
                    visto[0] = agora
                    resta = (agora - t0) * (letras - pesos["feito"]) / pesos["feito"] if agora - t0 > 30 else 0
                    diz(f"  {100 * pesos['feito'] // letras}% dos textos" + (f"; faltam uns {tempo(resta)}" if resta else ""))
            r.update(tradutor.traduzir(motor, falta, guardar=guardar))
            diz(f"{quantos} em {tempo(time.monotonic() - t0)}")
            return r
        except tradutor.Fechou as x:
            erro = f"o tradutor fechou no meio ({x}); quase sempre é falta de memória"
        except modelos.Erro as x:
            erro = str(x)
        finally:
            if motor:
                motor.fechar()
        if i + 1 < len(fila):
            diz(f"aviso: {erro}. Sigo com o tradutor pequeno")
    if erro and any(t not in r for t in textos):
        raise modelos.Erro(erro)
    return r


def falas(frases, para, de, pedido="auto", fios=4):
    """{fala: tradução}, sem as que não saíram."""
    prontas = {f: t for f in frases if (de, para) == ("en", "pt-BR") and (t := tradutor.feita(f))}
    resto = list(dict.fromkeys(f for f in frases if f not in prontas))
    return prontas | {f: t for f, (t, aviso) in (traduzir(resto, para, de, pedido, fios) if resto else {}).items() if aviso != tradutor.NAO_SAIU}


def cmd_linguas(a):
    if a.json:
        diz(json.dumps([{"id": x.cod, "nome": x.nome, "propria": x.propria} for x in idioma.LINGUAS.values()], ensure_ascii=False))
    else:
        for x in idioma.LINGUAS.values():
            diz(f"{x.cod:<6} {x.nome} ({x.propria})")
    return 0


def main(argv):
    p = argparse.ArgumentParser(prog="traduzir", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS)
    if argv[:1] == ["linguas"]:
        p.add_argument("--json", action="store_true")
        return cmd_linguas(p.parse_args(argv[1:]))
    p.add_argument("textos", nargs="*")
    p.add_argument("--lista")
    p.add_argument("--saida")
    p.add_argument("--para", default=idioma.PADRAO)
    p.add_argument("--de")
    p.add_argument("--modelo", choices=("auto", "leve", "forte"), default="auto")
    p.add_argument("--fios", type=int, default=nucleos())
    p.add_argument("--guardar", help=argparse.SUPPRESS)  # {texto: tradução} corrigidas por uma pessoa
    a = p.parse_args(argv)
    try:
        para, de = idioma.achar(a.para), a.de and idioma.achar(a.de)
        if not para or a.de and not de:
            raise modelos.Erro(f'não conheço a língua "{a.para if not para else a.de}": veja traduzir linguas')
        if a.guardar:
            with open(a.guardar, encoding="utf-8") as f:
                Memoria(para, "").guardar({t: (n, None) for t, n in json.load(f).items()}, "gente")
            return 0
        if a.lista:
            with open(a.lista, encoding="utf-8") as f:
                textos = list(dict.fromkeys(json.load(f)))
        elif a.textos:
            textos = a.textos
        else:
            raise modelos.Erro("diga o que traduzir (traduzir --help mostra como)")
        r = traduzir(textos, para, de, a.modelo, a.fios)
        if a.saida:
            with open(a.saida + ".novo", "w", encoding="utf-8") as f:
                json.dump(r, f, ensure_ascii=False)
            os.replace(a.saida + ".novo", a.saida)
        else:
            for t in textos:
                diz(r[t][0] + (f"   [{r[t][1]}]" if r[t][1] else ""))
        return 0
    except modelos.Erro as x:
        diz(f"erro: {x}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
