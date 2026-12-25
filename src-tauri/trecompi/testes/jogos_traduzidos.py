"""Os jogos em que os textos ficam dentro dos pacotes do motor deles: aqui se montam amostras como cada motor grava, e se confere o
que o `motor traduzir` entrega. Quem roda é o traducoes.py; T é um Trabalho dele.
"""

import hashlib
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
import formatos  # noqa: E402
import textos  # noqa: E402
import textos_godot  # noqa: E402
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
        if maior == "8" and not os.path.isfile(sdk):
            sdk = os.path.join(os.environ.get("RENPY_SDK", "/opt/bench/renpy-sdk"), "renpy.sh")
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
        for _ in range(3):  # o aviso do canto some sozinho: com o PC ocupado, o espião pode não o ver
            saida = roda()
            tela = [x[5:] for x in saida.splitlines() if x.startswith("TELA ")]
            if any("notify: " in x or "Smells good" in x for x in tela):
                break
        for parte in ("say: Já Eileen | Já It's only me.", "say: Já The old guard | Já Who goes there?", "say: Já Stranger | Já I have 5 coins for you.", "choice: Já Go to the kitchen | Já Stay here",
                      "say: Já What should I do?", "Já Money: 5 | Já Open the door | Já Quit the game", "Já First paragraph of a long monologue.", "Já Second paragraph."):
            assert any(parte in x for x in tela), f"Ren'Py {maior}: faltou {parte!r} na tela: {saida[-3000:]}"
        # Quem escolhe no menu é o próprio Ren'Py, ao acaso.
        assert any("notify: Já You stayed." in x or "Já Smells good in here." in x for x in tela), saida[-3000:]
        print(f"Ren'Py {maior}: {len(tela)} telas lidas em {time.time() - t0:.0f} s", file=sys.stderr)
    if not feitos:
        raise Falta("sem o Ren'Py da bancada")


# ─── Unreal ─────────────────────────────────────────────────────────────────


def texto_unreal(t):
    return struct.pack("<i", len(t) + 1) + t.encode() + b"\0" if t.isascii() else struct.pack("<i", -len(t) - 1) + (t + "\0").encode("utf-16-le")


def locres(textos_, v=1):
    """Um .locres da versão 1: {"espaço/chave": texto}."""
    espacos, lista = {}, list(dict.fromkeys(textos_.values()))
    for k, t in textos_.items():
        e, c = k.split("/")
        espacos.setdefault(e, []).append((c, lista.index(t)))
    corpo = struct.pack("<I", len(espacos)) + b"".join(texto_unreal(e) + struct.pack("<I", len(cs)) + b"".join(texto_unreal(c) + struct.pack("<Ii", zlib.crc32(c.encode()), i) for c, i in cs) for e, cs in espacos.items())
    cab = bytes.fromhex("0e147475674a03fc4a15909dc3377f1b") + bytes([v])
    return cab + struct.pack("<q", len(cab) + 8 + len(corpo)) + corpo + struct.pack("<i", len(lista)) + b"".join(map(texto_unreal, lista))


def locmeta(*linguas):
    return bytes.fromhex("4fee4ca1684855836c4c46bd70da507c") + b"\2" + texto_unreal(linguas[0]) + texto_unreal(f"{linguas[0]}/Game.locres") + struct.pack("<i", len(linguas)) + b"".join(map(texto_unreal, linguas)) + struct.pack("<I", 0)


def pak(t, nome, itens, *opcoes):
    """Um .pak feito pelo repak com ITENS."""
    pasta = os.path.join(t.pasta, "monta-" + os.path.basename(nome))
    for n, b in itens.items():
        t.por(os.path.join(pasta, n), b)
    alvo = os.path.join(t.pasta, nome)
    os.makedirs(os.path.dirname(alvo), exist_ok=True)
    subprocess.run(["repak", "pack", "-q", *(opcoes or ("--version", "V11")), pasta, alvo], check=True, stdout=subprocess.DEVNULL)
    return alvo


def do_pak(caminho):
    """{nome: conteúdo} do que há num .pak."""
    return {n: subprocess.run(["repak", "get", caminho, n], check=True, stdout=subprocess.PIPE).stdout for n in subprocess.run(["repak", "list", caminho], check=True, stdout=subprocess.PIPE).stdout.decode().split("\n") if n}


INGLES, FRANCES = {"Menu/Start": "Start game", "Menu/Quit": "Quit", "/3F2A": "You found the old key."}, {"Menu/Start": "Commencer", "Menu/Quit": "Quitter", "/3F2A": "Vous avez trouvé la vieille clé."}
VILA = {"Vila/Content/Localization/Game/en/Game.locres": locres(INGLES), "Vila/Content/Localization/Game/fr/Game.locres": locres(FRANCES), "Vila/Content/Localization/Game/Game.locmeta": locmeta("en", "fr"),
        "Vila/Content/Dados/localization/en.json": b'{"dica": "Talk to the old man near the well."}', "Vila/Content/UI/Letra.ufont": fonte(), "Vila/Config/DefaultGame.ini": b"[/Script/EngineSettings.GeneralProjectSettings]\nProjectName=Vila Velha\n",
        "Engine/Content/Localization/Engine/en/Engine.locres": locres({"E/A": "Failed to compile the material."})}


def unreal(t):
    """O jogo ganha um .pak a mais, que ele carrega por cima, com a língua nova e o inglês trocado; o que já existe não muda."""
    if not shutil.which("repak"):
        raise Falta("sem o repak")
    principal = pak(t, "Vila/Vila/Content/Paks/pakchunk0-Windows.pak", VILA, "--version", "V11", "--compression", "Zlib")
    pak(t, "Vila/Vila/Content/Paks/pakchunk0-Windows_0_P.pak", {"Vila/Content/Localization/Game/en/Game.locres": locres({**INGLES, "Menu/Credits": "Credits and thanks"})})
    t.por("Vila/Vila.exe", b"MZ" + b"\0" * 62)
    t.motor("traduzir", os.path.join(t.pasta, "Vila")).disse("descompacte por cima")
    d = de_dentro(t.pronto["traduz"])
    assert list(d) == ["Vila/Content/Paks/pakchunk0-Windows_9_P.pak"], list(d)
    x = do_pak(t.por("novo.pak", d["Vila/Content/Paks/pakchunk0-Windows_9_P.pak"]))
    base = "Vila/Content/Localization/Game/"
    esperado = {base + "en/Game.locres", base + "pt-BR/Game.locres", base + "Game.locmeta", "Vila/Content/Dados/localization/en.json"} | ({"Vila/Content/UI/Letra.ufont"} if shutil.which("letras") else set())
    assert set(x) == esperado, set(x) ^ esperado
    lido = textos.ler("Game.locres", x[base + "en/Game.locres"]).itens
    assert lido == {k.removeprefix("/"): "Já " + v for k, v in {**INGLES, "Menu/Credits": "Credits and thanks"}.items()}, lido
    assert x[base + "pt-BR/Game.locres"] == x[base + "en/Game.locres"] and x[base + "Game.locmeta"] == locmeta("en", "fr", "pt-BR"), x[base + "Game.locmeta"]
    if shutil.which("letras"):
        assert ord("á") in textos.letras_da_fonte(x["Vila/Content/UI/Letra.ufont"])
    t.corrigir({"Quit": "Sair"})
    x = do_pak(t.por("novo.pak", next(iter(de_dentro(t.pronto["traduz"]).values()))))
    assert textos.ler("Game.locres", x[base + "en/Game.locres"]).itens["Menu/Quit"] == "Sair"
    # Um .pak sozinho: sai o que vai ao lado dele. E um jogo que já tem a língua passa a abrir com a tradução dele mesmo.
    t.motor("traduzir", principal, saida="so").disse("na mesma pasta do pakchunk0-Windows.pak")
    assert os.path.basename(t.pronto["traduz"]) == "pakchunk0-Windows_9_P.pak" and base + "pt-BR/Game.locres" in do_pak(t.pronto["traduz"]), t.pronto
    ja = pak(t, "Ja/Content/Paks/Ja-Windows.pak", {n: b for n, b in VILA.items() if "Localization/Game" in n} | {base + "pt-BR/Game.locres": locres({k: "Aqui está o texto do jogo" for k in INGLES})})
    t.motor("traduzir", ja, saida="ja").disse("já vinham traduzidos no próprio arquivo")
    x = do_pak(t.pronto["traduz"])
    assert list(x) == [base + "en/Game.locres"] and set(textos.ler("Game.locres", x[base + "en/Game.locres"]).itens.values()) == {"Aqui está o texto do jogo"}, x


def unreal_no_apk(t):
    """No Android os .pak vão num .obb, sozinho ou dentro do APK, e a Unreal só lê o que está ali sem comprimir."""
    if not shutil.which("repak"):
        raise Falta("sem o repak")
    with open(pak(t, "Vila-Android.pak", VILA), "rb") as f:
        dentro = {"Vila/Content/Paks/Vila-Android_ASTC.pak": f.read()}
    obb = os.path.join(t.pasta, "main.1.com.prova.vila.obb")
    with zipfile.ZipFile(obb, "w", zipfile.ZIP_STORED) as z:
        for n, b in dentro.items():
            z.writestr(n, b)

    def conferir(caminho):
        with zipfile.ZipFile(caminho) as z:
            assert {i.filename: i.compress_type for i in z.infolist()} == {"Vila/Content/Paks/Vila-Android_ASTC.pak": 0, "Vila/Content/Paks/Vila-Android_ASTC_9_P.pak": 0}, z.infolist()
            assert z.read("Vila/Content/Paks/Vila-Android_ASTC.pak") == dentro["Vila/Content/Paks/Vila-Android_ASTC.pak"]
            x = do_pak(t.por("do-obb.pak", z.read("Vila/Content/Paks/Vila-Android_ASTC_9_P.pak")))
        assert "Já Quit" in textos.ler("Game.locres", x["Vila/Content/Localization/Game/pt-BR/Game.locres"]).itens.values()
    t.motor("traduzir", obb)
    assert os.path.basename(t.pronto["traduz"]) == "main.1.com.prova.vila.obb", t.pronto
    conferir(t.pronto["traduz"])
    with zipfile.ZipFile(amostras.MODELO) as z:
        base = {n: z.read(n) for n in ("AndroidManifest.xml", "classes.dex", "resources.arsc")}
    with open(obb, "rb") as f:
        base |= {"lib/arm64-v8a/libUnreal.so": amostras.elf(), "assets/main.obb.png": f.read()}
    t.motor("traduzir", t.zipar("vila.apk", base), saida="no-apk")
    conferir(t.por("do-apk.obb", de_dentro(t.pronto["traduz"])["assets/main.obb.png"]))


# ─── pacotes de programas ───────────────────────────────────────────────────


def asar(itens, soltos=()):
    """Um .asar; os de SOLTOS ficam fora dele, na pasta .unpacked, como os módulos nativos."""
    raiz, corpo = {"files": {}}, b""
    for n, b in itens.items():
        no = raiz
        *pastas, nome = n.split("/")
        for p in pastas:
            no = no["files"].setdefault(p, {"files": {}})
        x = no["files"][nome] = {"size": len(b)}
        if n in soltos:
            x["unpacked"] = True
            continue
        x |= {"integrity": {"algorithm": "SHA256", "hash": hashlib.sha256(b).hexdigest(), "blockSize": 4 << 20, "blocks": [hashlib.sha256(b).hexdigest()]}, "offset": str(len(corpo))}
        corpo += b
    j = json.dumps(raiz, separators=(",", ":")).encode()
    cheio = j + b"\0" * (-len(j) % 4)
    return struct.pack("<IIII", 4, len(cheio) + 8, len(cheio) + 4, len(j)) + cheio + corpo


def do_asar(b):
    """{nome: conteúdo}, com a conta de cada arquivo conferida."""
    tam, = struct.unpack_from("<I", b, 12)
    base, r = 8 + struct.unpack_from("<I", b, 4)[0], {}

    def andar(no, pre):
        for nome, x in no["files"].items():
            if "files" in x:
                andar(x, pre + nome + "/")
            elif "offset" in x:
                r[pre + nome] = c = b[base + int(x["offset"]):base + int(x["offset"]) + x["size"]]
                assert len(c) == x["size"] and x["integrity"]["hash"] == hashlib.sha256(c).hexdigest() and x["integrity"]["blocks"][0] == x["integrity"]["hash"], pre + nome
            else:
                r[pre + nome] = None
    andar(json.loads(b[16:16 + tam]), "")
    return r


PROGRAMA = {"package.json": b'{"name": "notas", "main": "main.js", "description": "A small notebook"}', "main.js": b"require('electron')", "index.html": b"<html><body><h1>My notes</h1><p>Write something every day.</p></body></html>",
            "locales/en.json": b'{"save": "Save the note", "open": "Open a file"}', "locales/fr.json": b'{"save": "Enregistrer la note", "open": "Ouvrir un fichier"}', "vazio.txt": b"",
            "node_modules/x/README.md": b"# How to use this module\n", "build/nativo.node": b"\x7fELF", "zz/ultimo.bin": bytes(range(256))}


def programa_electron(t):
    """O .asar volta com os textos trocados e o resto igual, com as contas certas; e o programa que o confere ganha um aviso."""
    pacote = asar(PROGRAMA, ("build/nativo.node",))
    for n, b in {"Notas.exe": b"MZ" + b"\0" * 90, "resources/app.asar": pacote, "resources/default_app.asar": asar({"index.html": b"<html><body><p>To run a local app, execute this.</p></body></html>"}), "resources/app.asar.unpacked/build/nativo.node": b"\x7fELF"}.items():
        t.por("Notas/" + n, b)
    t.motor("traduzir", os.path.join(t.pasta, "Notas"))
    d = de_dentro(t.pronto["traduz"])
    assert list(d) == ["resources/app.asar"], list(d)
    x = do_asar(d["resources/app.asar"])
    assert "confere o pacote" not in t.tela and {n for n in PROGRAMA if x.get(n) != PROGRAMA[n]} == {"index.html", "locales/en.json", "build/nativo.node"} and x["build/nativo.node"] is None, x
    assert json.loads(x["locales/en.json"]) == {"save": "Já Save the note", "open": "Já Open a file"} and "Já Write something every day." in x["index.html"].decode()
    assert set(x) - set(PROGRAMA) == {"locales/pt-BR.json"} and x["locales/pt-BR.json"] == x["locales/en.json"], set(x)
    # Sozinho, volta com o mesmo nome. E um programa com a conferência ligada.
    t.motor("traduzir", os.path.join(t.pasta, "Notas/resources/app.asar"), saida="so")
    assert os.path.basename(t.pronto["traduz"]) == "app.asar" and do_asar(open(t.pronto["traduz"], "rb").read()) == x
    t.por("Notas/Notas.exe", b"MZ" + b"\0" * 90 + b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX\x01\x0800001000")
    t.motor("traduzir", os.path.join(t.pasta, "Notas"), saida="confere").disse("confere o pacote dele")


def jogo_nw(t):
    """Um jogo do RPG Maker num package.nw, e outro colado no fim do .exe: o programa continua inteiro."""
    mapa = {"events": [None, {"id": 1, "pages": [{"list": [{"code": 101, "indent": 0, "parameters": ["", 0, 0, 2]}, {"code": 401, "indent": 0, "parameters": ["Welcome to the village."]}, {"code": 0, "indent": 0, "parameters": []}]}]}]}
    sistema = {"gameTitle": "Vila", "currencyUnit": "Gold", "terms": {"messages": {"victory": "%1 was victorious!"}, "commands": ["Fight"], "basic": ["Level"], "params": ["Attack"]}}
    dentro = {"package.json": '{"main": "www/index.html"}', "www/index.html": "<html><head><script src=\"js/rpg_core.js\"></script></head></html>", "www/js/rpg_core.js": "//", "www/data/Map001.json": json.dumps(mapa), "www/data/System.json": json.dumps(sistema)}
    nw = t.zipar("Jogo/package.nw", dentro)
    t.por("Jogo/Jogo.exe", b"MZ" + b"\0" * 90)
    t.motor("traduzir", os.path.join(t.pasta, "Jogo"))
    d = de_dentro(t.pronto["traduz"])
    assert list(d) == ["package.nw"], list(d)

    def conferir(caminho):
        x = de_dentro(caminho)
        assert set(x) == set(dentro) and "Já Welcome to the village." in x["www/data/Map001.json"].decode() and json.loads(x["www/data/System.json"])["terms"]["messages"]["victory"] == "Já %1 was victorious!", x
    conferir(t.por("novo.nw", d["package.nw"]))
    with open(nw, "rb") as f:
        inicio, junto = b"MZ" + bytes(range(256)) * 40, f.read()
    exe = t.por("Colado/Jogo.exe", inicio + junto)
    t.por("Colado/nw.dll", b"MZ")
    t.motor("traduzir", os.path.join(t.pasta, "Colado"), saida="colado")
    d = de_dentro(t.pronto["traduz"])
    assert list(d) == ["Jogo.exe"] and d["Jogo.exe"].startswith(inicio), list(d)
    conferir(t.por("novo.exe", d["Jogo.exe"]))
    t.motor("traduzir", exe, saida="exe")
    with open(t.pronto["traduz"], "rb") as f:
        assert f.read().startswith(inicio + b"PK"), "o programa se perdeu"
    conferir(t.pronto["traduz"])


# ─── LÖVE ───────────────────────────────────────────────────────────────────

JOGO_LOVE = {
    "conf.lua": """function love.conf(t)
  t.window.width, t.window.height, t.window.title = 320, 200, "Old Village"
  t.modules.audio, t.modules.sound = false, false
end
function love.errorhandler(x) print("ERRO " .. x) end
""",
    "nomes.lua": """local n = {}
n.itens = { { nome = "rusty key", id = "key_01", desc = "Opens the old gate." }, { nome = "Magic lamp", id = "lamp_01" } }
function n.achar(i) return n.itens[i] end
return n
""",
    "lang/en.lua": """-- the texts of the game
return {
  menu = { start = "Start game", ["quit now"] = 'Quit the "game"', order = { "First chapter", "Second chapter" } },
  sprite = "spr_door.png",
}
""",
    "lang/fr.lua": """return {
  menu = { start = "Commencer la partie", ["quit now"] = "Quitter le jeu", order = { "Premier chapitre", "Deuxième chapitre" } },
}
""",
    "main.lua": """-- Old Village
local nomes, textos = require("nomes"), require("lang.en")
local vez, letra, texto = 0, nil, nil
local FALA, AVISO = "Closed village road", "The old bridge fell down last night."
function love.load()
  letra = love.graphics.newFont("letra.ttf", 20)
  texto = love.graphics.newText(letra, "Press any key to begin")
  texto:add("Good luck, traveller!", 0, 30)
  if not nomes.achar(1) then error("The item list is empty") end
end
function love.draw()
  local g, item = love.graphics, nomes.achar(1)
  vez = vez + 1
  if vez == 1 then
    g.print(textos.menu.start, 1, 1)
    g.print("Score: " .. vez * 10, 1, 1)
    g.print(string.format("Level %d of %s", 3, "Magic lamp"), 1, 1)
    g.printf("You found the " .. item.nome .. " in the well", 1, 1, 200, "center")
    g.print(("Inventory is full"):upper(), letra, 1, 1)
    g.print({{1, 0, 0}, "Danger ahead! ", {1, 1, 1}, item.desc}, 1, 1)
    g.print("Good luck,\\ntraveller!", 1, 1)
    g.print(12345, 1, 1)
    g.print("Player One", letra, g.getWidth() - 105, 1)
    g.print("Rusty old axe", letra, g.getWidth() - 100, 1)
    if textos.sprite ~= "Closed for now." then g.print(AVISO, 1, 1) end
    g.print("[red]Closed for now.", 1, 1)
    g.print("Closed for now.", 1, 1)
    print("LARGURA", letra:getWidth("Good luck, traveller!") == letra:getWidth(TRADUZIDO), select(2, letra:getWrap(FALA, 1000))[1])
    g.setFont(letra)
    g.print("Good luck, traveller!", 1, 1)
  elseif vez <= #FALA + 1 then
    g.print(FALA:sub(1, vez - 1), 1, 1)
  else
    love.event.quit()
  end
end
"""}
ESPIAO = """local g = love.graphics
local o_largura = debug.getregistry().Font.getWidth
TRADUZIDO = "Já Good luck, traveller!"
local function junto(t) if type(t) ~= "table" then return tostring(t) end local r = "" for _, x in ipairs(t) do if type(x) == "string" then r = r .. x end end return r end
for _, n in ipairs({"print", "printf"}) do
  local o = g[n]
  g[n] = function(t, a, x, y, r, sx, sy, ...)
    print("TELA " .. junto(t):gsub("\\n", "|"))
    if type(a) == "userdata" and sx then print("ESTREITO", t, sx * o_largura(a, t) < 106, sy) end
    return o(t, a, x, y, r, sx, sy, ...)
  end
end
local novo = g.newText
g.newText = function(f, t) print("TELA " .. junto(t)) return novo(f, t) end
local Texto = debug.getregistry().Text or debug.getregistry().TextBatch
local add = Texto.add
Texto.add = function(eu, t, ...) print("TELA " .. junto(t)) return add(eu, t, ...) end
"""


def love(t):
    """A tabela de textos é trocada no lugar; o código fica igual, com um script a mais e a chamada dele na primeira linha."""
    jogo = {**JOGO_LOVE, "letra.ttf": fonte()}
    for n, b in jogo.items():
        t.por("Vila/" + n, b)
    t.motor("traduzir", os.path.join(t.pasta, "Vila"))
    x = de_dentro(t.pronto["traduz"])
    assert set(x) == {"main.lua", "zz_traducao.lua", "zz_traducao.txt", "lang/en.lua", "lang/pt-BR.lua", "nomes.lua"} | ({"letra.ttf"} if shutil.which("letras") else set()), set(x)
    novo = JOGO_LOVE["main.lua"]
    for f in ("The old bridge fell down last night.", "Good luck, traveller!", "[red]Closed for now.", "Press any key to begin", "Danger ahead! "):  # as frases mudam no código; o que ele compara, não
        assert f'"{f}"' in novo
        novo = novo.replace(f'"{f}"', f'"Já {f}"')
    assert x["main.lua"].decode() == 'pcall(require, "zz_traducao") ' + novo.replace(r'"Good luck,\ntraveller!"', r'"Já Good luck,\ntraveller!"'), x["main.lua"].decode()
    assert 'start = "Já Start game", ["quit now"] = "Já Quit the \\"game\\"", order = { "Já First chapter", "Já Second chapter" }' in x["lang/en.lua"].decode() and '"spr_door.png"' in x["lang/en.lua"].decode(), x["lang/en.lua"].decode()
    linhas = [l.split("\t") for l in x["zz_traducao.txt"].decode().splitlines()]
    tabela, no_codigo = {l[0]: l[1] for l in linhas if len(l) == 2}, {l[0] for l in linhas if len(l) == 3}
    esperado = {"rusty key", "Magic lamp", "Closed village road", "Closed for now.", "Score: ", "Level %d of %s", "You found the ", " in the well", "Inventory is full", "Player One", "Rusty old axe"}
    assert set(tabela) - {"=sem", "=alta", "=usa"} == esperado and "Good luck, traveller!" in no_codigo, (set(tabela) ^ esperado, no_codigo)
    assert "á=a" in tabela["=sem"] and "á=Á" in tabela["=alta"] and tabela["Player One"] == "Já Player One", tabela
    # No .love, e colado no fim do programa de Windows.
    t.motor("traduzir", t.zipar("vila.love", jogo), saida="love")
    assert de_dentro(t.pronto["traduz"])["zz_traducao.txt"] == x["zz_traducao.txt"] and set(de_dentro(t.pronto["traduz"])) == set(jogo) | set(x)
    with open(os.path.join(t.pasta, "vila.love"), "rb") as f:
        t.por("Vila.exe", b"MZ" + bytes(4000) + f.read())
    t.motor("traduzir", os.path.join(t.pasta, "Vila.exe"), saida="exe")
    with open(t.pronto["traduz"], "rb") as f:
        assert f.read(4002) == b"MZ" + bytes(4000) and set(de_dentro(t.pronto["traduz"])) == set(jogo) | set(x)


def jogar_love(t, jogo):
    """As linhas que o jogo traduzido escreve em cada LÖVE daqui, o da bancada e o do sistema."""
    motores = {os.path.realpath(c) for c in (shutil.which("love"), "/usr/bin/love") if c and os.path.exists(c)}
    if not motores or not shutil.which("xvfb-run"):
        raise Falta("sem o love e o xvfb-run")
    for n, b in de_dentro(t.pronto["traduz"]).items():
        t.por(f"{jogo}/{n}", b)
    t.por(jogo + "/espiao.lua", ESPIAO)
    with open(os.path.join(t.pasta, jogo, "main.lua"), "rb") as f:
        t.por(jogo + "/main.lua", b'require("espiao") ' + f.read())
    casa = os.path.join(t.pasta, "casa")
    os.makedirs(casa)
    for motor in sorted(motores):
        p = subprocess.run(["xvfb-run", "-a", motor, os.path.join(t.pasta, jogo)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90, env={"PATH": os.environ["PATH"], "HOME": casa, "LIBGL_ALWAYS_SOFTWARE": "1"})
        yield p.stdout.decode("utf-8", "replace").splitlines()


def love_outro_alfabeto(t):
    """A letra que vem com o LÖVE não escreve em russo: o jogo ganha uma fonte só com as letras que a tradução usa."""
    if not shutil.which("letras"):
        raise Falta("sem o letras")
    t.por("Casa/main.lua", 'function love.draw() love.graphics.print("Start the game", 1, 1) love.event.quit() end\n')
    t.por("Casa/conf.lua", JOGO_LOVE["conf.lua"])
    t.por("Casa/estragada.ttf", b"nada")
    t.motor("traduzir", os.path.join(t.pasta, "Casa"), "--lingua", "ru")
    t.disse("Estragada.ttf: não deu para completar a letra", "1 fonte ganhou as letras")
    for linhas in jogar_love(t, "Casa"):
        assert "TELA Уже Start the game" in linhas, "\n".join(linhas)[-3000:]


def love_vivo(t):
    """O jogo traduzido joga sozinho no motor de verdade, e um espião diz o que chegou à tela."""
    for n, b in {**JOGO_LOVE, "letra.ttf": fonte(ALFABETO + "áÁ")}.items():
        t.por("Vila/" + n, b)
    t.motor("traduzir", os.path.join(t.pasta, "Vila"))
    for linhas in jogar_love(t, "Vila"):
        do_love(linhas)


def do_love(linhas):
    tela = [x[5:] for x in linhas if x.startswith("TELA ")]
    esperado = ["Já Press any key to begin", "Já Good luck, traveller!", "Já Start game", "Já Score: 10", "Já Level 3 of Já Magic lamp", "Já You found the Já rusty keyJá  in the well", "JÁ INVENTORY IS FULL", "Já Danger ahead! Já Opens the old gate.",
                "Já Good luck,|traveller!", "12345", "Já Player One", "Já Rusty old axe", "Já The old bridge fell down last night.", "Já [red]Closed for now.", "Já Closed for now.", "Já Good luck, traveller!"]
    assert tela[:len(esperado)] == esperado, "\n".join(linhas)[-3000:]
    assert "LARGURA\ttrue\tJá Closed village road" in linhas, linhas
    # A tradução que passaria da borda vai mais estreita; o texto que já passava em inglês fica como estava.
    assert [x for x in linhas if x.startswith("ESTREITO")] == ["ESTREITO\tJá Player One\ttrue\t1"], [x for x in linhas if x.startswith("ESTREITO")]
    # O texto que aparece letra por letra: em inglês só nas primeiras, e daí em diante é a tradução que cresce.
    cresce = tela[len(esperado):]
    assert cresce[-1] == "Já Closed village road" and all(cresce[-1].startswith(x) for x in cresce[4:]) and all(len(a) <= len(b) for a, b in zip(cresce[4:], cresce[5:])), cresce


def godot_opcoes(**mais):
    """Um project.binary do Godot 3."""
    o = textos_godot.Opcoes(b"ECFG" + bytes(4))
    for k, v in {"application/config/name": "Vila", "application/run/main_scene": "res://Vila.tscn", **mais}.items():
        o.por(k, v, 23)
    return o.bytes()


def godot_tabela(lingua, mensagens):
    """Um .translation do Godot 3, com um balde só para todas as chaves."""
    def txt(t):
        t = t.encode() + b"\0"
        return struct.pack("<I", len(t)) + t
    f = next(d for d in range(1, 99) if len({textos_godot._hash(d, k.encode()) for k in mensagens}) == len(mensagens))
    baldes, s = [len(mensagens), f], b""
    for k, m in mensagens.items():
        b = m.encode() + b"\0"
        baldes += [textos_godot._hash(f, k.encode()), len(s), len(b), len(b)]
        s += b
    nomes = ["resource_local_to_scene", "resource_name", "locale", "hash_table", "bucket_table", "strings"]
    campos = ([] if lingua == "en" else [struct.pack("<2I", 2, 5) + txt(lingua)]) + [struct.pack("<4I", 3, 32, 1, 0), struct.pack("<3I", 4, 32, len(baldes)) + struct.pack(f"<{len(baldes)}I", *baldes),
                                                                                   struct.pack("<3I", 5, 31, len(s)) + s + bytes(-len(s) % 4)]
    b = b"RSRC" + struct.pack("<5I", 0, 0, 3, 5, 3) + txt("PHashTranslation") + bytes(8 + 14 * 4) + struct.pack("<I", len(nomes)) + b"".join(map(txt, nomes)) + struct.pack("<2I", 0, 1) + txt("local://1")
    return b + struct.pack("<Q", len(b) + 8) + txt("PHashTranslation") + struct.pack("<I", len(campos)) + b"".join(campos) + b"RSRC"


JOGO_GODOT = {
    "Vila.tscn": """[gd_scene load_steps=2 format=2]

[ext_resource path="res://vila.gd" type="Script" id=1]

[node name="Start Room" type="Control"]
script = ExtResource( 1 )

[node name="Fala" type="Label" parent="."]
text = "The road to the \\"village\\" is closed."

[node name="Botao" type="Button" parent="."]
text = "Play"

[node name="Chave" type="Label" parent="."]
text = "MENU_QUIT"
""",
    "vila.gd": """extends Control
# "Only a comment here"
func _ready():
    print("TELA ", TranslationServer.get_locale())
    for x in [$Fala.text, $Botao.text, $Chave.text, "ITEM_" + str(1), "You found a rusty key!"]:
        print("TELA ", tr(x))
    get_tree().quit()
""",
}


def pacote_godot(formato, arquivos, antes=b"", comeco=b"res://"):
    """Um .pck de FORMATO, sozinho ou no fim do programa ANTES."""
    arquivos = {n: b.encode() if isinstance(b, str) else b for n, b in arquivos.items()}
    nomes = [comeco + n.encode() for n in arquivos]
    nomes = [n + bytes(-len(n) % 4) for n in nomes]
    cab = 20 + (12 if formato >= 2 else 0) + (8 if formato >= 3 else 0) + 64
    base = cab + (4 + sum(len(n) + 24 + 16 + (4 if formato >= 2 else 0) - 4 for n in nomes) if formato < 3 else 0)
    corpo, itens = b"", b""
    for n, b in zip(nomes, arquivos.values()):
        itens += struct.pack("<I", len(n)) + n + struct.pack("<QQ", len(corpo) + (base if formato == 1 else 0), len(b)) + hashlib.md5(b).digest() + (bytes(4) if formato >= 2 else b"")
        corpo += b
    itens = struct.pack("<I", len(nomes)) + itens
    c = b"GDPC" + struct.pack("<4I", formato, 3 if formato == 1 else 4, 5, 2) + (struct.pack("<IQ", 2, base) if formato >= 2 else b"") + (struct.pack("<Q", base + len(corpo)) if formato >= 3 else b"") + bytes(64)
    c += itens + corpo if formato < 3 else corpo + itens
    return antes + c + (struct.pack("<Q", len(c)) + b"GDPC" if antes else b"")


def jogo_godot(**mais):
    return {"project.binary": godot_opcoes(**{"locale/translations": ["res://t.en.translation", "res://t.es.translation"], **mais}), **JOGO_GODOT,
            "t.en.translation": godot_tabela("en", {"MENU_QUIT": "Quit the game", "ITEM_1": "Magic lamp"}),
            "t.es.translation": godot_tabela("es", {"MENU_QUIT": "Salir del juego", "ITEM_1": "Lámpara mágica"})}


def godot(t):
    """O jogo ganha uma tradução nova, e nada do que já havia muda: em cada formato de pacote, solto, no fim do programa e no APK."""
    jogo = jogo_godot()
    frases = {'The road to the "village" is closed.', "Play", "TELA ", "You found a rusty key!"}
    for formato, antes, comeco in ((1, b"", b"res://"), (1, b"MZ" + bytes(4094), b"res://"), (2, b"", b"res://"), (2, b"MZ" + bytes(998), b"res://"), (3, b"", b""), (4, b"MZ" + bytes(4094), b"")):
        nome = "Vila.exe" if antes else "Vila.pck"
        t.motor("traduzir", t.por(f"{formato}{len(antes)}/{nome}", pacote_godot(formato, jogo, antes, comeco)), saida=f"godot{formato}{len(antes)}")
        k = formatos.Pck(t.pronto["traduz"])
        with open(t.pronto["traduz"], "rb") as f:
            assert f.read(len(antes)) == antes
        x = {n: k.ler(n) for n in k.arquivos}
        assert all(hashlib.md5(x[n]).digest() == v[2] for n, v in k.arquivos.items())
        assert set(x) - set(jogo) == {"zz_traducao.po", "zz_traducao_1.translation"} and all(x[n] == (b.encode() if isinstance(b, str) else b) for n, b in jogo.items() if n != "project.binary"), set(x)
        assert dict(textos_godot._do_po(x["zz_traducao.po"])) == {f: "Já " + f for f in frases}, x["zz_traducao.po"].decode()
        nova = textos_godot.Tabela(x["zz_traducao_1.translation"])
        assert nova.lingua == "pt_BR" and nova.tem("ITEM_1") and not nova.tem("ITEM_2") and set(nova.mensagens.values()) == {"Já Quit the game", "Já Magic lamp"}, nova.mensagens
        o = textos_godot.Opcoes(x["project.binary"])
        assert o.lista("locale/translations") == ["res://t.en.translation", "res://t.es.translation", "res://zz_traducao_1.translation", "res://zz_traducao.po"] and k.projeto()["locale/test"] == "pt_BR", o.itens
    # O que já traz a língua só passa a abrir nela.
    t.motor("traduzir", t.por("es/Vila.pck", pacote_godot(1, jogo)), "--lingua", "es", saida="godot-es")
    k = formatos.Pck(t.pronto["traduz"])
    assert set(k.arquivos) == set(jogo) and k.projeto()["locale/test"] == "es", k.projeto()


def godot_vivo(t):
    """Com o Godot 3 de verdade: o jogo traduzido diz o que mostraria."""
    motor = shutil.which("godot3-runner") or shutil.which("godot3-server")
    if not motor or not shutil.which("xvfb-run"):
        raise Falta("sem o Godot 3 e o xvfb-run")
    t.motor("traduzir", t.por("Vila.pck", pacote_godot(1, jogo_godot())))
    p = subprocess.run(["xvfb-run", "-a", motor, "--audio-driver", "Dummy", "--main-pack", t.pronto["traduz"]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                       env={"PATH": os.environ["PATH"], "HOME": t.pasta, "LIBGL_ALWAYS_SOFTWARE": "1"})
    s = p.stdout.decode("utf-8", "replace")
    assert [x[5:] for x in s.splitlines() if x.startswith("TELA ")] == ["pt_BR", 'Já The road to the "village" is closed.', "Já Play", "Já Quit the game", "Já Magic lamp", "Já You found a rusty key!"], s[-3000:]


def _u(t):
    """Um texto do jeito que a Unity o guarda."""
    t = t if isinstance(t, bytes) else t.encode()
    return struct.pack("<I", len(t)) + t + bytes(-len(t) % 4)


def unity_arquivo(objetos, externos=()):
    """Um arquivo de cenas da Unity 2021, sem a descrição dos campos, como nos jogos prontos. OBJETOS: {número: (classe, conteúdo)}."""
    classes = sorted({c for c, _ in objetos.values()})
    m = b"2021.3.16f1\0" + struct.pack("<i?i", 19, False, len(classes))
    for c in classes:
        m += struct.pack("<i?h", c, False, -1) + (bytes(16) if c == 114 else b"") + bytes(16)
    m += struct.pack("<i", len(objetos))
    dados = b""
    for i, (c, b) in objetos.items():
        m += bytes(-(len(m) + 48) % 4)
        dados += bytes(-len(dados) % 8)
        m += struct.pack("<qqIi", i, len(dados), len(b), classes.index(c))
        dados += b
    m += struct.pack("<ii", 0, len(externos)) + b"".join(b"\0" + bytes(16) + struct.pack("<i", 0) + e.encode() + b"\0" for e in externos) + struct.pack("<i", 0) + b"\0"
    ini = -(-(48 + len(m)) // 16) * 16
    return struct.pack(">4IB3x", 0, 0, 22, 0, 0) + struct.pack(">Iqqq", len(m), ini + len(dados), ini, 0) + m + bytes(ini - 48 - len(m)) + dados


def unity_jogo():
    """{nome: conteúdo} de um jogo com um texto de cada tipo."""
    classes = [("UnityEngine.UI", "Text"), ("TMPro", "TextMeshProUGUI"), ("UnityEngine.UI", "Dropdown"), ("TMPro", "TMP_FontAsset"), ("Vila", "Falas"), ("UnityEngine.UI", "Button")]
    scripts = {i: (115, _u(c) + bytes(20) + _u(c) + _u(e) + _u("Assembly-CSharp.dll")) for i, (e, c) in enumerate(classes, 1)}

    def aponta(arquivo, i):
        return struct.pack("<iq", arquivo, i)

    def mono(classe, resto):
        return 114, aponta(0, 1) + struct.pack("<I", 1) + aponta(1, [c for _, c in classes].index(classe) + 1) + struct.pack("<I", 0) + resto
    grafico = aponta(0, 0) + struct.pack("<4fI4f2I", 1, 1, 1, 1, 1, 0, 0, 0, 0, 1, 0)
    letra = aponta(0, 0) + struct.pack("<10If", 30, 0, 0, 10, 40, 4, 0, 1, 0, 0, 1.0)
    ascii_so = b"".join(struct.pack("<3If", 1, c, c, 1.0) for c in range(32, 127))
    cena = {
        1: (1, struct.pack("<I", 0) + struct.pack("<I", 5) + _u("Main Door") + struct.pack("<H?x", 0, True)),
        2: mono("Text", grafico + letra + _u("Press any key")),
        3: mono("TextMeshProUGUI", grafico + _u("The door is not open") + struct.pack("<I", 0) + aponta(0, 5) + bytes(80)),
        4: mono("Dropdown", bytes(40) + _u("Normal") + _u("Highlighted") + bytes(24) + struct.pack("<I", 2) + _u("Very easy") + aponta(0, 0) + _u("Very hard") + aponta(0, 0) + bytes(16)),
        5: mono("TMP_FontAsset", bytes(60) + struct.pack("<I", 95) + ascii_so + bytes(40)),
        6: mono("Falas", _u("Main Door") + _u("An old friend waits") + struct.pack("<I", 7) + _u("vila/fundo.png") + _u("Fire Bomb Button")),
        7: (49, _u("dialogue") + _u(json.dumps({"id": "a1", "text": "Who goes there?"}))),
        8: (102, aponta(0, 1) + _u("Way out") + bytes(48)),
        9: mono("Button", _u("Some inner thing")),
    }
    s = [t.encode() for t in ("You found a rusty key!", "Collection was modified; enumeration operation may not execute.", "Mouse X", "Main Door", "Horizontal", "Fire Bomb Button")]
    lista, dados = b"", b"".join(s)
    for i, t in enumerate(s):
        lista += struct.pack("<2I", len(t), sum(map(len, s[:i])))
    meta = struct.pack("<6I", 0xFAB11BAF, 29, 64, len(lista), 64 + len(lista), len(dados)) + bytes(40) + lista + dados + b"o resto, que nao muda"
    return {"globalgamemanagers": unity_arquivo({1: (13, struct.pack("<I", 1) + _u("Fire Bomb Button") + bytes(40))}), "globalgamemanagers.assets": unity_arquivo(scripts),
            "level0": unity_arquivo(cena, ["globalgamemanagers.assets"]), "il2cpp_data/Metadata/global-metadata.dat": meta}


def unity(t):
    """Cada texto da tela muda no lugar dele, e os nomes que o jogo usa por dentro ficam."""
    if not shutil.which("unity-textos"):
        raise Falta("sem o unity-textos")
    import textos_unity
    from portes.unity import codigo
    jogo = unity_jogo()
    sabe = {"Press any key", "The door is not open", "Very easy", "Very hard", "An old friend waits", "Who goes there?", "Way out", "You found a rusty key!"}
    sem_mudar = {"Main Door", "vila/fundo.png", "Fire Bomb Button", "Some inner thing", "Highlighted"}

    def conferir(x):
        cena, meta = x["level0"], codigo.Metadados(x["il2cpp_data/Metadata/global-metadata.dat"])
        for a in sabe - {"You found a rusty key!", "Who goes there?", "The door is not open"}:
            assert _u("Já " + a) in cena and _u(a) not in cena, a
        # A fonte desse texto não tem o acento, e não sabe desenhar o que falta.
        assert _u("Ja The door is not open") in cena and '"text": "Já Who goes there?"'.encode() in cena, cena
        assert all(_u(a) in cena for a in sem_mudar)
        # O que não coube na caixa encolhe: o Text passa a ajustar o tamanho, de 10 até o de antes.
        p = cena.index(_u("Já Press any key"))
        assert struct.unpack("<5I", cena[p - 44:p - 24]) == (30, 0, 1, 10, 30)
        assert list(meta.textos.values()) == ["Já You found a rusty key!", "Collection was modified; enumeration operation may not execute.", "Mouse X", "Main Door", "Horizontal", "Fire Bomb Button"], meta.textos
        assert b"o resto, que nao muda" in meta.b
    for n, b in jogo.items():
        t.por("solto/Vila_Data/" + n, b)
    t.motor("traduzir", os.path.join(t.pasta, "solto"))
    with zipfile.ZipFile(t.pronto["traduz"]) as z:
        x = {n.split("Vila_Data/")[-1]: z.read(n) for n in z.namelist()}
    assert set(x) == {"level0", "il2cpp_data/Metadata/global-metadata.dat"}, set(x)
    conferir(x)
    # Num APK, com o mesmo jogo.
    with zipfile.ZipFile(amostras.MODELO) as z:
        base = {n: z.read(n) for n in ("AndroidManifest.xml", "classes.dex", "resources.arsc")}
    t.motor("traduzir", t.zipar("Vila.apk", {**base, "lib/arm64-v8a/libunity.so": amostras.elf(), **{"assets/bin/Data/" + n.replace("il2cpp_data", "Managed"): b for n, b in jogo.items()}}), saida="unity-apk")
    with zipfile.ZipFile(t.pronto["traduz"]) as z:
        conferir({n[len("assets/bin/Data/"):].replace("Managed", "il2cpp_data"): z.read(n) for n in z.namelist() if n.startswith("assets/bin/Data/")})
    # No .data de um jogo de navegador.
    cab, p = b"", 20 + sum(12 + len(n) for n in jogo)
    for n, b in jogo.items():
        cab += struct.pack("<3I", p, len(b), len(n)) + n.encode()
        p += len(b)
    t.motor("traduzir", t.por("Vila.data", textos_unity.DadosDaWeb.MARCA + struct.pack("<I", 20 + len(cab)) + cab + b"".join(jogo.values())), saida="unity-web")
    d = textos_unity.DadosDaWeb(t.pronto["traduz"], None)
    conferir({n: d.ler(n) for n in d.nomes})


def unity_mono_vivo(t):
    """As frases de uma DLL do Mono: a DLL trocada roda no Mono de verdade e diz as novas."""
    if not all(map(shutil.which, ("unity-textos", "mcs", "mono"))):
        raise Falta("sem o unity-textos e o Mono")
    fonte = t.por("a.cs", """using System; class A { static string Um(int n) { return "You have " + n + " coins"; }
static void Main() { Console.OutputEncoding = new System.Text.UTF8Encoding(false); string s = "It is time to go"; Console.WriteLine(s + s.Length); Console.WriteLine("Horizontal"); Console.WriteLine("The end is near"); } }""")
    t.por("solto/Vila_Data/globalgamemanagers", unity_arquivo({1: (1, bytes(8) + _u("Nada") + bytes(4))}))
    os.makedirs(d := os.path.join(t.pasta, "solto", "Vila_Data", "Managed"))
    subprocess.run(["mcs", f"-out:{d}/Assembly-CSharp.dll", fonte], check=True, timeout=120)
    t.motor("traduzir", os.path.join(t.pasta, "solto"))
    with zipfile.ZipFile(t.pronto["traduz"]) as z:
        n, = z.namelist()
        novo = t.por("b.exe", z.read(n))
    r = subprocess.run(["mono", novo], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60).stdout.decode("utf-8", "replace")
    assert r.split("\n")[:3] == ["Já It is time to go19", "Horizontal", "Já The end is near"], r


CASOS = (renpy, renpy_no_apk, renpy_trancado, renpy_vivo, unreal, unreal_no_apk, programa_electron, jogo_nw, love, love_outro_alfabeto, love_vivo, godot, godot_vivo, unity, unity_mono_vivo)
