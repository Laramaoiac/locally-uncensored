"""Junta exemplos rotulados para o olho do cérebro: (classe, origem, bytes).

Lê pastas com projetos de código aberto e tira pedaços de arquivos cujo
conteúdo é conhecido pelo formato: a seção executável de um ELF, os índices de
um .glb, o áudio decodificado de um .ogg... O que não existe pronto (textura
DXT/ETC, som cru, SQLite, dado embaralhado) é gerado a partir de arquivos
reais. Só serve para treinar: nada daqui vai para o aplicativo.
"""

import base64
import bz2
import collections
import io
import json
import lzma
import os
import random
import re
import sqlite3
import struct
import subprocess
import tempfile
import wave
import zipfile
import zlib

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
JANELA = 8192
LINGUAS = {
    "javascript": "js mjs cjs ts tsx jsx mts cts", "python": "py pyi", "lua": "lua", "csharp": "cs csx", "java": "java kt kts",
    "c": "c h cpp hpp cc cxx hh m mm inl", "rust": "rs", "go": "go", "gdscript": "gd", "renpy": "rpy rpym", "smali": "smali",
    "shader": "frag vert glsl hlsl metal slang fx fragment vertex vs fs shader", "actionscript": "as", "html": "html htm",
    "css": "css scss less", "json": "json map", "xml": "xml svg xaml plist vcxproj csproj props targets", "csv": "csv tsv",
    "ini": "ini properties toml yaml yml cfg conf", "shell": "sh bash bat ps1", "texto": "md txt rst",
}
DE_EXT = {e: c for c, es in LINGUAS.items() for e in es.split()}
PULAR = {".git", ".hg", "proc", "sys", "__MACOSX"}


def listar(raizes, privados):
    """{extensão: [caminhos]} de tudo o que há nas pastas."""
    r = collections.defaultdict(list)
    for raiz in raizes:
        for d, ds, fs in os.walk(raiz):
            ds[:] = sorted(x for x in ds if x not in PULAR and os.path.join(d, x) not in privados)
            for f in sorted(fs):
                p = os.path.join(d, f)
                if not os.path.islink(p):
                    r[f.rsplit(".", 1)[-1].lower() if "." in f else ""].append(p)
    return r


def ler(p, limite=64 << 20):
    try:
        if not 64 <= os.path.getsize(p) <= limite:
            return b""
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return b""


def pedaco(r, d, minimo=1024):
    t = max(minimo, r.choice((1024, 2048, 4096, 8192, 8192, 8192)))
    if len(d) <= t:
        return bytes(d)
    o = r.randrange(len(d) - t)
    if r.random() < 0.7:
        o &= ~3
    return bytes(d[o:o + t])


# ─── formatos de programa ───────────────────────────────────────────────────

MAQ_ELF = {183: "codigo_arm64", 40: "codigo_arm32", 62: "codigo_x64", 3: "codigo_x86"}
MAQ_PE = {0xAA64: "codigo_arm64", 0x1C4: "codigo_arm32", 0x1C0: "codigo_arm32", 0x8664: "codigo_x64", 0x14C: "codigo_x86"}


def secoes_elf(b):
    """[(nome, tipo, flags, dados)] e a máquina."""
    if b[:4] != b"\x7fELF" or b[5] != 1:
        return None, []
    m = struct.unpack_from("<H", b, 18)[0]
    if b[4] == 2:
        off, (tam, n, ns) = struct.unpack_from("<Q", b, 40)[0], struct.unpack_from("<HHH", b, 58)
        campos = [struct.unpack_from("<IIQQQQ", b, off + i * tam) for i in range(n)]
    else:
        off, (tam, n, ns) = struct.unpack_from("<I", b, 32)[0], struct.unpack_from("<HHH", b, 46)
        campos = [struct.unpack_from("<IIIIII", b, off + i * tam) for i in range(n)]
    if not campos or ns >= len(campos):
        return m, []
    nomes = b[campos[ns][4]:campos[ns][4] + campos[ns][5]]
    return m, [(nomes[c[0]:nomes.find(b"\0", c[0])].decode("latin-1"), c[1], c[2], b[c[4]:c[4] + c[5]] if c[1] != 8 else b"")
               for c in campos]


def do_elf(b, soltos):
    m, ss = secoes_elf(b)
    cls = MAQ_ELF.get(m)
    exe = b"".join(d for _, _, fl, d in ss if fl & 4)
    if cls and len(exe) > 1500:
        soltos(cls, exe)
    for nome, _, _, d in ss:
        if len(d) > 3000:
            if nome in (".symtab", ".dynsym", ".rela.dyn", ".rel.dyn", ".rela.plt", ".eh_frame_hdr"):
                soltos("tabela", d)
            elif nome in (".strtab", ".dynstr") or (nome.startswith(".rodata") and sum(32 <= c < 127 or c == 0 for c in d[:4096]) > 3500):
                soltos("textos", d)


def do_ar(b, soltos):
    """Os .o de um .a, juntos por membro."""
    o, junto, maq = 8, bytearray(), None
    while o + 60 <= len(b) and len(junto) < 400000:
        try:
            tam = int(b[o + 48:o + 58])
        except ValueError:
            break
        m, ss = secoes_elf(b[o + 60:o + 60 + tam]) if b[o + 60:o + 64] == b"\x7fELF" else (None, [])
        if m:
            maq = m
            junto += b"".join(d for _, _, fl, d in ss if fl & 4)
        o += 60 + tam + (tam & 1)
    if maq in MAQ_ELF and len(junto) > 1500:
        soltos(MAQ_ELF[maq], bytes(junto))


def do_pe(b, soltos):
    if b[:2] != b"MZ" or len(b) < 1024:
        return
    pe = struct.unpack_from("<I", b, 60)[0]
    if b[pe:pe + 4] != b"PE\0\0":
        return
    maq, n = struct.unpack_from("<HH", b, pe + 4)
    opt = struct.unpack_from("<H", b, pe + 20)[0]
    mais = struct.unpack_from("<H", b, pe + 24)[0] == 0x20B
    clr = struct.unpack_from("<II", b, pe + 24 + (112 if mais else 96) + 14 * 8)
    for i in range(n):
        s = pe + 24 + opt + i * 40
        nome = b[s:s + 8].rstrip(b"\0")
        tam, ini = struct.unpack_from("<II", b, s + 16)
        fl = struct.unpack_from("<I", b, s + 36)[0]
        d = b[ini:ini + tam]
        if len(d) < 1500:
            continue
        if clr[0] and nome == b".text":
            k = d.find(b"BSJB")
            if k > 0:
                soltos("codigo_net", d[:k] if k > 1500 else d)
                for marca in (b"#Strings\0", b"#US\0"):
                    j = d.find(marca, k, k + 400)
                    if j > 0:
                        oo, tt = struct.unpack_from("<II", d, j - 8)
                        if tt > 3000:
                            soltos("textos", d[k + oo:k + oo + tt])
        elif not clr[0] and fl & 0x20000000 and maq in MAQ_PE:
            soltos(MAQ_PE[maq], d)
        elif nome == b".reloc" and len(d) > 3000:
            soltos("tabela", d)


def do_dex(b, soltos):
    if b[:4] != b"dex\n" or len(b) < 4000:
        return
    mapa = struct.unpack_from("<I", b, 52)[0]
    itens = sorted((struct.unpack_from("<I", b, mapa + 4 + i * 12 + 8)[0], struct.unpack_from("<H", b, mapa + 4 + i * 12)[0])
                   for i in range(min(40, struct.unpack_from("<I", b, mapa)[0])))
    for (o, t), (f, _) in zip(itens, itens[1:] + [(len(b), 0)]):
        if f - o > 2500:
            c = {0x2001: "codigo_dex", 0x2002: "textos", 1: "tabela", 3: "tabela", 5: "tabela", 4: "tabela"}.get(t)
            if c:
                soltos(c, b[o:f])


def do_apk(p, soltos, r):
    try:
        z = zipfile.ZipFile(p)
        infos = z.infolist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return
    r.shuffle(infos)
    conta = collections.Counter()
    for i in infos:
        n = i.filename
        tipo = ("dex" if n.endswith(".dex") else "so" if n.endswith(".so") else "xml" if n.endswith(".xml") else
                "arsc" if n == "resources.arsc" else "class" if n.endswith(".class") else "pb" if n.endswith(".pb") else None)
        if not tipo or conta[tipo] >= {"xml": 90, "so": 8, "class": 25}.get(tipo, 3) or i.file_size > 40 << 20:
            continue
        try:
            b = z.read(i)
        except Exception:
            continue
        conta[tipo] += 1
        origem = f"{os.path.basename(p)}!{os.path.basename(n)}"
        if tipo == "dex":
            do_dex(b, lambda c, d: soltos(c, d, origem))
        elif tipo == "so":
            do_elf(b, lambda c, d: soltos(c, d, os.path.basename(n)))
        elif tipo == "xml" and b[:4] == b"\3\0\x08\0" and len(b) > 700:
            soltos("xml_android", b[8:], origem)
        elif tipo == "class" and len(b) > 1200:
            soltos("codigo_java", b, origem)
        elif tipo == "pb" and len(b) > 1200:
            soltos("protobuf", b, origem)
        elif tipo == "arsc" and len(b) > 5000 and struct.unpack_from("<H", b, 12)[0] == 1:
            tam = struct.unpack_from("<I", b, 16)[0]
            soltos("textos", b[12 + struct.unpack_from("<I", b, 32)[0]:12 + tam], origem)


def do_swf(b, soltos):
    if b[:3] == b"CWS":
        try:
            b = b[:8] + zlib.decompress(b[8:])
        except zlib.error:
            return
    elif b[:3] != b"FWS":
        return
    o = 8 + (5 + 4 * (b[8] >> 3) + 7) // 8 + 4
    junto = bytearray()
    while o + 2 <= len(b):
        h = struct.unpack_from("<H", b, o)[0]
        t, n = h >> 6, h & 63
        o += 2
        if n == 63:
            n = struct.unpack_from("<I", b, o)[0]
            o += 4
        if t in (82, 72, 12, 59):
            junto += b[o:o + n]
        if t == 0:
            break
        o += n
    if len(junto) > 700:
        soltos("codigo_swf", bytes(junto))


def do_wasm(b, soltos):
    if b[:4] != b"\0asm":
        return
    o = 8
    while o < len(b):
        t, o = b[o], o + 1
        n = d = 0
        while True:
            c = b[o]
            o += 1
            n |= (c & 127) << d
            d += 7
            if c < 128:
                break
        if t == 10 and n > 2000:
            soltos("codigo_wasm", b[o:o + n])
        o += n


def do_glb(b, soltos):
    if b[:4] != b"glTF":
        return
    tj = struct.unpack_from("<I", b, 12)[0]
    try:
        g = json.loads(b[20:20 + tj])
    except ValueError:
        return
    dados = b[28 + tj:]
    fl, it = bytearray(), bytearray()
    for a in g.get("accessors", []):
        v = g.get("bufferViews", [])[a["bufferView"]] if "bufferView" in a else None
        if v:
            o = v.get("byteOffset", 0)
            pe = dados[o:o + v["byteLength"]]
            if a["componentType"] == 5126:
                fl += pe
            elif a["componentType"] in (5123, 5125) and a["type"] == "SCALAR":
                it += pe
    if len(fl) > 1500:
        soltos("malha", bytes(fl))
    if len(it) > 1500:
        soltos("tabela", bytes(it))


def do_obj(b, soltos):
    """Vértices de um .obj em float32, como um modelo guarda na memória."""
    v = re.findall(rb"^v[nt]? +([-\d.eE+]+) +([-\d.eE+]+)(?: +([-\d.eE+]+))?", b[:4 << 20], re.M)
    f = [float(x) for t in v for x in t if x]
    if len(f) > 600:
        soltos("malha", struct.pack(f"<{len(f)}f", *(max(-1e30, min(1e30, x)) for x in f)))
    i = [int(x) for x in re.findall(rb"[ /](\d+)", b"\n".join(re.findall(rb"^f .*$", b[:4 << 20], re.M)))]
    if len(i) > 900 and max(i) < 65536:
        soltos("tabela", struct.pack(f"<{len(i)}H", *i))


def malha_gerada(r):
    """Vértices de uma superfície (esfera, toro, relevo) como um jogo guarda: posição, normal e textura."""
    n, g = r.randrange(12, 60), np.random.default_rng(r.randrange(1 << 30))
    u, v = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    k = r.randrange(3)
    if k == 0:
        nor = np.stack([np.cos(6.283 * u) * np.sin(3.1416 * v), np.cos(3.1416 * v), np.sin(6.283 * u) * np.sin(3.1416 * v)], -1)
        pos = nor * (1 + 0.1 * g.normal(size=(n, n, 1)))
    elif k == 1:
        c, s = np.cos(6.283 * u), np.sin(6.283 * u)
        nor = np.stack([c * np.cos(6.283 * v), np.sin(6.283 * v), s * np.cos(6.283 * v)], -1)
        pos = np.stack([c, 0 * c, s], -1) + 0.3 * nor
    else:
        h = sum(np.sin(g.uniform(1, 9) * u + g.uniform(1, 9) * v + g.uniform(0, 6)) for _ in range(5))
        pos, nor = np.stack([u * 100, h * 4, v * 100], -1), np.stack([-np.gradient(h, axis=1), np.ones_like(h), -np.gradient(h, axis=0)], -1)
        nor /= np.linalg.norm(nor, axis=-1, keepdims=True)
    pos = pos * 10 ** r.uniform(-2, 3) + g.normal(size=3) * 10 ** r.uniform(-2, 2)
    partes = [pos, nor, np.stack([u, v], -1)][: r.choice((1, 2, 3, 3))]
    return np.concatenate(partes, -1).astype("<f4").tobytes()


def do_ttf(b, soltos):
    if b[:4] not in (b"\0\1\0\0", b"OTTO", b"true"):
        return
    for i in range(struct.unpack_from(">H", b, 4)[0]):
        t, _, o, n = struct.unpack_from(">4sIII", b, 12 + i * 16)
        if t in (b"glyf", b"CFF ") and n > 3000:
            soltos("fonte", b[o:o + n])


# ─── dados de jogo ──────────────────────────────────────────────────────────


def pixels(p, lado=512):
    try:
        im = Image.open(p)
        if im.size[0] < 48 or im.size[1] < 48:
            return None
        im = im.convert("RGBA")
        im.thumbnail((lado, lado))
        return np.asarray(im)[: im.size[1] & ~3, : im.size[0] & ~3]
    except Exception:
        return None


def crua(a, r):
    k = r.randrange(7)
    if k == 0:
        return a.tobytes()
    if k == 1:
        return a[:, :, [2, 1, 0, 3]].tobytes()
    if k == 2:
        return a[:, :, :3].tobytes()
    if k == 3:
        return a[:, :, 2::-1].tobytes()
    if k == 4:
        return a[:, :, :3].mean(axis=2).astype(np.uint8).tobytes()
    v = a.astype(np.uint16)
    if k == 5:
        return ((v[:, :, 0] >> 3) << 11 | (v[:, :, 1] >> 2) << 5 | v[:, :, 2] >> 3).astype("<u2").tobytes()
    return ((v[:, :, 0] >> 4) << 12 | (v[:, :, 1] >> 4) << 8 | (v[:, :, 2] >> 4) << 4 | v[:, :, 3] >> 4).astype("<u2").tobytes()


def blocos(a):
    h, w = a.shape[:2]
    return a.reshape(h // 4, 4, w // 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4).astype(np.int32)


def bc1(a):
    b = blocos(a)[:, :, :3]
    lum = b @ np.array([3, 6, 1])
    i = np.arange(len(b))
    e = np.stack([b[i, lum.argmax(1)], b[i, lum.argmin(1)]], 1)
    c = ((e[:, :, 0] >> 3) << 11 | (e[:, :, 1] >> 2) << 5 | e[:, :, 2] >> 3)
    c = np.stack([np.maximum(c[:, 0], c[:, 1]), np.minimum(c[:, 0], c[:, 1])], 1)
    rgb = np.stack([(c >> 11) << 3, (c >> 5 & 63) << 2, (c & 31) << 3], -1)
    pal = np.stack([rgb[:, 0], rgb[:, 1], (2 * rgb[:, 0] + rgb[:, 1]) // 3, (rgb[:, 0] + 2 * rgb[:, 1]) // 3], 1)
    idx = ((b[:, :, None] - pal[:, None]) ** 2).sum(-1).argmin(-1)
    bits = (idx << (2 * np.arange(16))).sum(1)
    s = np.zeros(len(b), dtype=[("c", "<u2", 2), ("i", "<u4")])
    s["c"], s["i"] = c, bits
    return s


def bc3(a):
    al = blocos(a)[:, :, 3]
    mx, mn = al.max(1), al.min(1)
    pal = np.stack([mx, mn] + [((7 - k) * mx + k * mn) // 7 for k in range(1, 7)], 1)
    idx = np.abs(al[:, :, None] - pal[:, None]).argmin(-1).astype(np.uint64)
    bits = (idx << (3 * np.arange(16, dtype=np.uint64))).sum(1)
    s = np.zeros(len(al), dtype=[("a", "u1", 2), ("i", "u1", 6), ("c", bc1(a).dtype)])
    s["a"] = np.stack([mx, mn], 1)
    s["i"] = np.stack([(bits >> np.uint64(8 * k) & np.uint64(255)).astype(np.uint8) for k in range(6)], 1)
    s["c"] = bc1(a)
    return s.tobytes()


def etc1(a):
    b = blocos(a)[:, :, :3].reshape(-1, 4, 4, 3).transpose(0, 2, 1, 3)  # colunas primeiro
    mods = np.array([[2, 8], [5, 17], [9, 29], [13, 42], [18, 60], [24, 80], [33, 106], [47, 183]])
    metades = [b[:, :2].reshape(-1, 8, 3), b[:, 2:].reshape(-1, 8, 3)]
    cor, tab, msb, lsb = [], [], [], []
    for m in metades:
        q = (m.mean(1) / 17).round().astype(np.int32)
        base = q * 17
        dif = (m - base[:, None]).mean(-1)
        t = np.abs(np.abs(dif).max(1)[:, None] - mods[:, 1]).argmin(1)
        ops = np.stack([mods[t, 0], mods[t, 1], -mods[t, 0], -mods[t, 1]], 1)
        i = np.abs(dif[:, :, None] - ops[:, None]).argmin(-1)
        cor.append(q)
        tab.append(t)
        msb.append(i >> 1)
        lsb.append(i & 1)
    s = np.zeros((len(b), 8), np.uint8)
    for k in range(3):
        s[:, k] = cor[0][:, k] << 4 | cor[1][:, k]
    s[:, 3] = tab[0] << 5 | tab[1] << 2
    for o, v in ((4, msb), (6, lsb)):
        x = np.concatenate(v, 1)
        s[:, o] = (x[:, 8:] << np.arange(8)).sum(1)
        s[:, o + 1] = (x[:, :8] << np.arange(8)).sum(1)
    return s.tobytes()


def som(p, r):
    """PCM de um arquivo de áudio: 16 bits (mono ou estéreo) ou 8 bits."""
    oito = r.random() < 0.4
    args = ["ffmpeg", "-v", "error", "-nostdin", "-t", "40", "-i", p, "-f", "u8" if oito else "s16le",
            "-ac", str(r.choice((1, 2))), "-ar", str(r.choice((8000, 11025, 22050, 44100))), "-"]
    try:
        d = subprocess.run(args, capture_output=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None, b""
    a = np.frombuffer(d[:len(d) & ~1], np.uint8 if oito else "<i2").astype(np.int32) - (128 if oito else 0)
    if len(a) < 4000 or np.abs(a).mean() < (3 if oito else 200):
        return None, b""  # quase silêncio não ensina nada
    k = np.abs(a).reshape(-1)[: len(a) // 1000 * 1000].reshape(-1, 1000).mean(1)
    forte = np.repeat(k > (2 if oito else 120), 1000)
    d = (np.frombuffer(d, np.uint8 if oito else "<i2")[: len(forte)][forte]).tobytes()
    return ("pcm8" if oito else "pcm16"), d


# ─── o que se gera a partir de arquivos reais ───────────────────────────────


def em_protobuf(v, fundo=0):
    def varint(n):
        s = bytearray()
        while True:
            s.append(n & 127 | (128 if n > 127 else 0))
            n >>= 7
            if not n:
                return bytes(s)

    s = bytearray()
    itens = v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else [(0, v)]
    for i, (k, x) in enumerate(itens):
        campo = 1 if isinstance(v, list) else i % 40 + 1
        for y in x if isinstance(x, list) and x and fundo < 6 else [x]:
            if isinstance(y, bool) or y is None:
                s += varint(campo << 3) + varint(int(bool(y)))
            elif isinstance(y, int):
                s += varint(campo << 3) + varint(y & (1 << 64) - 1)
            elif isinstance(y, float):
                s += varint(campo << 3 | 5) + struct.pack("<f", max(-3e38, min(3e38, y)))
            else:
                d = y.encode("utf-8", "replace") if isinstance(y, str) else em_protobuf(y, fundo + 1) if fundo < 8 else b""
                s += varint(campo << 3 | 2) + varint(len(d)) + d
    return bytes(s)


def em_sqlite(textos, r):
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, "a.db")
        c = sqlite3.connect(p)
        n = r.randrange(2, 6)
        cols = [r.choice(("nome", "valor", "texto", "data", "tipo", "url", "score", "dados")) + str(i) for i in range(n)]
        c.execute(f"CREATE TABLE {r.choice(('itens', 'players', 'log', 'save', 'cache'))} (id INTEGER PRIMARY KEY, {', '.join(cols)})")
        tab = c.execute("SELECT name FROM sqlite_master").fetchone()[0]
        for i, linha in enumerate(textos):
            vals = [r.choice((linha[:r.randrange(4, 80)], r.randrange(1 << r.randrange(4, 40)), r.random() * 1000, None, linha[-20:]))
                    for _ in cols]
            c.execute(f"INSERT INTO {tab} VALUES (?{', ?' * n})", [i, *vals])
        if r.random() < 0.5:
            c.execute(f"CREATE INDEX ix ON {tab} ({cols[0]})")
        c.commit()
        c.close()
        return ler(p)


def comprimir(d, r):
    k = r.randrange(8)
    if k == 0:
        return zlib.compress(d, r.choice((1, 6, 9)))
    if k == 1:
        o = zlib.compressobj(r.choice((1, 6, 9)), zlib.DEFLATED, -15)
        return o.compress(d) + o.flush()
    if k == 2:
        return bz2.compress(d)
    if k == 3:
        return lzma.compress(d, preset=1)
    if k == 4:
        return lzma.compress(d, format=lzma.FORMAT_ALONE, preset=1)
    if k == 5:
        return subprocess.run(["zstd", "-q", "-c", f"-{r.choice((1, 3, 12))}"], input=d, capture_output=True).stdout
    try:
        import lz4.block
        return lz4.block.compress(d, store_size=False, mode="high_compression" if k == 6 else "default")
    except ImportError:
        return zlib.compress(d, 5)


def vazio(r):
    t = r.choice((1024, 4096, 8192))
    base = r.choice((b"\0", b"\0", b"\xff", bytes([r.randrange(256)]), r.randbytes(2), r.randbytes(4), b"\0\0\0\1", b"\xcc", b"\0\0\x80\x3f"))
    d = bytearray((base * (t // len(base) + 1))[:t])
    for _ in range(int(t * r.choice((0, 0, 0.002, 0.01, 0.02)))):
        d[r.randrange(t)] = r.randrange(256)
    return bytes(d)


def embaralhado(d, r):
    ch = r.randbytes(r.choice((1, 1, 1, 2, 4, 4, 8, 16, 16, 32)))
    if not any(ch):
        ch = b"\x5a"
    n = len(d)
    return (np.frombuffer(d, np.uint8) ^ np.frombuffer((ch * (n // len(ch) + 1))[:n], np.uint8)).tobytes()


def som_wav(b):
    with wave.open(io.BytesIO(b)) as w:
        return w.getsampwidth(), w.readframes(w.getnframes())


# ─── tudo junto ─────────────────────────────────────────────────────────────


def grupo_de(p, raizes):
    """O projeto de onde o arquivo veio: a avaliação separa por projeto."""
    for raiz in raizes:
        if p.startswith(raiz.rstrip("/") + "/"):
            partes = p[len(raiz.rstrip("/")) + 1:].split("/")
            if "node_modules" in partes:
                i = len(partes) - 1 - partes[::-1].index("node_modules")
                return "npm:" + "/".join(partes[i + 1:i + (3 if partes[i + 1].startswith("@") else 2)])
            return f"{os.path.basename(raiz)}:{partes[0]}" if raiz.count("/") <= 2 else f"{raiz}:{'/'.join(partes[:2])}"
    return p


def binarios(lista, raizes, quota, semente, parte, partes):
    """Gera (classe, origem, bytes) dos arquivos com formato conhecido."""
    r = random.Random(f"{semente}-{parte}")
    conta = collections.Counter()
    por_origem = collections.Counter()
    saida = []

    def soltar(classe, d, origem, vezes=1):
        # No máximo 12 pedaços por origem: um arquivo enorme não domina a classe.
        for _ in range(vezes):
            if conta[classe] < quota and por_origem[classe, origem] < 12:
                p = pedaco(r, d)
                if len(p) >= 512 and (classe in ("vazio", "tabela") or len(set(p)) > 12):
                    saida.append((classe, origem, p))
                    conta[classe] += 1
                    por_origem[classe, origem] += 1

    def meus(ext, n):
        fs = lista.get(ext, [])
        fs = [f for i, f in enumerate(fs) if i % partes == parte]
        r.shuffle(fs)
        return fs[:n]

    maquina = ("codigo_arm64", "codigo_arm32", "codigo_x64", "codigo_x86")
    for ext, func, classes in (
            ("so", do_elf, maquina), ("o", do_elf, maquina), ("", do_elf, maquina), ("a", do_ar, maquina), ("lib", do_ar, maquina),
            ("dll", do_pe, ("codigo_net", "codigo_x86", "codigo_x64")), ("exe", do_pe, maquina), ("pyd", do_pe, maquina), ("dex", do_dex, ("codigo_dex",)),
            ("swf", do_swf, ("codigo_swf",)), ("wasm", do_wasm, ("codigo_wasm",)), ("glb", do_glb, ("malha",)), ("obj", do_obj, ("malha",)),
            ("ttf", do_ttf, ("fonte",)), ("otf", do_ttf, ("fonte",))):
        for p in meus(ext, 900 if ext not in ("", "o") else 500):
            if all(conta[c] >= quota for c in classes):
                break
            b = ler(p, 40 << 20)
            if not b:
                continue
            nome = os.path.basename(p)
            nome = re.sub(r"[\d.]+$|\.so.*|\.dll$", "", nome) if func in (do_elf, do_pe) else f"{grupo_de(p, raizes)}/{nome}"
            try:
                func(b, lambda c, d, _n=nome: soltar(c, d, _n, 12 if c in ("codigo_wasm", "malha", "codigo_arm32", "codigo_x86", "codigo_swf", "codigo_dex") else 3))
            except (struct.error, IndexError, KeyError, ValueError):
                pass
    for ext in ("apk", "jar", "aab"):
        for p in meus(ext, 60):
            if os.path.getsize(p) < 80 << 20 and any(conta[c] < quota for c in ("codigo_dex", "xml_android", "codigo_java", "codigo_arm32")):
                try:
                    do_apk(p, lambda c, d, o: soltar(c, d, o, 10 if c in ("codigo_dex", "codigo_arm32", "codigo_x86") else 2), r)
                except (struct.error, IndexError, KeyError, ValueError):
                    pass
    for p in meus("pyc", 500):
        if conta["codigo_pyc"] >= quota:
            break
        b = ler(p)
        if len(b) > 2500:
            soltar("codigo_pyc", b[16:], os.path.basename(p).split(".")[0], 2)
    for p in meus("class", 600):
        if conta["codigo_java"] >= quota:
            break
        b = ler(p)
        if len(b) > 1200:
            soltar("codigo_java", b[10:], os.path.basename(p), 1)
    for p in meus("mo", 60):
        soltar("textos", ler(p)[-20000:], os.path.basename(p), 3)
    for p in meus("astc", 120):
        soltar("textura", ler(p)[16:], p, 1)
    for p in meus("pb", 50) + meus("tflite", 5):
        soltar("protobuf", ler(p), p, 4)

    imagens = meus("png", 700) + meus("jpg", 200) + meus("bmp", 200) + meus("webp", 150) + meus("jpeg", 50)
    r.shuffle(imagens)
    for p in imagens[:700]:
        a = pixels(p)
        if a is None or a[:, :, :3].std() < 6:
            continue
        g = f"{grupo_de(p, raizes)}/{os.path.basename(p)}"
        soltar("imagem_crua", crua(a, r), g, 1)
        soltar("textura", r.choice((lambda x: bc1(x).tobytes(), bc3, etc1, etc1))(a), g, 1)
        if conta["imagem_crua"] >= quota and conta["textura"] >= quota:
            break
    audios = meus("wav", 60) + meus("mp3", 120) + meus("ogg", 120) + meus("aac", 30) + meus("flac", 30)
    r.shuffle(audios)
    for p in audios:
        if conta["pcm16"] >= quota and conta["pcm8"] >= quota:
            break
        c, d = som(p, r)
        if c:
            soltar(c, d, f"{grupo_de(p, raizes)}/{os.path.basename(p)}", 10)

    # O que se gera a partir de arquivos reais.
    fontes = [p for e in ("js", "json", "xml", "cs", "dll", "so", "bmp", "txt", "html", "cpp", "ttf", "exe", "csv", "py", "lua") for p in meus(e, 90)]
    r.shuffle(fontes)
    for p in fontes:
        if conta["denso"] >= quota // 3 and conta["xor"] >= quota and conta["base64"] >= quota:
            break
        b = ler(p, 4 << 20)[:600000]
        if len(b) < 3000:
            continue
        g = f"{grupo_de(p, raizes)}/{os.path.basename(p)}"
        if conta["denso"] < quota // 3:
            c = comprimir(b, r)
            if len(c) > 1400:
                soltar("denso", c[64:], g, 1)
        soltar("xor", embaralhado(pedaco(r, b), r), g, 1)
        soltar("base64", base64.encodebytes(b[:30000]) if r.random() < 0.5 else base64.b64encode(b[:30000]), g, 1)
    for e, corte in (("png", 200), ("jpg", 800), ("ogg", 5000), ("mp3", 4000), ("webp", 100), ("gz", 200), ("woff2", 200), ("mp4", 4000), ("zip", 200)):
        for p in meus(e, 60):
            b = ler(p, 8 << 20)
            if len(b) > corte + 2000:
                soltar("denso", b[corte:-64], f"{grupo_de(p, raizes)}/{os.path.basename(p)}", 1)
    for i in range(quota):
        if i % 4 == 0:
            soltar("denso", r.randbytes(8192), f"aleatorio{i // 16}", 1)
        soltar("vazio", vazio(r), f"vazio{i // 4}", 1)
        if i % 2:
            soltar("malha", malha_gerada(r), f"superficie{i // 8}", 1)
    for p in meus("json", 400):
        if conta["protobuf"] >= quota:
            break
        try:
            v = json.loads(ler(p, 2 << 20))
        except (ValueError, UnicodeDecodeError, RecursionError):
            continue
        soltar("protobuf", em_protobuf(v), f"{grupo_de(p, raizes)}/{os.path.basename(p)}", 1)
    for p in meus("txt", 150) + meus("md", 150) + meus("js", 100):
        ls = [x for x in ler(p).decode("utf-8", "replace").split("\n") if len(x) > 8]
        if len(ls) > 60:
            soltar("banco", em_sqlite(ls[:800], r)[100:], f"{grupo_de(p, raizes)}/{os.path.basename(p)}", 2)
        if conta["banco"] >= quota:
            break
    for i in range(quota // 3):
        n, v, t = r.randrange(300, 2000), r.randrange(100000), []
        passo = r.choice((1, 4, 12, 40, 300, 5000))
        for _ in range(n):
            v += r.randrange(passo * 2 + 1)
            t.append(v & 0xFFFFFFFF)
        soltar("tabela", struct.pack(f"<{n}I", *t), f"deslocamentos{i // 4}", 1)
    # E os textos, por língua.
    por_classe = collections.defaultdict(list)
    for e, c in DE_EXT.items():
        por_classe[c] += meus(e, 100000)
    for c, fs in por_classe.items():
        grupos = collections.defaultdict(list)
        for p in fs:
            grupos[grupo_de(p, raizes)].append(p)
        for v in grupos.values():
            r.shuffle(v)
        # Um arquivo de cada projeto por vez: projeto grande não domina.
        vez = 0
        while conta[c] < quota and any(grupos.values()):
            for g in sorted(grupos):
                if grupos[g] and conta[c] < quota:
                    p = grupos[g].pop()
                    b = ler(p, 8 << 20)
                    for _ in range(min(8, 1 + quota // (3 * len(fs)))) if len(b) > 200 and b"\0" not in b[:2000] else ():
                        t = b[:r.choice((400, 800, 2000, 8192, 8192, 8192))] if r.random() < 0.4 else pedaco(r, b)
                        if len(t) >= 180:
                            saida.append((c, f"{g}/{os.path.basename(p)}", t))
                            conta[c] += 1
            vez += 1
    return saida
