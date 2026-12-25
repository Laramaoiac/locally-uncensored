"""Os jogos em que os textos ficam dentro dos pacotes do motor deles: aqui se montam amostras como cada motor grava, e se confere o
que o `motor traduzir` entrega. Quem roda é o traducoes.py; T é um Trabalho dele.
"""

import json
import os
import pickle
import shutil
import struct
import subprocess
import sys
import time
import types
import zipfile
import zlib

AQUI = os.path.dirname(os.path.realpath(__file__))
sys.path[:0] = [AQUI, os.path.join(os.path.dirname(AQUI), "rootfs")]
import amostras  # noqa: E402
import textos  # noqa: E402
import textos_jogos  # noqa: E402



class Falta(Exception):
    """O caso precisa de uma ferramenta que não há aqui."""


ALFABETO = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 .,;:!?'\"-()"


def de_dentro(caminho):
    with zipfile.ZipFile(caminho) as z:
        return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}


def fonte(letras=ALFABETO, nome="Prova"):
    """Uma fonte de letra de verdade, TrueType, em que cada letra é um retângulo."""
    letras = sorted(set(letras))
    n = len(letras) + 1
    glifo = struct.pack(">hhhhh", 1, 50, 0, 450, 700) + struct.pack(">HH", 3, 0) + bytes([1] * 4) + struct.pack(">hhhh", 50, 0, 400, 0) + struct.pack(">hhhh", 0, 700, 0, -700)
    glifo += b"\0" * (-len(glifo) % 4)
    nomes = [(i, t.encode("utf-16-be")) for i, t in ((1, nome), (2, "Regular"), (4, nome), (6, nome))]
    regs, texto = b"", b""
    for i, t in nomes:
        regs += struct.pack(">HHHHHH", 3, 1, 1033, i, len(t), len(texto))
        texto += t
    grupos = b"".join(struct.pack(">III", ord(c), ord(c), g) for g, c in enumerate(letras, 1))
    segs = [(ord(c), g) for g, c in enumerate(letras, 1)] + [(0xFFFF, 0)]
    k = len(segs)
    f4 = struct.pack(">HHHH", k * 2, 0, 0, 0) + b"".join(struct.pack(">H", c) for c, _ in segs) + b"\0\0" + b"".join(struct.pack(">H", c) for c, _ in segs)
    f4 += b"".join(struct.pack(">H", (g - c) & 0xFFFF) for c, g in segs[:-1]) + struct.pack(">H", 1) + b"\0\0" * k
    f4 = struct.pack(">HHH", 4, len(f4) + 6, 0) + f4
    tabelas = {
        "OS/2": struct.pack(">HhHHH", 4, 500, 400, 5, 0) + b"\0" * 20 + b"\0" * 12 + struct.pack(">IIII", 1, 0, 0, 0) + b"PROV" + struct.pack(">HHHhhhHH", 64, 32, 122, 800, -200, 0, 900, 250) + struct.pack(">II", 1, 0)
        + struct.pack(">hhHHH", 500, 700, 0, 32, 1),
        "cmap": struct.pack(">HHHHIHHI", 0, 2, 3, 1, 20, 3, 10, 20 + len(f4)) + f4 + struct.pack(">HHIII", 12, 0, 16 + len(grupos), 0, len(letras)) + grupos,
        "glyf": glifo * n,
        "head": struct.pack(">IIIIHHQQhhhhHHhhh", 0x10000, 0x10000, 0, 0x5F0F3CF5, 3, 1000, 0, 0, 0, -200, 500, 800, 0, 8, 2, 1, 0),
        "hhea": struct.pack(">IhhhHhhhhhh", 0x10000, 800, -200, 0, 500, 50, 50, 450, 1, 0, 0) + b"\0" * 10 + struct.pack(">H", n),
        "hmtx": struct.pack(">Hh", 500, 50) * n,
        "loca": b"".join(struct.pack(">I", i * len(glifo)) for i in range(n + 1)),
        "maxp": struct.pack(">IHHHHHHHHHHHHHH", 0x10000, n, 4, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0),
        "name": struct.pack(">HHH", 0, len(nomes), 6 + len(regs)) + regs + texto,
        "post": struct.pack(">IIhhIIIII", 0x30000, 0, -100, 50, 0, 0, 0, 0, 0),
    }
    pos, dir_, corpo = 12 + 16 * len(tabelas), b"", b""
    for t, b in tabelas.items():
        cheio = b + b"\0" * (-len(b) % 4)
        dir_ += t.encode() + struct.pack(">III", sum(struct.unpack(f">{len(cheio) // 4}I", cheio)) & 0xFFFFFFFF, pos + len(corpo), len(b))
        corpo += cheio
    return struct.pack(">IHHHH", 0x10000, len(tabelas), 128, 3, len(tabelas) * 16 - 128) + dir_ + corpo


# ─── Ren'Py ─────────────────────────────────────────────────────────────────

_ast = types.ModuleType("renpy.ast")


class _Expr(str):
    __module__, __qualname__ = "renpy.ast", "PyExpr"

    def __new__(cls, s, *_):
        return str.__new__(cls, s)

    def __getnewargs__(self):
        return str(self), "game/script.rpy", 1, 3


_ast.PyExpr = _Expr


def no(tipo, estado=None, **campos):
    """Um objeto do renpy.ast, com os campos dele."""
    if not hasattr(_ast, tipo):
        setattr(_ast, tipo, type(tipo, (), {"__module__": "renpy.ast", "__getstate__": lambda self: self.estado}))
    o = getattr(_ast, tipo)()
    o.estado = estado or (None, {"filename": "game/script.rpy", "linenumber": 1, "name": ("game/script.rpy", 1, 1), **campos})
    return o


def rpyc(nos, chave="chave-do-jogo", novo=True):
    """Um script compilado: o pickle dos comandos, comprimido. NOVO é o formato com as partes numeradas."""
    sys.modules.update({"renpy": types.ModuleType("renpy"), "renpy.ast": _ast})
    corpo = zlib.compress(pickle.dumps(({"version": 5003000, "key": chave}, nos), 2))
    return b"RENPY RPC2" + struct.pack("<IIIIII", 1, 34, len(corpo), 0, 0, 0) + corpo + b"\0" * 16 if novo else corpo


def cena():
    return [no("Label", name="start", linenumber=3, block=[
        no("Say", who="e", what="You've created a new {b}game{/b}, [player_name]!", linenumber=4),
        no("Say", who='"Stranger"', what="It was a quiet night.", linenumber=5),
        no("Menu", items=[("What should I do?", "True", None), ("Open the door", "True", [no("Say", who=None, what="It is locked.", linenumber=8)]), ("Wait", _Expr("pontos > 3"), [])], linenumber=6),
        no("Python", code=no("PyCode", (1, 'renpy.notify("You stayed here.")\nx = {"nao_mexer": 1}', ("game/script.rpy", 10), "exec")), linenumber=10),
        no("Translate", language="french", block=[no("Say", who="e", what="Bonjour mon ami.", linenumber=12)], linenumber=12)]),
        no("Define", store="store.config", varname="name", code=no("PyCode", (1, '_("Dark Room")', ("game/options.rpy", 1), "eval"))),
        no("Define", store="store.gui", varname="text_font", code=no("PyCode", (1, '"letra/Pobre.ttf"', ("game/gui.rpy", 1), "eval")))]


FALAS = {"You've created a new {b}game{/b}, [player_name]!", "Stranger", "It was a quiet night.", "What should I do?", "Open the door", "It is locked.", "Wait", "You stayed here."}


def do_renpy(d, base, chave="chave-do-jogo"):
    """O dicionário que o jogo ganhou, depois de conferir que o script dele abre com a chave do jogo."""
    x = "x-" if base.endswith("x-game/") else ""
    dados, cmds = textos_jogos.abrir_rpyc(d[f"{base}{x}zz_traducao.rpyc"])
    fonte_do_script = cmds[0].campos()["block"][0].campos()["code"].campos()["estado"][1]
    assert dados["key"] == chave and "zz_traducao.json" in fonte_do_script, (dados, cmds)
    compile(fonte_do_script, "zz_traducao.rpy", "exec")
    return json.loads(d[f"{base}{x}zz_traducao.json"])


def renpy(t):
    """As falas compiladas dentro de um .rpa: o jogo ganha um dicionário ao lado, a letra dele ganha o que falta, e nada mais muda."""
    pacote = amostras.rpa({"script.rpyc": rpyc(cena()), "velho.rpyc": rpyc([no("Say", who=None, what="An old line.")], novo=False), "letra/Pobre.ttf": fonte()})
    jogo = {"Sala.py": "# Ren'Py\n", "renpy/__init__.py": "", "renpy/vc_version.py": 'version = "8.3.4.24120703"\n', "game/dados.rpa": pacote, "renpy/common/00gui.rpy": 'x = _("Are you sure?")\n', "renpy/common/00console.rpy": 'y = _("Reload game")\n',
            "lib/py3-linux-x86_64/Sala": b"\x7fELF"}
    alvo = t.zipar("sala.zip", {"Sala-1.0-pc/" + n: b for n, b in jogo.items()})
    t.motor("traduzir", alvo)
    antes, d = de_dentro(alvo), de_dentro(t.pronto["traduz"])
    x = do_renpy(d, "Sala-1.0-pc/game/")
    assert set(x["textos"]) == FALAS | {"An old line.", "Are you sure?"}, set(x["textos"])
    assert x["textos"]["Open the door"] == "Já Open the door" and x["lingua"] is None and not x["direita"], x
    novos = {"Sala-1.0-pc/game/zz_traducao.json", "Sala-1.0-pc/game/zz_traducao.rpyc"} | ({"Sala-1.0-pc/game/letra/Pobre.ttf"} if shutil.which("letras") else set())
    assert set(d) - set(antes) == novos and all(d[n] == b for n, b in antes.items()), set(d) - set(antes)
    if shutil.which("letras"):
        assert ord("á") in textos.letras_da_fonte(d["Sala-1.0-pc/game/letra/Pobre.ttf"]) and x["fontes"] == {}, x["fontes"]
    else:
        assert x["fontes"] == {"letra/Pobre.ttf": "á"}, x["fontes"]
    t.corrigir({"Wait": "Espere"})
    assert do_renpy(de_dentro(t.pronto["traduz"]), "Sala-1.0-pc/game/")["textos"]["Wait"] == "Espere"


def renpy_no_apk(t):
    """No APK, cada parte do caminho leva um x- na frente; o jogo que já traz a língua só passa a abrir nela."""
    with zipfile.ZipFile(amostras.MODELO) as z:
        base = {n: z.read(n) for n in ("AndroidManifest.xml", "classes.dex", "resources.arsc")}
    base |= {"lib/arm64-v8a/librenpython.so": amostras.elf(), "assets/x-game/x-script.rpyc": rpyc(cena()), "assets/x-renpy/x-common/x-00gui.rpyc": rpyc([no("Define", store="store.gui", varname="ARE_YOU_SURE", code=no(
        "PyCode", (1, '_("Are you sure?")', ("renpy/common/00gui.rpy", 1), "eval")))], "unlocked")}
    t.motor("traduzir", t.zipar("sala.apk", base))
    x = do_renpy(de_dentro(t.pronto["traduz"]), "assets/x-game/")
    assert set(x["textos"]) == FALAS | {"Are you sure?"}, set(x["textos"]) ^ FALAS
    base["assets/x-game/x-tl/x-portuguese/x-script.rpyc"] = rpyc([no("Translate", language="portuguese", block=[no("Say", who="e", what="Olá, amigo.")])])
    t.motor("traduzir", t.zipar("sala.apk", base), saida="traz").disse("passa a abrir nele")
    x = do_renpy(de_dentro(t.pronto["traduz"]), "assets/x-game/")
    assert x["lingua"] == "portuguese" and x["textos"] == {}, x


def renpy_trancado(t):
    """Um script que não abre fica como era, com aviso; se o .rpy veio junto, ele serve."""
    jogo = {"Sala.py": "# Ren'Py\n", "renpy/__init__.py": "", "game/script.rpyc": b"RENPY RPC2" + os.urandom(200), "game/outro.rpyc": b"RENPY RPC2" + os.urandom(200), "game/outro.rpy": 'label start:\n    "The road is long."\n',
            "game/bom.rpyc": rpyc(cena())}
    for n, b in jogo.items():
        t.por("Sala/" + n, b)
    t.motor("traduzir", os.path.join(t.pasta, "Sala")).disse("Não deu para ler script.rpyc")
    x = do_renpy(de_dentro(t.pronto["traduz"]), "game/")
    assert set(x["textos"]) == FALAS | {"The road is long."}, set(x["textos"]) ^ FALAS


def renpy_vivo(t):
    """Com o Ren'Py da bancada: compila um jogo, traduz, e o jogo traduzido joga sozinho dizendo o que está na tela."""
    r, feitos = os.environ.get("MOTOR_RENPY", "/opt/bench/renpy"), 0
    if not shutil.which("xvfb-run"):
        raise Falta("sem o xvfb-run")
    for maior in ("7", "8"):
        sdk = os.path.join(r, maior, "renpy.sh")
        if not os.path.isfile(sdk):
            continue
        feitos += 1
        jogo = os.path.join(t.pasta, "vivo" + maior, "Sala")
        shutil.copytree(os.path.join(AQUI, "renpy_vivo"), os.path.join(jogo, "game"))
        for n, b in (("Sala.py", b"# Ren'Py\n"), ("renpy/__init__.py", b""), ("game/letra/Pobre.ttf", fonte())):
            os.makedirs(os.path.dirname(os.path.join(jogo, n)), exist_ok=True)
            with open(os.path.join(jogo, n), "wb") as f:
                f.write(b)
        amb = {**os.environ, "SDL_VIDEODRIVER": "x11", "SDL_AUDIODRIVER": "dummy", "HOME": t.pasta}

        def roda(*argv):
            p = subprocess.run(["timeout", "-k", "5", "90", "xvfb-run", "-a", "-s", "-screen 0 1280x720x24", sdk, jogo, *argv, "--savedir", os.path.join(t.pasta, "saves" + maior)], env=amb, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            return p.stdout.decode("utf-8", "replace")
        t0, saida = time.time(), roda("compile", "--keep-orphan-rpyc")
        assert os.path.isfile(os.path.join(jogo, "game", "script.rpyc")), saida[-1500:]
        for n in ("script.rpy", "options.rpy", "screens.rpy"):
            os.remove(os.path.join(jogo, "game", n))
        t.motor("traduzir", jogo, saida="vivo-saida" + maior)
        with zipfile.ZipFile(t.pronto["traduz"]) as z:
            z.extractall(jogo)
        saida = roda()
        tela = [x[5:] for x in saida.splitlines() if x.startswith("TELA ")]
        for parte in ("say: Já Eileen | Já It's only me.", "say: Já The old guard | Já Who goes there?", "say: Já Stranger | Já I have 5 coins for you.", "choice: Já Go to the kitchen | Já Stay here",
                      "say: Já What should I do?", "Já Money: 5 | Já Open the door | Já Quit the game", "Já First paragraph of a long monologue.", "Já Second paragraph."):
            assert any(parte in x for x in tela), f"Ren'Py {maior}: faltou {parte!r} na tela: {saida[-3000:]}"
        # Quem escolhe no menu é o próprio Ren'Py, ao acaso.
        assert any("notify: Já You stayed." in x or "Já Smells good in here." in x for x in tela), saida[-3000:]
        print(f"Ren'Py {maior}: {len(tela)} telas lidas em {time.time() - t0:.0f} s", file=sys.stderr)
    if not feitos:
        raise Falta("sem o Ren'Py da bancada")


CASOS = (renpy, renpy_no_apk, renpy_trancado, renpy_vivo)
