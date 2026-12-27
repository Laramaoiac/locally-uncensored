"""Amostras dos motores mais antigos, feitas aqui: um .jar de celular, jogos do RPG Maker VX Ace e XP, um do GDevelop e scripts Lua compilados."""

import base64
import json
import os
import struct
import sys
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "rootfs"))
import antigos  # noqa: E402

# Um MIDlet nosso, compilado para o Java 1.2 dos celulares: pinta a tela da cor que está em /res/cor.bin e escreve "funcionou".
# A classe se chama "a", como as dos jogos passados por um ofuscador.
CLASSES = {"a.class": (
    "yv66vgAAADQAQwoAAgADBwAEDAAFAAYBACBqYXZheC9taWNyb2VkaXRpb24vbWlkbGV0L01JRGxldAEABjxpbml0PgEAAygpVgoACAAJBwAKDAALAAwBABBqYXZhL2xhbmcvT2JqZWN0"
    "AQAIZ2V0Q2xhc3MBABMoKUxqYXZhL2xhbmcvQ2xhc3M7CAAOAQAML3Jlcy9jb3IuYmluCgAQABEHABIMABMAFAEAD2phdmEvbGFuZy9DbGFzcwEAE2dldFJlc291cmNlQXNTdHJlYW0B"
    "ACkoTGphdmEvbGFuZy9TdHJpbmc7KUxqYXZhL2lvL0lucHV0U3RyZWFtOwcAFgEAF2phdmEvaW8vRGF0YUlucHV0U3RyZWFtCgAVABgMAAUAGQEAGChMamF2YS9pby9JbnB1dFN0cmVh"
    "bTspVgoAFQAbDAAcAB0BAAdyZWFkSW50AQADKClJCQAfACAHACEMACIAIwEAAWEBAANjb3IBAAFJBwAlAQATamF2YS9sYW5nL0V4Y2VwdGlvbgcAJwEAA2EkYgoAJgADCgAmACoMACsA"
    "LAEAEXNldEZ1bGxTY3JlZW5Nb2RlAQAEKFopVgoALgAvBwAwDAAxADIBACBqYXZheC9taWNyb2VkaXRpb24vbGNkdWkvRGlzcGxheQEACmdldERpc3BsYXkBAEYoTGphdmF4L21pY3Jv"
    "ZWRpdGlvbi9taWRsZXQvTUlEbGV0OylMamF2YXgvbWljcm9lZGl0aW9uL2xjZHVpL0Rpc3BsYXk7CgAuADQMADUANgEACnNldEN1cnJlbnQBACkoTGphdmF4L21pY3JvZWRpdGlvbi9s"
    "Y2R1aS9EaXNwbGF5YWJsZTspVgMA/wAAAQAEQ29kZQEAD0xpbmVOdW1iZXJUYWJsZQEACHN0YXJ0QXBwAQANU3RhY2tNYXBUYWJsZQEACHBhdXNlQXBwAQAKZGVzdHJveUFwcAEACDxj"
    "bGluaXQ+AQAKU291cmNlRmlsZQEABmEuamF2YQEADElubmVyQ2xhc3NlcwEAAWIAIQAfAAIAAAABAAgAIgAjAAAABQABAAUABgABADgAAAAdAAEAAQAAAAUqtwABsQAAAAEAOQAAAAYA"
    "AQAAAAUABAA6AAYAAQA4AAAAdwADAAIAAAAyKrYABxINtgAPTLsAFVkrtwAXtgAaswAepwAETLsAJlm3AChMKwS2ACkquAAtK7YAM7EAAQAAABgAGwAkAAIAOQAAAB4ABwAAAAwACgAN"
    "ABgADgAcAA8AJAAQACkAEQAxABIAOwAAAAcAAlsHACQAAAQAPAAGAAEAOAAAABkAAAABAAAAAbEAAAABADkAAAAGAAEAAAATAAQAPQAsAAEAOAAAABkAAAACAAAAAbEAAAABADkAAAAG"
    "AAEAAAAUAAgAPgAGAAEAOAAAAB4AAQAAAAAABhI3swAesQAAAAEAOQAAAAYAAQAAAAYAAgA/AAAAAgBAAEEAAAAKAAEAJgAfAEIACA=="), "a$b.class": (
    "yv66vgAAADQALwoAAgADBwAEDAAFAAYBAB9qYXZheC9taWNyb2VkaXRpb24vbGNkdWkvQ2FudmFzAQAGPGluaXQ+AQADKClWCQAIAAkHAAoMAAsADAEAAWEBAANjb3IBAAFJCgAOAA8H"
    "ABAMABEAEgEAIWphdmF4L21pY3JvZWRpdGlvbi9sY2R1aS9HcmFwaGljcwEACHNldENvbG9yAQAEKEkpVgoAFAAVBwAWDAAXABgBAANhJGIBAAhnZXRXaWR0aAEAAygpSQoAFAAaDAAb"
    "ABgBAAlnZXRIZWlnaHQKAA4AHQwAHgAfAQAIZmlsbFJlY3QBAAcoSUlJSSlWAwD///8IACIBAAlmdW5jaW9ub3UKAA4AJAwAJQAmAQAKZHJhd1N0cmluZwEAGChMamF2YS9sYW5nL1N0"
    "cmluZztJSUkpVgEABENvZGUBAA9MaW5lTnVtYmVyVGFibGUBAAVwYWludAEAJihMamF2YXgvbWljcm9lZGl0aW9uL2xjZHVpL0dyYXBoaWNzOylWAQAKU291cmNlRmlsZQEABmEuamF2"
    "YQEADElubmVyQ2xhc3NlcwEAAWIAIAAUAAIAAAAAAAIAAAAFAAYAAQAnAAAAHQABAAEAAAAFKrcAAbEAAAABACgAAAAGAAEAAAAHAAQAKQAqAAEAJwAAAEAABQACAAAAKCuyAAe2AA0r"
    "AwMqtgATKrYAGbYAHCsSILYADSsSIRAUEBQQFLYAI7EAAAABACgAAAAGAAEAAAAIAAIAKwAAAAIALAAtAAAACgABABQACAAuAAg=")}
# local vidas = 3; local function soma(a, b) return a + b end; print("vidas", soma(vidas, 4))
LUA51 = (
    "G0x1YVEAAQQIBAgAAAAAAAAAAAAAAAAAAAAAAAAAAgcKAAAAAQAAAGQAAACFQAAAwYAAAAABgABAAQAAgcEAABwBgAGcQAAAHgCAAAQAAAADAAAAAAAACEAEBgAAAAAAAABwcmludAAE"
    "BgAAAAAAAAB2aWRhcwADAAAAAAAAEEABAAAAAAAAAAAAAAACAAAABAAAAAACAAMDAAAAjEAAAJ4AAAEeAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
LUAJIT = (
    "G0xKAgoPAAIDAAAAAiACAQBMAgIAPAMACQADAAopAAMAMwEAADYCAQAnBAIAEgUBABIHAAApCAQAQgUDAEECAQFLAAEACnZpZGFzCnByaW50AAA=")
FALA = ("The old door will not open. Someone locked it from the", "other side, long ago.")
AVISO = "You need a key to open this door."


def jar(caminho, cor):
    with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nMIDlet-1: Bola, , a\r\nMIDlet-Name: Bola\r\nMIDlet-Vendor: Trecompi\r\nMIDlet-Version: 1.2.3\r\n"
                   "Nokia-MIDlet-Original-Display-Size: 176,\r\n 208\r\nMicroEdition-Configuration: CLDC-1.1\r\nMicroEdition-Profile: MIDP-2.0\r\n\r\n")
        for n, b in CLASSES.items():
            z.writestr(n, base64.b64decode(b))
        z.writestr("res/cor.bin", bytes((0, *cor)))
    return caminho


# ── o que o Ruby gravaria ──


def ruby(x, simbolos=None, raiz=True, novo=True):
    """X como o Marshal.dump do Ruby. Um dict com "classe" é um objeto; NOVO põe a codificação nos textos, como o VX Ace."""
    s = {} if simbolos is None else simbolos

    def sim(t):
        if t in s:
            return b";" + antigos.numero_ruby(s[t])
        s[t] = len(s)
        return b":" + antigos.numero_ruby(len(t.encode())) + t.encode()

    def vai(v):
        return ruby(v, s, False, novo)
    if x is None or isinstance(x, bool):
        r = {None: b"0", True: b"T", False: b"F"}[x]
    elif isinstance(x, int):
        r = b"i" + antigos.numero_ruby(x)
    elif isinstance(x, str):
        t = x.encode()
        r = b'"' + antigos.numero_ruby(len(t)) + t
        r = b"I" + r + antigos.numero_ruby(1) + sim("E") + b"T" if novo else r
    elif isinstance(x, bytes):
        r = b'"' + antigos.numero_ruby(len(x)) + x
    elif isinstance(x, list):
        r = b"[" + antigos.numero_ruby(len(x)) + b"".join(map(vai, x))
    elif "classe" in x:
        r = b"o" + sim(x["classe"]) + antigos.numero_ruby(len(x) - 1) + b"".join(sim("@" + k) + vai(v) for k, v in x.items() if k != "classe")
    else:
        r = b"{" + antigos.numero_ruby(len(x)) + b"".join(vai(k) + vai(v) for k, v in x.items())
    return (b"\4\b" if raiz else b"") + r


def _cmd(cod, *ps):
    return {"classe": "RPG::EventCommand", "code": cod, "indent": 0, "parameters": list(ps)}


def dados_rgss(ace):
    ext = "rvdata2" if ace else "rxdata"
    fala = [_cmd(101, "", 0, 0, 2), _cmd(401, FALA[0]), _cmd(401, FALA[1])] if ace else [_cmd(101, FALA[0]), _cmd(401, FALA[1])]
    pagina = {"classe": "RPG::Event::Page", "list": [*fala, *([_cmd(101, "", 0, 0, 2), _cmd(401, AVISO)] if ace else [_cmd(101, AVISO)]),
                                                      _cmd(102, ["Open the door", "Go away"], 2), _cmd(231, 1, "Door_Picture"), _cmd(0)]}
    mapa = {"classe": "RPG::Map", "tileset_id": 1, "events": {1: {"classe": "RPG::Event", "id": 1, "name": "EV001 door", "pages": [pagina]}}}
    itens = [None, {"classe": "RPG::Item", "id": 1, "name": "Healing Potion", "icon_name": "potion_red", "description": "Restores a little of your health."}]
    codigo = 'class Scene_Title\n  def main\n    print "ola"\n  end\nend\n'
    r = {f"Data/Map001.{ext}": ruby(mapa, novo=ace), f"Data/Items.{ext}": ruby(itens, novo=ace),
         f"Data/Scripts.{ext}": ruby([[1, "Scene_Title", zlib.compress(codigo.encode())]], novo=ace), "Graphics/Pictures/Door_Picture.png": b"\x89PNG\r\n\x1a\n" + bytes(range(101))}
    return r


def pacote_rgss(arquivos, versao):
    """O .rgss3a (3) ou o .rgssad (1) com ARQUIVOS, como o RPG Maker empacota."""
    nomes = {n: n.replace("/", "\\").encode() for n in arquivos}
    m = 0xFFFFFFFF
    if versao == 3:
        base, chave = 0x1234, 0x5678ABCD
        k = base * 9 + 3 & m
        pos, cab, corpo = 12 + sum(16 + len(n) for n in nomes.values()) + 16, [b"RGSSAD\0\3", struct.pack("<I", base)], []
        for n, d in arquivos.items():
            cab += [struct.pack("<4I", pos ^ k, len(d) ^ k, chave ^ k, len(nomes[n]) ^ k), bytes(c ^ (k >> 8 * (i % 4)) & 255 for i, c in enumerate(nomes[n]))]
            corpo.append(antigos._cifra(d, chave))
            pos += len(d)
        return b"".join((*cab, struct.pack("<4I", k, k, k, k), *corpo))
    k, r = 0xDEADCAFE, [b"RGSSAD\0\1"]
    for n, d in arquivos.items():
        r.append(struct.pack("<I", len(nomes[n]) ^ k))
        k = k * 7 + 3 & m
        for c in nomes[n]:
            r.append(bytes((c ^ k & 255,)))
            k = k * 7 + 3 & m
        r.append(struct.pack("<I", len(d) ^ k))
        k = k * 7 + 3 & m
        r.append(antigos._cifra(d, k))
    return b"".join(r)


def rgss(ace, exe=None):
    """{nome: bytes} da pasta de um jogo do RPG Maker."""
    d = dados_rgss(ace)
    r = {"Porta/Game." + ("rgss3a" if ace else "rgssad"): pacote_rgss(d, 3 if ace else 1), "Porta/Game.ini": "[Game]\r\nRTP=RPGVXAce\r\nTitle=A Porta\r\n".encode()}
    if exe:
        r["Porta/Game.exe"] = exe
    return r


# ── GDevelop ──

GD_PAGINA = """<!DOCTYPE html>
<html><head><meta charset="UTF-8"/><title>Porta</title>
<script src="runtimegame.js"></script><script src="data.js"></script><script src="code0.js"></script></head>
<body style="margin:0;background:#%s"><script>
document.write("<h1 style='font:40px sans-serif;color:#fff'>" + gdjs.projectData.objects[0].content.text + "</h1>");
</script></body></html>
"""


def gdevelop(cor="004080", texto="The old door will not open."):
    """O que o GDevelop exporta para a web, com o motor trocado por uma linha."""
    projeto = {"gdVersion": {"major": 5}, "properties": {"name": "A Porta", "version": "2.1.0", "orientation": "portrait", "packageName": "com.exemplo.porta", "windowWidth": 480, "windowHeight": 800},
               "objects": [{"name": "TituloObj", "type": "TextObject::Text", "content": {"text": texto, "font": "arial.ttf", "color": "255;255;255"}}],
               "variables": [{"name": "Dica", "type": "string", "value": AVISO}], "layouts": [{"name": "Main Scene", "objects": [], "instances": []}]}
    return {"index.html": GD_PAGINA % cor, "runtimegame.js": "var gdjs = {};\n",
            "data.js": f"gdjs.projectData = {json.dumps(projeto, ensure_ascii=False)};\ngdjs.runtimeGameOptions = {{\"projectDataOnlyExport\":false}};\n",
            "code0.js": 'gdjs.CenaCode = {};\ngdjs.CenaCode.eventsList0 = function(runtimeScene) {\nif (gdjs.evtTools.input.isKeyPressed(runtimeScene, "Return")) {\n'
                        'gdjs.CenaCode.GDTituloObj[i].getBehavior("Text").setText("Keys found: " + gdjs.evtTools.common.toString(gdjs.evtTools.variable.getVariableNumber(v.get("key count"))) + " so far");\n}\n};\n'}


def xp3(arquivos):
    """Um .xp3 do Kirikiri, com o índice sem compressão."""
    corpo, indice = b"", b""
    for n, d in arquivos.items():
        nome = n.encode("utf-16-le")
        info = struct.pack("<IQQH", 0, len(d), len(d), len(n)) + nome
        seg = struct.pack("<IQQQ", 0, 19 + len(corpo), len(d), len(d))
        adl = struct.pack("<I", zlib.adler32(d))
        partes = b"".join(t + struct.pack("<Q", len(x)) + x for t, x in ((b"info", info), (b"segm", seg), (b"adlr", adl)))
        indice += b"File" + struct.pack("<Q", len(partes)) + partes
        corpo += d
    return b"XP3\r\n \n\x1a\x8b\x67\x01" + struct.pack("<Q", 19 + len(corpo)) + corpo + b"\0" + struct.pack("<Q", len(indice)) + indice


def nscripter(cor="#008040", texto="funcionou"):
    """Uma visual novel NScripter de uma tela só: o fundo na cor dada e uma frase."""
    return {"0.txt": f"""*define
caption "Uma cena"
game
*start
bg {cor},1
setwindow 40,360,24,3,24,24,0,2,20,1,1,#444444,20,340,619,459
`{texto}@
*fim
click
goto *fim
""".replace("\n", "\r\n").encode("cp932")}


def gameboy():
    """Um cartucho de 32 KB que pinta a tela e para."""
    r = bytearray(32768)
    r[0x100:0x104] = b"\x00\xc3\x50\x01"
    r[0x104:0x134] = bytes.fromhex("CEED6666CC0D000B03730083000C000D0008111F8889000EDCCC6EE6DDDDD999BBBB67636E0EECCCDDDC999FBBB9333E")
    r[0x134:0x138] = b"BOLA"
    r[0x14D] = -sum(r[0x134:0x14D]) - 25 & 255
    r[0x150:0x158] = b"\x3e\xe4\xe0\x47\x18\xfe\x00\x00"
    return bytes(r)


def vpk(arquivos):
    """Um .vpk versão 1 da Valve, com os dados depois do índice."""
    arvore, corpo = b"", b""
    for n, d in arquivos.items():
        pasta, nome = n.rsplit("/", 1)
        base, ext = nome.rsplit(".", 1)
        arvore += f"{ext}\0{pasta}\0{base}\0".encode() + struct.pack("<IHHIIH", zlib.crc32(d), 0, 0x7FFF, len(corpo), len(d), 0xFFFF) + b"\0\0"
        corpo += d
    arvore += b"\0"
    return struct.pack("<III", 0x55AA1234, 1, len(arvore)) + arvore + corpo


def wasm_puro():
    """(module (func (export "soma") (param i32 i32) (result i32) local.get 0 local.get 1 i32.add))"""
    return bytes.fromhex("0061736d0100000001070160027f7f017f030201000708010473 6f6d6100000a09010700200020016a0b".replace(" ", ""))
