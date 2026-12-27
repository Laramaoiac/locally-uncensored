"""Formatos de jogos que saem de motores mais antigos ou menos comuns: RPG Maker XP/VX/VX Ace, jogos .jar de celular e GDevelop."""

import array
import json
import os
import re
import struct
import sys
import zipfile
import zlib

import formatos

# ─── RPG Maker XP, VX e VX Ace ──────────────────────────────────────────────

RGSS_EXT = (".rgssad", ".rgss2a", ".rgss3a")
RGSS_DADOS = re.compile(r"(^|/)Data/[^/]+\.(rxdata|rvdata2?)$", re.I)
RGSS_MARCA = b"RGSSAD\0"
_M = 0xFFFFFFFF


def _cifra(dados, chave):
    """O pacote do RPG Maker esconde cada arquivo com uma chave que anda a cada 4 bytes. O mesmo cálculo abre e fecha."""
    fluxo, k = array.array("I", bytes(len(dados) + 3 & ~3)), chave
    for i in range(len(fluxo)):
        fluxo[i] = k
        k = k * 7 + 3 & _M
    if sys.byteorder == "big":
        fluxo.byteswap()
    n = len(dados)
    return (int.from_bytes(dados, "little") ^ int.from_bytes(fluxo.tobytes()[:n], "little")).to_bytes(n, "little")


def rgss_indice(b):
    """{nome: (posição, tamanho, chave)} de um pacote .rgssad, .rgss2a ou .rgss3a."""
    if b[:7] != RGSS_MARCA or b[7] not in (1, 3):
        raise formatos.Erro("não é um pacote do RPG Maker")
    r = {}
    if b[7] == 3:
        k, o = struct.unpack_from("<I", b, 8)[0] * 9 + 3 & _M, 12
        while o + 16 <= len(b):
            pos, tam, chave, n = (x ^ k for x in struct.unpack_from("<4I", b, o))
            if not pos:
                break
            if n > 4096 or pos + tam > len(b):
                raise formatos.Erro("o índice do pacote não fecha")
            nome = bytes(c ^ (k >> 8 * (i % 4)) & 255 for i, c in enumerate(b[o + 16:o + 16 + n]))
            r[nome.decode("utf-8", "replace").replace("\\", "/")] = (pos, tam, chave)
            o += 16 + n
        return r
    k, o = 0xDEADCAFE, 8
    while o + 8 <= len(b):
        n = struct.unpack_from("<I", b, o)[0] ^ k
        k, o = k * 7 + 3 & _M, o + 4
        if n > 4096 or o + n + 4 > len(b):
            raise formatos.Erro("o índice do pacote não fecha")
        nome = bytearray()
        for c in b[o:o + n]:
            nome.append(c ^ k & 255)
            k = k * 7 + 3 & _M
        tam = struct.unpack_from("<I", b, o + n)[0] ^ k
        k, o = k * 7 + 3 & _M, o + n + 4
        if o + tam > len(b):
            raise formatos.Erro("o índice do pacote não fecha")
        r[bytes(nome).decode("utf-8", "replace").replace("\\", "/")] = (o, tam, k)
        o += tam
    return r


def rgss_ler(b, onde):
    pos, tam, chave = onde
    return _cifra(b[pos:pos + tam], chave)


def rgss_trocar(b, novos):
    """O pacote B com o conteúdo de alguns arquivos trocado: NOVOS {nome: bytes}. O resto vai como está, sem abrir."""
    if b[7] == 3:
        k, o, cab, corpo = struct.unpack_from("<I", b, 8)[0] * 9 + 3 & _M, 12, [b[:12]], []
        entradas = []
        for nome, (pos, tam, chave) in rgss_indice(b).items():
            n = struct.unpack_from("<I", b, o + 12)[0] ^ k
            entradas.append((b[o + 16:o + 16 + n], chave, _cifra(novos[nome], chave) if nome in novos else b[pos:pos + tam]))
            o += 16 + n
        pos = 12 + sum(16 + len(n) for n, *_ in entradas) + 16
        for n, chave, d in entradas:
            cab += [struct.pack("<4I", pos ^ k, len(d) ^ k, chave ^ k, len(n) ^ k), n]
            corpo.append(d)
            pos += len(d)
        return b"".join((*cab, struct.pack("<4I", k, k, k, k), *corpo))
    r, fim = [], 0
    for nome, (pos, tam, chave) in rgss_indice(b).items():
        if nome in novos:  # a chave de cada arquivo não depende do tamanho dos que vêm antes
            r += [b[fim:pos - 4], struct.pack("<I", len(novos[nome]) ^ _anterior(chave)), _cifra(novos[nome], chave)]
            fim = pos + tam
    return b"".join((*r, b[fim:]))


def _anterior(k):
    """A chave de um passo antes de K."""
    return (k - 3) * 0xB6DB6DB7 & _M


class Texto(bytes):
    """Um texto guardado pelo Ruby, com o lugar dele no arquivo: `ini` é onde começa o tamanho, `fim` onde acaba o conteúdo."""
    ini = fim = 0

    def __str__(self):
        return self.decode("utf-8", "surrogateescape")


class Objeto(dict):
    classe = ""


class Marshal:
    """Lê o que o Ruby gravou com Marshal.dump. Só dados: nenhuma classe do jogo é criada."""

    def __init__(self, b):
        if b[:2] != b"\4\b":
            raise formatos.Erro("não é um arquivo do Ruby")
        self.b, self.o, self.simbolos, self.objetos = b, 2, [], []

    def num(self):
        c = struct.unpack_from("b", self.b, self.o)[0]
        self.o += 1
        if c == 0:
            return 0
        if 4 < c:
            return c - 5
        if c < -4:
            return c + 5
        n = abs(c)
        v = int.from_bytes(self.b[self.o:self.o + n], "little")
        self.o += n
        return v if c > 0 else v - (1 << 8 * n)

    def cru(self):
        n = self.num()
        if n < 0 or self.o + n > len(self.b):
            raise formatos.Erro("arquivo do Ruby cortado")
        self.o += n
        return self.b[self.o - n:self.o]

    def ler(self):
        t, ini = self.b[self.o:self.o + 1], self.o
        self.o += 1
        if t in b"0TF" and t:
            return {b"0": None, b"T": True, b"F": False}[t]
        if t == b"i":
            return self.num()
        if t == b":":
            self.simbolos.append(self.cru().decode("utf-8", "replace"))
            return self.simbolos[-1]
        if t == b";":
            return self.simbolos[self.num()]
        if t == b"@":
            return self.objetos[self.num()]
        if t == b"I":
            v = self.ler()
            for _ in range(self.num()):
                self.ler(), self.ler()
            return v
        if t == b"e":  # um módulo a mais no objeto
            self.ler()
            return self.ler()
        if t == b"C":
            self.ler()
            return self.ler()
        lugar = len(self.objetos)
        self.objetos.append(None)

        def guarda(v):
            self.objetos[lugar] = v
            return v
        if t == b'"':
            v = Texto(self.cru())
            v.ini, v.fim = ini + 1, self.o
            return guarda(v)
        if t == b"[":
            r = guarda([])
            r.extend(self.ler() for _ in range(self.num()))
            return r
        if t in (b"{", b"}"):
            r = guarda([])  # em pares: uma chave pode ser um objeto
            r.extend((self.ler(), self.ler()) for _ in range(self.num()))
            if t == b"}":
                self.ler()
            return r
        if t in (b"o", b"S"):
            r = guarda(Objeto())
            r.classe = self.ler()
            for _ in range(self.num()):
                k = self.ler()
                r[k] = self.ler()
            return r
        if t == b"u":
            self.ler()
            return guarda(self.cru())
        if t == b"U":
            self.ler()
            return guarda(self.ler())
        if t == b"f":
            return guarda(float(self.cru().split(b"\0")[0]))
        if t == b"l":
            self.o += 1
            n = 2 * self.num()
            self.o += n
            return guarda(int.from_bytes(self.b[self.o - n:self.o], "little") * (-1 if self.b[ini + 1:ini + 2] == b"-" else 1))
        if t in (b"c", b"m", b"M"):
            return guarda(self.cru())
        if t == b"/":
            v = self.cru()
            self.o += 1
            return guarda(v)
        raise formatos.Erro(f"tipo {t!r} que o motor não conhece num arquivo do Ruby")


def numero_ruby(n):
    """N do jeito que o Marshal do Ruby escreve um tamanho."""
    if n == 0:
        return b"\0"
    if n < 123:
        return bytes((n + 5,))
    c = (n.bit_length() + 7) // 8
    return bytes((c,)) + n.to_bytes(c, "little")


def rgss_scripts(b):
    """[(nome, código Ruby)] do Scripts.rxdata/.rvdata/.rvdata2."""
    r = []
    for s in Marshal(b).ler():
        r.append((str(s[1]) if isinstance(s[1], Texto) else "", zlib.decompress(s[2])))
    return r


def para_json(x):
    if isinstance(x, Texto):
        return str(x).encode("utf-8", "replace").decode("utf-8")
    if isinstance(x, bytes):
        return f"({len(x)} bytes)"
    if isinstance(x, Objeto):
        return {"classe": x.classe, **{str(k): para_json(v) for k, v in x.items()}}
    if isinstance(x, list):
        return [list(map(para_json, v)) if isinstance(v, tuple) else para_json(v) for v in x]
    return x


# ─── jogos .jar de celular antigo ───────────────────────────────────────────

_TELAS = ((128, 128), (128, 160), (176, 208), (176, 220), (208, 208), (240, 320), (240, 400), (320, 240), (360, 640), (480, 800), (640, 360))


def j2me_manifesto(b):
    """{chave: valor} do MANIFEST.MF, com as linhas quebradas juntas."""
    t = re.sub(r"\r\n?", "\n", b.decode("utf-8-sig", "replace"))
    return dict((k.strip(), v.strip()) for k, s, v in (li.partition(":") for li in re.sub(r"\n ", "", t).split("\n")) if s)


def j2me_tela(z, mf, nome):
    """O tamanho de tela para que o jogo foi feito: o que ele diz, o do nome do arquivo ou o da maior imagem de tela cheia."""
    for k, v in mf.items():
        m = re.search(r"(?:display|screen)[-_ ]?size", k, re.I) and re.search(r"(\d{2,4})\D+(\d{2,4})", v)
        if m and 96 <= int(m[1]) <= 1280 and 65 <= int(m[2]) <= 1280:
            return int(m[1]), int(m[2])
    m = re.search(r"(?<!\d)(\d{3})\s?[xX×]\s?(\d{3})(?!\d)", nome)
    if m and 96 <= int(m[1]) <= 800 and 96 <= int(m[2]) <= 800:
        return int(m[1]), int(m[2])
    medidas = []
    for i in z.infolist():
        if i.filename.lower().endswith(".png"):
            with z.open(i) as f:
                c = f.read(24)
            if c[:8] == b"\x89PNG\r\n\x1a\n" and len(c) == 24:
                medidas.append(struct.unpack(">II", c[16:24]))
    cheias = [t for t in _TELAS if t in medidas]
    return max(cheias, key=lambda t: t[0] * t[1]) if cheias else (240, 320)


def j2me_ler(caminho):
    """(manifesto, tela, ícone ou None) de um .jar."""
    with zipfile.ZipFile(caminho) as z:
        nomes = {n.lower(): n for n in z.namelist()}
        mf = j2me_manifesto(z.read(nomes["meta-inf/manifest.mf"]))
        partes = [p.strip() for p in mf.get("MIDlet-1", "").split(",")]
        for c in (mf.get("MIDlet-Icon", ""), partes[1] if len(partes) > 2 else ""):
            n = nomes.get(c.strip("/ ").lower())
            if n:
                return mf, j2me_tela(z, mf, os.path.basename(caminho)), z.read(n)
        return mf, j2me_tela(z, mf, os.path.basename(caminho)), None



# ─── GDevelop ───────────────────────────────────────────────────────────────

GDEVELOP = re.compile(r"gdjs\.projectData\s*=\s*(?=\{)")


def gdevelop_dados(s):
    """(projeto, começo e fim dele em S) do data.js de um jogo GDevelop, ou None."""
    m = GDEVELOP.search(s)
    if not m:
        return None
    try:
        d, fim = json.JSONDecoder().raw_decode(s, m.end())
    except ValueError:
        return None
    return (d, m.end(), fim) if isinstance(d, dict) else None
