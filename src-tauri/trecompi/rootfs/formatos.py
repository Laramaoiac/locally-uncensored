"""Formatos que o motor lê sozinho, sem ferramenta da bancada.

Pacotes do Godot (.pck) e do Ren'Py (.rpa), SWF, PyInstaller, assemblies.blob
do .NET Android, scripts cifrados do Cocos2d-x (XXTEA), .asar do Electron,
imagens e sons do RPG Maker MV/MZ, ícone de um .exe, e o garimpo: achar
arquivos conhecidos dentro de um arquivo desconhecido.
"""

import array
import base64
import bz2
import hashlib
import io
import json
import lzma
import mmap
import os
import pickle
import re
import shutil
import struct
import sys
import urllib.request
import zlib


HERMES_MAGIC = struct.pack("<Q", 0x1F1903C103BC1FC6)


class Erro(Exception):
    pass


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def sem_rede():
    return bool(os.environ.get("MOTOR_SEM_REDE"))


def pedir(url, **cabecalhos):
    """Abre URL. É por aqui que o motor usa a internet; o resto são os comandos marcados com rede."""
    if sem_rede():
        raise OSError("este trabalho é sem internet")
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "motor-trecompi", **cabecalhos}), timeout=60)


def seguro(base, nome):
    """O caminho de NOME dentro de BASE, ou Erro se ele sairia de lá."""
    partes = [p for p in nome.replace("\\", "/").split("/") if p not in ("", ".")]
    if not partes or any(p == ".." for p in partes) or ":" in partes[0] or "\0" in nome:
        raise Erro(f"caminho recusado: {nome!r}")
    alvo = os.path.join(base, *partes)
    b = os.path.realpath(base)
    if not os.path.realpath(alvo).startswith(b + os.sep):
        raise Erro(f"caminho recusado: {nome!r}")
    return alvo


# ─── Godot (.pck) ───────────────────────────────────────────────────────────


class Pck:
    """Um .pck do Godot 3 ou 4, solto ou no fim do executável do jogo."""

    def __init__(self, caminho):
        self.caminho = caminho
        tam = os.path.getsize(caminho)
        with open(caminho, "rb") as f:
            ini = 0
            if f.read(4) != b"GDPC":
                f.seek(max(0, tam - 12))
                fim = f.read(12)
                if len(fim) < 12 or fim[8:] != b"GDPC" or u64(fim, 0) > tam - 12:
                    raise Erro("não é um pacote Godot")
                ini = tam - 12 - u64(fim, 0)
                f.seek(ini)
                if f.read(4) != b"GDPC":
                    raise Erro("o .pck embutido está danificado")
            self.formato, a, b, c = struct.unpack("<4I", f.read(16))
            if not 0 < self.formato <= 4:
                raise Erro(f"pacote Godot de formato {self.formato}, que o motor não conhece")
            self.motor = (a, b, c)
            flags, base = struct.unpack("<IQ", f.read(12)) if self.formato >= 2 else (0, 0)
            if self.formato >= 3 or flags & 2:
                base += ini
            if self.formato >= 3:
                f.seek(ini + u64(f.read(8), 0))
            else:
                f.seek(64, 1)
            self.cifrado = bool(flags & 1)
            self.ini, self.fim, self.flags, self.com_res, self.somou = ini, tam - 12 if ini else tam, flags, False, False
            self.arquivos = {}
            if self.cifrado:
                return
            n = u32(f.read(4), 0)
            if n > 5_000_000:
                raise Erro("índice do .pck inválido")
            for _ in range(n):
                t = u32(f.read(4), 0)
                if t > 65536:
                    raise Erro("índice do .pck inválido")
                nome = f.read(t).split(b"\0")[0].decode("utf-8", "replace")
                off, tm = struct.unpack("<QQ", f.read(16))
                md5 = f.read(16)
                fl = u32(f.read(4), 0) if self.formato >= 2 else 0
                if fl & 2:
                    continue
                self.com_res = self.com_res or nome.startswith("res://")
                self.arquivos[nome.removeprefix("res://").lstrip("/")] = [
                    base + off + (ini if self.formato == 1 else 0), tm, md5, fl]
            self._conferir_base(f, ini)

    def _conferir_base(self, f, ini):
        """O formato 2 não diz se os endereços contam do começo do .pck: o md5 decide."""
        if self.formato != 2 or not ini:
            return
        for off, tm, md5, fl in self.arquivos.values():
            if 0 < tm < 1 << 20 and not fl & 1 and md5 != b"\0" * 16:
                f.seek(off)
                if hashlib.md5(f.read(tm)).digest() != md5:
                    for v in self.arquivos.values():
                        v[0] += ini
                    self.somou = True
                return

    def ler(self, nome):
        off, tm, _, fl = self.arquivos[nome]
        if fl & 1:
            raise Erro(f"{nome} está cifrado")
        with open(self.caminho, "rb") as f:
            f.seek(off)
            return f.read(tm)

    def algum_cifrado(self):
        return self.cifrado or any(v[3] & 1 for v in self.arquivos.values())

    def projeto(self):
        """As opções de project.binary que interessam: {chave: valor}."""
        if "project.binary" not in self.arquivos:
            return {}
        b = self.ler("project.binary")
        if b[:4] != b"ECFG":
            return {}
        r, o = {}, 8
        for _ in range(u32(b, 4)):
            t = u32(b, o)
            chave = b[o + 4:o + 4 + t].decode("utf-8", "replace")
            o += 4 + t
            t = u32(b, o)
            v = b[o + 4:o + 4 + t]
            o += 4 + t
            tipo = u32(v, 0)
            if tipo & 0xFF == 4:
                r[chave] = v[8:8 + u32(v, 4)].decode("utf-8", "replace")
            elif tipo & 0xFF == 2:
                r[chave] = u64(v, 4) if tipo & 0x10000 else u32(v, 4)
            elif tipo & 0xFF == 1:
                r[chave] = bool(u32(v, 4))
        return r


# ─── Ren'Py (.rpa) ──────────────────────────────────────────────────────────


def _bytes_latin1(texto, codificacao="latin-1"):
    if isinstance(texto, str) and codificacao in ("latin1", "latin-1"):
        return texto.encode("latin-1")
    raise pickle.UnpicklingError("_codecs.encode só com texto em latin-1")


def _bytes_simples(*args):
    if not args:
        return b""
    if len(args) == 1 and isinstance(args[0], (bytes, bytearray)):
        return bytes(args[0])
    raise pickle.UnpicklingError("bytes() só sem argumentos ou com bytes")


class _SemClasses(pickle.Unpickler):
    """O índice de um .rpa é um pickle: aqui ele só pode ter dados, nunca objetos.

    O Python 3 grava bytes no protocolo 2 como _codecs.encode(texto, "latin1")
    ou bytes(): só esses dois, em versões que não fazem mais nada.
    """

    def find_class(self, modulo, nome):
        if (modulo, nome) == ("_codecs", "encode"):
            return _bytes_latin1
        if (modulo, nome) in (("builtins", "bytes"), ("__builtin__", "bytes")):
            return _bytes_simples
        raise pickle.UnpicklingError(f"o índice pede {modulo}.{nome}: recusado")


def _texto_rpa(n):
    if isinstance(n, bytes):
        return n.decode("utf-8", "replace")
    try:
        return n.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return n


def indice_rpa(arq):
    """{nome: [(começo, tamanho, bytes que vêm antes)]} de um .rpa."""
    with open(arq, "rb") as f:
        partes = f.readline(512).split()
        versao = partes[0].decode("ascii", "replace") if partes else ""
        if versao not in ("RPA-2.0", "RPA-3.0", "RPA-3.2") or len(partes) < 2:
            raise Erro(f"{os.path.basename(arq)}: formato {versao or '?'} que o motor não conhece")
        offset = int(partes[1], 16)
        chave = 0
        for sub in partes[3:] if versao == "RPA-3.2" else partes[2:] if versao == "RPA-3.0" else []:
            chave ^= int(sub, 16)
        f.seek(offset)
        d = zlib.decompressobj()
        indice = _SemClasses(io.BytesIO(d.decompress(f.read(), 512 << 20)), encoding="latin-1").load()
    if not isinstance(indice, dict):
        raise Erro("índice do .rpa inválido")
    return {_texto_rpa(nome): [(int(p[0]) ^ chave, int(p[1]) ^ chave, p[2].encode("latin-1") if len(p) > 2 and isinstance(p[2], str) else p[2] if len(p) > 2 else b"") for p in pedacos]
            for nome, pedacos in indice.items()}


def ler_rpa(arq, pedacos):
    """O arquivo de dentro do .rpa que está nestes PEDACOS do índice."""
    with open(arq, "rb") as f:
        r = []
        for off, tam, prefixo in pedacos:
            f.seek(off)
            r += [prefixo, f.read(tam - len(prefixo))]
        return b"".join(r)


def extrair_rpa(arq, pasta):
    indice = indice_rpa(arq)
    with open(arq, "rb") as f:
        for nome, pedacos in indice.items():
            dest = seguro(pasta, nome)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as out:
                for off, tam, prefixo in pedacos:
                    out.write(prefixo)
                    f.seek(off)
                    _copiar(f, out, tam - len(prefixo), nome)
    return len(indice)


def _copiar(f, out, n, nome):
    while n > 0:
        bloco = f.read(min(n, 1 << 20))
        if not bloco:
            raise Erro(f"{nome}: arquivo truncado")
        out.write(bloco)
        n -= len(bloco)


# ─── GPAK (Mewgenics) ───────────────────────────────────────────────────────

GPAK_MAX = 500000


def indice_gpak(f):
    """[(nome, tamanho)]: a quantidade, o nome e o tamanho de cada arquivo; os dados vêm em seguida, na mesma ordem."""
    def ler(n):
        b = f.read(n)
        if len(b) != n:
            raise Erro("índice do .gpak truncado")
        return b
    n = u32(ler(4), 0)
    if not 0 < n <= GPAK_MAX:
        raise Erro(f"índice do .gpak inválido ({n} arquivos)")
    itens = []
    for _ in range(n):
        nome = ler(u16(ler(2), 0)).decode("utf-8", "replace").replace("\\", "/")
        itens.append((nome, u32(ler(4), 0)))
    if f.tell() + sum(t for _, t in itens) > os.fstat(f.fileno()).st_size:
        raise Erro("o .gpak está cortado: faltam dados no fim")
    return itens


def extrair_gpak(arq, pasta):
    with open(arq, "rb") as f:
        itens = indice_gpak(f)
        falta = sum(t for _, t in itens) - shutil.disk_usage(pasta).free
        if falta > 0:
            raise Erro(f"faltam {falta / 1e9:.1f} GB livres para abrir os recursos")
        for nome, tam in itens:
            dest = seguro(pasta, nome)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as out:
                _copiar(f, out, tam, nome)
    return len(itens)


# ─── SWF ────────────────────────────────────────────────────────────────────


SINGULAR = {"imagens": "imagem", "sons": "som", "binarios": "binario", "actionscript": "abc"}


def corpo_swf(dados):
    sig = dados[:3]
    if sig == b"FWS":
        return dados[8:]
    if sig == b"CWS":
        return zlib.decompressobj().decompress(dados[8:], 1 << 30)
    if sig == b"ZWS":
        props = dados[12:17]
        lc, resto = props[0] % 9, props[0] // 9
        lp, pb = resto % 5, resto // 5
        filtro = {"id": lzma.FILTER_LZMA1, "dict_size": u32(props, 1), "lc": lc, "lp": lp, "pb": pb}
        d = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[filtro])
        return d.decompress(dados[17:], u32(dados, 4) - 8)
    raise Erro("não é SWF")


def recursos_swf(arq, pasta):
    with open(arq, "rb") as f:
        dados = f.read()
    corpo = corpo_swf(dados)
    nbits = corpo[0] >> 3
    rect = (5 + 4 * nbits + 7) // 8
    fps = u16(corpo, rect) / 256
    quadros = u16(corpo, rect + 2)
    o = rect + 4
    nomes, achados, contagem = {}, [], {}
    while o + 2 <= len(corpo):
        cl = u16(corpo, o)
        o += 2
        cod, tam = cl >> 6, cl & 0x3F
        if tam == 0x3F:
            tam = u32(corpo, o)
            o += 4
        t = corpo[o:o + tam]
        o += tam
        contagem[cod] = contagem.get(cod, 0) + 1
        if cod == 0:
            break
        if cod == 76:  # SymbolClass
            n, p = u16(t, 0), 2
            for _ in range(n):
                cid = u16(t, p)
                fim = t.index(b"\0", p + 2)
                nomes[cid] = t[p + 2:fim].decode("utf-8", "replace")
                p = fim + 1
        elif cod in (21, 35, 90) and len(t) > 6:
            cid = u16(t, 0)
            img = t[2:] if cod == 21 else t[6:6 + u32(t, 2)] if cod == 35 else t[8:8 + u32(t, 2)]
            if img[:4] == b"\xff\xd9\xff\xd8":
                img = img[4:]
            ext = ".png" if img[:4] == b"\x89PNG" else ".gif" if img[:3] == b"GIF" else ".jpg"
            achados.append(("imagens", cid, ext, img))
        elif cod == 14 and len(t) > 9 and t[2] >> 4 == 2:  # DefineSound em MP3
            achados.append(("sons", u16(t, 0), ".mp3", t[9:]))
        elif cod == 87 and len(t) > 6:  # DefineBinaryData
            achados.append(("binarios", u16(t, 0), ".bin", t[6:]))
        elif cod in (72, 82):  # DoABC
            if cod == 82:
                fim = t.index(b"\0", 4)
                nome, abc = t[4:fim].decode("utf-8", "replace").removesuffix(".abc") or "abc", t[fim + 1:]
            else:
                nome, abc = "abc", t
            achados.append(("actionscript", len(achados), ".abc", abc, nome))
    gravados = 0
    for item in achados:
        sub, cid, ext, conteudo = item[:4]
        base = item[4] if len(item) > 4 else nomes.get(cid, f"{SINGULAR[sub]}-{cid}")
        base = "".join(c if c.isalnum() or c in "._-" else "_" for c in base)[:120] or str(cid)
        dest = seguro(pasta, f"{sub}/{base}{ext}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.exists(dest):
            dest = dest[:-len(ext)] + f"-{cid}{ext}"
        with open(dest, "wb") as out:
            out.write(conteudo)
        gravados += 1
    with open(os.path.join(pasta, "info.txt"), "w") as out:
        out.write(f"SWF versão {dados[3]}, {quadros} quadros a {fps:g} fps, {len(corpo)} bytes descomprimidos\n")
        out.write(f"{contagem.get(39, 0)} sprites, {sum(contagem.get(c, 0) for c in (6, 21, 35, 36, 20, 90))} imagens, "
                  f"{contagem.get(14, 0)} sons, {contagem.get(82, 0) + contagem.get(72, 0)} blocos ActionScript 3, "
                  f"{contagem.get(12, 0)} ações AS1/2\n")
        if nomes:
            out.write("\nClasses exportadas:\n" + "".join(f"  {k}: {v}\n" for k, v in sorted(nomes.items())))
    return gravados, quadros


# ─── baixar só um pedaço de um arquivo da internet ──────────────────────────


class NaRede(io.RawIOBase):
    """Um arquivo por HTTP lido por faixas: o zipfile abre um .zip de 1 GB
    baixando só o índice e a entrada pedida."""

    def __init__(self, url, bloco=1 << 20):
        self.url, self.bloco, self.pos, self.cache = url, bloco, 0, {}
        with self._pedir("bytes=0-0") as r:
            faixa = r.headers.get("Content-Range", "")
            if r.status != 206 or "/" not in faixa:
                raise Erro("o servidor não deixa baixar só um pedaço")
            self.tam = int(faixa.rsplit("/", 1)[1])
            self.url = r.geturl()

    def _pedir(self, faixa):
        return pedir(self.url, Range=faixa)

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, o, de=0):
        self.pos = o if de == 0 else self.pos + o if de == 1 else self.tam + o
        return self.pos

    def tell(self):
        return self.pos

    def readinto(self, alvo):
        if self.pos >= self.tam:
            return 0
        i = self.pos // self.bloco
        if i not in self.cache:
            fim = min(self.tam, (i + 1) * self.bloco) - 1
            for tentativa in range(4):
                try:
                    with self._pedir(f"bytes={i * self.bloco}-{fim}") as r:
                        d = r.read()
                    break
                except OSError:
                    if tentativa == 3:
                        raise
            if len(self.cache) > 8:
                self.cache.pop(next(iter(self.cache)))
            self.cache[i] = d
        d = self.cache[i][self.pos - i * self.bloco:][:len(alvo)]
        alvo[:len(d)] = d
        self.pos += len(d)
        return len(d)


# ─── .NET Android: assemblies.blob e lib_*.dll.so ───────────────────────────


def lz4(src, o, tamanho):
    """Descomprime um bloco LZ4 de SRC a partir de O até dar TAMANHO bytes."""
    dst = bytearray()
    while len(dst) < tamanho:
        tok = src[o]
        o += 1
        lit = tok >> 4
        if lit == 15:
            while True:
                b = src[o]
                o += 1
                lit += b
                if b != 255:
                    break
        dst += src[o:o + lit]
        o += lit
        if len(dst) >= tamanho:
            break
        off = src[o] | src[o + 1] << 8
        o += 2
        ml = (tok & 15) + 4
        if ml == 19:
            while True:
                b = src[o]
                o += 1
                ml += b
                if b != 255:
                    break
        ini = len(dst) - off
        if off == 0 or ini < 0 or len(dst) + ml > tamanho:
            raise Erro("LZ4 inválido")
        if off >= ml:
            dst += dst[ini:ini + ml]
        else:
            pedaco = bytes(dst[ini:])
            dst += (pedaco * (ml // off + 1))[:ml]
    if len(dst) != tamanho:
        raise Erro("LZ4 inválido")
    return bytes(dst)


def tamanho_pe(b, o=0):
    """O tamanho de um PE em B[o:], ou 0 se não for um."""
    if b[o:o + 2] != b"MZ" or o + 0x40 > len(b):
        return 0
    e = o + u32(b, o + 0x3C)
    if e + 24 > len(b) or b[e:e + 4] != b"PE\0\0":
        return 0
    n, opt = u16(b, e + 6), u16(b, e + 20)
    fim = 0
    for i in range(n):
        s = e + 24 + opt + 40 * i
        if s + 40 > len(b):
            return 0
        fim = max(fim, u32(b, s + 16) + u32(b, s + 20))
    # Uma assinatura (certificado) fica depois das seções.
    magia = u16(b, e + 24) if opt >= 2 else 0
    d = e + 24 + (96 if magia == 0x10B else 112) + 4 * 8
    if d + 8 <= e + 24 + opt and u32(b, d):
        fim = max(fim, u32(b, d) + u32(b, d + 4))
    return fim if o + fim <= len(b) else 0


def nome_dotnet(b):
    """O nome do módulo .NET (Foo.dll), da tabela Module dos metadados."""
    m = b.find(b"BSJB")
    while 0 <= m:
        try:
            v = u32(b, m + 12)
            o = m + 16 + v
            fluxos, p = {}, o + 4
            for _ in range(u16(b, o + 2)):
                fim = b.index(b"\0", p + 8)
                fluxos[bytes(b[p + 8:fim]).decode("ascii", "replace")] = m + u32(b, p), u32(b, p + 4)
                p += 8 + ((fim - p - 8) // 4 + 1) * 4
            t = fluxos.get("#~") or fluxos["#-"]
            heap = b[t[0] + 6]
            valido = u64(b, t[0] + 8)
            linhas = t[0] + 24 + 4 * bin(valido).count("1")
            i = u32(b, linhas + 2) if heap & 1 else u16(b, linhas + 2)
            s = fluxos["#Strings"][0] + i
            return bytes(b[s:b.index(b"\0", s)]).decode("utf-8", "replace") or None
        except (KeyError, ValueError, struct.error, IndexError):
            m = b.find(b"BSJB", m + 4)
    return None


def dlls_dotnet(b):
    """As DLLs .NET dentro de B (assemblies.blob, libassemblies.*.so, lib_X.dll.so)."""
    b = memoryview(b).tobytes() if not isinstance(b, (bytes, mmap.mmap)) else b
    o, vistos = 0, set()
    marca = re.compile(rb"XALZ|MZ")
    while True:
        m = marca.search(b, o)
        if not m:
            return
        p = m.start()
        o = p + 2
        if m.group() == b"XALZ":
            tam = u32(b, p + 8) if p + 12 <= len(b) else 0
            if not 512 <= tam <= 1 << 28:
                continue
            try:
                dll = lz4(b, p + 12, tam)
            except (Erro, IndexError):
                continue
            o = p + 12
        else:
            tam = tamanho_pe(b, p)
            if not tam:
                continue
            dll = b[p:p + tam]
            o = p + tam
        if dll[:2] != b"MZ" or b"BSJB" not in dll:
            continue
        nome = nome_dotnet(dll)
        if nome and nome not in vistos:
            vistos.add(nome)
            yield re.sub(r"[^\w.\-]", "_", nome), dll


# ─── PyInstaller ────────────────────────────────────────────────────────────

# Número mágico do .pyc de cada Python.
MAGIAS_PY = {(2, 7): 62211, (3, 4): 3310, (3, 5): 3351, (3, 6): 3379, (3, 7): 3394, (3, 8): 3413, (3, 9): 3425,
             (3, 10): 3439, (3, 11): 3495, (3, 12): 3531, (3, 13): 3571, (3, 14): 3627}
# Scripts que o próprio PyInstaller põe em todo programa.
DO_PYINSTALLER = re.compile(r"^(pyiboot|pyimod|pyi_|_pyi)")


def pyinstaller(caminho, por):
    """Extrai um programa do PyInstaller chamando POR(nome, bytes). Devolve o resumo."""
    with open(caminho, "rb") as f:
        tam = os.path.getsize(caminho)
        f.seek(max(0, tam - (1 << 20)))
        cauda = f.read()
        i = cauda.rfind(b"MEI\x0c\x0b\x0a\x0b\x0e")
        if i < 0:
            raise Erro("sem a marca do PyInstaller")
        cookie = cauda[i:i + 88]
        pkg, toc, toc_tam, pyv = struct.unpack(">4i", cookie[8:24])
        novo = len(cookie) == 88 and (b"python" in cookie[24:].lower() or b"libpython" in cookie[24:].lower())
        fim = tam - len(cauda) + i + (88 if novo else 24)
        ini = fim - pkg
        if ini < 0:
            raise Erro("pacote do PyInstaller inválido")
        ver = (pyv // 100, pyv % 100) if pyv >= 100 else (pyv // 10, pyv % 10)
        f.seek(ini + toc)
        t = f.read(toc_tam)
        o, scripts, n, mods, cifrado = 0, [], 0, 0, False
        while o + 18 <= len(t):
            te, off, comp, desc, cp, tipo = struct.unpack_from(">iIIIBc", t, o)
            if te <= 0:
                break
            nome = t[o + 18:o + te].split(b"\0")[0].decode("utf-8", "replace") or f"sem-nome-{n}"
            o += te
            if tipo in (b"d", b"o") or off + comp > pkg:
                continue
            f.seek(ini + off)
            d = f.read(comp)
            if cp:
                d = zlib.decompress(d)
            if tipo == b"s":  # script: um código marshal sem o cabeçalho do .pyc
                if not DO_PYINSTALLER.match(nome):
                    scripts.append(nome + ".pyc")
                por(nome + ".pyc", cab_pyc(ver) + d)
            elif tipo in (b"m", b"M"):
                por("modulos/" + nome.replace(".", "/") + ".pyc", d if d[2:4] == b"\r\n" else cab_pyc(ver) + d)
            elif tipo in (b"z", b"Z") or d[:4] == b"PYZ\0":
                m, c = _pyz(d, ver, por)
                mods += m
                cifrado |= c
            else:
                por("arquivos/" + nome.replace("\\", "/"), d)
            n += 1
    return {"python": ver, "scripts": scripts, "modulos": mods, "arquivos": n, "cifrado": cifrado}


def versao_pyc(magia):
    """(3, 11) pelo número mágico de um .pyc, também das versões de teste."""
    if 62000 < magia <= 62211:
        return (2, 7)
    return next((v for v, m in sorted(MAGIAS_PY.items()) if v[0] == 3 and 3000 < magia <= m), None)


def cab_pyc(ver):
    m = MAGIAS_PY.get(ver)
    if not m:
        raise Erro(f"Python {ver[0]}.{ver[1]} que o motor não conhece")
    return struct.pack("<H", m) + b"\r\n" + b"\0" * (12 if ver >= (3, 7) else 8 if ver >= (3, 3) else 4)


def ler_marshal(d, o):
    """Os dados simples de um marshal do Python 2 ou 3 (listas, textos, números). O marshal.loads do
    Python não serve para arquivo dos outros: um torto derruba o processo, e ele não lê o do Python 2."""
    refs, textos = [], []

    def u32():
        nonlocal o
        o += 4
        return struct.unpack_from("<I", d, o - 4)[0]

    def pedaco(n):
        nonlocal o
        if n > len(d) - o:
            raise ValueError("marshal cortado")
        o += n
        return d[o - n:o]

    def ler():
        nonlocal o
        marca = pedaco(1)[0]
        t, ref = chr(marca & 0x7F), marca & 0x80
        vaga = len(refs)
        if ref:
            refs.append(None)
        if t in "([)<>":
            n = pedaco(1)[0] if t == ")" else u32()
            if n > len(d) - o:
                raise ValueError("marshal cortado")
            v = [ler() for _ in range(n)]
            v = v if t == "[" else tuple(v)
        elif t == "{":
            v = {}
            while d[o:o + 1] != b"0":
                chave = ler()
                v[chave] = ler()
            o += 1
        elif t in "sutaA":
            v = pedaco(u32())
            v = v if t == "s" else v.decode("utf-8", "replace")
            if t == "t":
                textos.append(v)
        elif t in "zZ":
            v = pedaco(pedaco(1)[0]).decode("latin-1")
        elif t == "i":
            v = struct.unpack("<i", pedaco(4))[0]
        elif t == "I":
            v = struct.unpack("<q", pedaco(8))[0]
        elif t == "l":
            n = struct.unpack("<i", pedaco(4))[0]
            v = sum(x << 15 * i for i, x in enumerate(struct.unpack(f"<{abs(n)}H", pedaco(2 * abs(n))))) * (1 if n >= 0 else -1)
        elif t in "NTF":
            v = {"N": None, "T": True, "F": False}[t]
        elif t in "rR":
            n, onde = u32(), refs if t == "r" else textos
            if n >= len(onde):
                raise ValueError("referência que não existe")
            return onde[n]
        else:
            raise ValueError(f"tipo {t!r} num índice")
        if ref:
            refs[vaga] = v
        return v
    return ler()


def _pyz(d, ver, por):
    if d[:4] != b"PYZ\0":
        raise Erro("PYZ inválido")
    cab = d[4:8] + cab_pyc(ver)[4:]
    try:
        toc = ler_marshal(d, struct.unpack_from(">I", d, 8)[0])
        itens = [(nome, int(tipo), int(off), int(tm)) for nome, (tipo, off, tm) in (toc.items() if isinstance(toc, dict) else toc)]
    except (ValueError, TypeError, struct.error, RecursionError) as x:
        raise Erro(f"índice do PYZ ilegível: {x}") from x
    n, cifrado = 0, False
    for nome, tipo, off, tm in itens:
        nome = nome.decode("utf-8", "replace") if isinstance(nome, bytes) else str(nome)
        if tipo == 3:
            continue
        try:
            corpo = zlib.decompress(d[off:off + tm])
        except zlib.error:
            cifrado = True  # PyInstaller antigo com --key
            continue
        rel = nome.replace(".", "/") + ("/__init__" if tipo == 1 else "")
        por("modulos/" + rel + (".pyc" if tipo != 2 else ""), cab + corpo if tipo != 2 else corpo)
        n += 1
    return n, cifrado


# ─── Cocos2d-x: XXTEA ───────────────────────────────────────────────────────


def xxtea_abrir(dados, chave):
    """Decifra DADOS com a CHAVE (até 16 bytes); None se a chave não serve."""
    n = len(dados) // 4
    if n < 2 or len(dados) % 4:
        return None
    k = struct.unpack("<4I", chave[:16].ljust(16, b"\0"))
    v = list(struct.unpack(f"<{n}I", dados))
    soma = (6 + 52 // n) * 0x9E3779B9 & 0xFFFFFFFF
    y = v[0]
    while soma:
        e = soma >> 2 & 3
        for p in range(n - 1, 0, -1):
            z = v[p - 1]
            y = v[p] = v[p] - (((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4)) ^ ((soma ^ y) + (k[p & 3 ^ e] ^ z))) & 0xFFFFFFFF
        z = v[n - 1]
        y = v[0] = v[0] - (((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4)) ^ ((soma ^ y) + (k[e] ^ z))) & 0xFFFFFFFF
        soma = soma - 0x9E3779B9 & 0xFFFFFFFF
    m = v[-1]
    if not (n - 1) * 4 - 3 <= m <= (n - 1) * 4:
        return None
    return struct.pack(f"<{n - 1}I", *v[:-1])[:m]


def textos_de(b, minimo=4, maximo=64):
    """Os textos ASCII imprimíveis de um binário: [(posição, texto)]."""
    return [(m.start(), m.group()) for m in re.finditer(rb"[\x21-\x7e]{%d,%d}(?=\0)" % (minimo, maximo), b)]


def chaves_xxtea(lib, sinal):
    """Candidatas a chave na biblioteca do jogo, as mais prováveis primeiro."""
    textos = textos_de(lib)
    perto = [p for p, t in textos if t == sinal]
    vistos, ordem = set(), []
    for p, t in sorted(textos, key=lambda x: min((abs(x[0] - q) for q in perto), default=1 << 40)):
        if t not in vistos and t != sinal:
            vistos.add(t)
            ordem.append(t)
    return ordem


def sinal_comum(amostras):
    """O prefixo comum de texto dos arquivos cifrados (o "sign" do Cocos)."""
    if len(amostras) < 2:
        return b"XXTEA" if amostras and amostras[0].startswith(b"XXTEA") else b""
    pre = os.path.commonprefix([a[:64] for a in amostras])
    m = re.match(rb"[\x21-\x7e]*", pre)
    return m.group() if m else b""


# ─── Electron (.asar) ───────────────────────────────────────────────────────


def abrir_asar(caminho, por):
    """Extrai um .asar chamando POR(nome, bytes); devolve quantos arquivos."""
    with open(caminho, "rb") as f:
        cab = f.read(16)
        if len(cab) < 16 or u32(cab, 0) != 4:
            raise Erro("não é um .asar")
        base = 8 + u32(cab, 4)
        idx = json.loads(f.read(u32(cab, 12)))
        n = 0

        def andar(no, pre):
            nonlocal n
            for nome, item in no.get("files", {}).items():
                rel = f"{pre}{nome}"
                if "files" in item:
                    andar(item, rel + "/")
                elif "offset" in item:
                    f.seek(base + int(item["offset"]))
                    por(rel, f.read(int(item["size"])))
                    n += 1
        andar(idx, "")
    return n


# ─── RPG Maker MV/MZ ────────────────────────────────────────────────────────

RPGMV = b"RPGMV\0\0\0\0\x03\x01\0\0\0\0\0"
RPG_EXT = {".rpgmvp": ".png", ".rpgmvo": ".ogg", ".rpgmvm": ".m4a", ".png_": ".png", ".ogg_": ".ogg", ".m4a_": ".m4a"}


def abrir_rpgmaker(dados, chave):
    """Uma imagem ou som do RPG Maker MV/MZ sem a cifra (só os 16 primeiros bytes)."""
    if dados[:5] != b"RPGMV":
        raise Erro("sem o cabeçalho RPGMV")
    return bytes(a ^ b for a, b in zip(dados[16:32], chave)) + dados[32:]


def chave_rpgmaker(pasta_www, exemplo_png=None):
    """A chave está em data/System.json; sem ela, sai do cabeçalho fixo de um PNG."""
    try:
        with open(os.path.join(pasta_www, "data", "System.json"), encoding="utf-8-sig") as f:
            k = json.load(f).get("encryptionKey")
        if k:
            return bytes.fromhex(k)
    except (OSError, ValueError):
        pass
    if exemplo_png:
        with open(exemplo_png, "rb") as f:
            d = f.read(32)
        return bytes(a ^ b for a, b in zip(d[16:32], b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"))
    return None


# ─── PNG e o ícone de um .exe ───────────────────────────────────────────────


def png(larg, alt, rgba):
    def bloco(tipo, d):
        return struct.pack(">I", len(d)) + tipo + d + struct.pack(">I", zlib.crc32(tipo + d))
    linhas = b"".join(b"\0" + rgba[y * larg * 4:(y + 1) * larg * 4] for y in range(alt))
    return (b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", larg, alt, 8, 6, 0, 0, 0))
            + bloco(b"IDAT", zlib.compress(linhas, 9)) + bloco(b"IEND", b""))


def medida_png(b):
    return struct.unpack_from(">II", b, 16) if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) > 24 else (0, 0)


def medida_webp(b):
    """Largura e altura de um WebP (com perda, sem perda ou estendido)."""
    tipo = b[12:16]
    if tipo == b"VP8X":
        return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
    if tipo == b"VP8L":
        v = u32(b, 21)
        return 1 + (v & 0x3FFF), 1 + (v >> 14 & 0x3FFF)
    if tipo == b"VP8 ":
        return u16(b, 26) & 0x3FFF, u16(b, 28) & 0x3FFF
    return 0, 0


def _dib_png(d):
    """Um ícone em DIB (o BMP dos .ico) como PNG."""
    tcab, larg, alt, _, bpp = struct.unpack_from("<IiiHH", d, 0)
    alt //= 2
    if not (0 < larg <= 256 and 0 < alt <= 256) or bpp not in (4, 8, 24, 32):
        return None
    cores = (u32(d, 32) or 1 << bpp) if bpp <= 8 else 0
    pal, o = d[tcab:tcab + 4 * cores], tcab + 4 * cores
    passo, mp = (larg * bpp + 31) // 32 * 4, (larg + 31) // 32 * 4
    fora = bytearray(larg * alt * 4)
    alfa = False
    for y in range(alt):
        lin, masc = o + (alt - 1 - y) * passo, o + alt * passo + (alt - 1 - y) * mp
        for x in range(larg):
            if bpp == 32:
                b, g, r, a = d[lin + 4 * x:lin + 4 * x + 4]
                alfa = alfa or a != 0
            elif bpp == 24:
                (b, g, r), a = d[lin + 3 * x:lin + 3 * x + 3], 255
            else:
                i = d[lin + x] if bpp == 8 else d[lin + x // 2] >> (4 if x % 2 == 0 else 0) & 15
                (b, g, r), a = pal[4 * i:4 * i + 3], 255
            if bpp != 32 and masc + x // 8 < len(d) and d[masc + x // 8] >> (7 - x % 8) & 1:
                a = 0
            fora[(y * larg + x) * 4:(y * larg + x) * 4 + 4] = bytes((r, g, b, a))
    if bpp == 32 and not alfa:
        fora[3::4] = b"\xff" * (larg * alt)
    return png(larg, alt, bytes(fora))


def icone_exe(caminho):
    """O maior ícone de um .exe, em PNG, ou None."""
    try:
        with open(caminho, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
            e = u32(b, 0x3C)
            n, opt = u16(b, e + 6), u16(b, e + 20)
            dirs = e + 24 + (96 if u16(b, e + 24) == 0x10B else 112)
            rva = u32(b, dirs + 16)
            secs = [struct.unpack_from("<IIII", b, e + 24 + opt + 40 * i + 8) for i in range(n)]

            def pos(r):
                for vt, va, tm, ptr in secs:
                    if va <= r < va + max(vt, tm):
                        return ptr + r - va
                raise Erro("endereço fora das seções")

            if not rva:
                return None
            raiz = pos(rva)

            def itens(o):
                k = u16(b, o + 12) + u16(b, o + 14)
                return [(u32(b, o + 16 + 8 * i), u32(b, o + 20 + 8 * i)) for i in range(min(k, 4096))]

            def folhas(o):
                for _, d in itens(o):
                    if d & 0x80000000:
                        yield from folhas(raiz + (d & 0x7FFFFFFF))
                    else:
                        r, tm = u32(b, raiz + d), u32(b, raiz + d + 4)
                        yield bytes(b[pos(r):pos(r) + tm])

            melhor, area = None, 0
            for ident, d in itens(raiz):
                if ident == 3 and d & 0x80000000:
                    for img in folhas(raiz + (d & 0x7FFFFFFF)):
                        if img[:4] == b"\x89PNG":
                            a = medida_png(img)[0] ** 2 * 33
                        else:
                            a = u32(img, 4) ** 2 * u16(img, 14) if len(img) > 40 else 0
                        if a > area:
                            melhor, area = img, a
            if melhor is None:
                return None
            return melhor if melhor[:4] == b"\x89PNG" else _dib_png(melhor)
    except (OSError, ValueError, struct.error, IndexError, Erro):
        return None


def icone_ico(b):
    """O maior desenho de um .ico, em PNG, ou None."""
    try:
        itens = [struct.unpack_from("<II", b, 14 + 16 * i) for i in range(u16(b, 4) if u32(b, 0) == 0x10000 else 0)]
        d = max((b[o:o + n] for n, o in itens), key=lambda d: medida_png(d)[0] if d[:4] == b"\x89PNG" else u32(d, 4) + u16(d, 14) / 100)
        return d if d[:4] == b"\x89PNG" else _dib_png(d)
    except (ValueError, struct.error, IndexError, Erro):
        return None


def quadrado(imagem, lado_max=512):
    """Uma imagem PNG de 8 bits como ícone quadrado (margem transparente), ou None."""
    try:
        larg, alt, prof, cor, _, _, entre = struct.unpack_from(">IIBBBBB", imagem, 16)
        canais = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(cor)
        if prof != 8 or entre or not canais or larg * alt > 4 << 20:
            return None
        o, idat, pal, trns = 8, b"", b"", b""
        while o + 8 <= len(imagem):
            tm, tipo = struct.unpack_from(">I4s", imagem, o)
            d = imagem[o + 8:o + 8 + tm]
            if tipo == b"IDAT":
                idat += d
            elif tipo == b"PLTE":
                pal = d
            elif tipo == b"tRNS":
                trns = d
            o += 12 + tm
        cru, passo = zlib.decompress(idat), larg * canais
        ant, linhas = bytearray(passo), []
        for y in range(alt):
            f = cru[y * (passo + 1)]
            lin = bytearray(cru[y * (passo + 1) + 1:(y + 1) * (passo + 1)])
            for x in range(passo):
                a = lin[x - canais] if x >= canais else 0
                b, c = ant[x], ant[x - canais] if x >= canais else 0
                if f == 1:
                    lin[x] = lin[x] + a & 255
                elif f == 2:
                    lin[x] = lin[x] + b & 255
                elif f == 3:
                    lin[x] = lin[x] + (a + b >> 1) & 255
                elif f == 4:
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    lin[x] = lin[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c) & 255
            linhas.append(lin)
            ant = lin
        lado = max(larg, alt)
        final = min(lado, lado_max)
        fora = bytearray(final * final * 4)
        for y in range(final):
            sy = y * lado // final - (lado - alt) // 2
            if not 0 <= sy < alt:
                continue
            for x in range(final):
                sx = x * lado // final - (lado - larg) // 2
                if not 0 <= sx < larg:
                    continue
                p = linhas[sy][sx * canais:(sx + 1) * canais]
                if cor == 6:
                    rgba = p
                elif cor == 2:
                    rgba = p + b"\xff"
                elif cor == 3:
                    rgba = pal[3 * p[0]:3 * p[0] + 3] + (trns[p[0]:p[0] + 1] or b"\xff")
                else:
                    rgba = bytes((p[0],) * 3) + (p[1:2] if cor == 4 else b"\xff")
                fora[(y * final + x) * 4:(y * final + x) * 4 + 4] = rgba
        return png(final, final, bytes(fora))
    except (struct.error, zlib.error, IndexError):
        return None


# ─── garimpo ────────────────────────────────────────────────────────────────


def _fim_png(b, o):
    p = o + 8
    while p + 12 <= len(b):
        tm = struct.unpack_from(">I", b, p)[0]
        if tm > 1 << 30 or not b[p + 4:p + 8].isalpha():
            return 0
        p += 12 + tm
        if b[p - 8:p - 4] == b"IEND" or b[p - 12 - tm + 4:p - 12 - tm + 8] == b"IEND":
            return p if p <= len(b) else 0
    return 0


def _fim_jpg(b, o):
    p = o + 2
    while p + 4 <= len(b):
        if b[p] != 0xFF:
            return 0
        m = b[p + 1]
        if m == 0xFF:
            p += 1
            continue
        if m == 0xD9:
            return p + 2
        if m == 0x01 or 0xD0 <= m <= 0xD7:
            p += 2
            continue
        p += 2 + struct.unpack_from(">H", b, p + 2)[0]
        if m == 0xDA:  # os dados da imagem vão até o próximo marcador de verdade
            while True:
                p = b.find(b"\xff", p)
                if p < 0 or p + 1 >= len(b):
                    return 0
                if b[p + 1] == 0 or 0xD0 <= b[p + 1] <= 0xD7:
                    p += 2
                    continue
                break
    return 0


def _fim_ogg(b, o):
    p, serie, paginas = o, None, 0
    while p + 27 <= len(b) and b[p:p + 4] == b"OggS" and b[p + 4] == 0:
        s, fl, seg = u32(b, p + 14), b[p + 5], b[p + 26]
        if serie is not None and fl & 2 and s != serie:
            break
        serie = s if serie is None else serie
        p += 27 + seg + sum(b[p + 27:p + 27 + seg])
        paginas += 1
        if fl & 4 and s == serie:
            break
    return p if paginas > 1 and p <= len(b) else 0


def _fim_gif(b, o):
    p = o + 13 + (3 << (b[o + 10] & 7) + 1 if b[o + 10] & 0x80 else 0)
    while p < len(b):
        c = b[p]
        if c == 0x3B:
            return p + 1
        if c == 0x21:
            p += 2
        elif c == 0x2C:
            p += 10 + (3 << (b[p + 9] & 7) + 1 if b[p + 9] & 0x80 else 0) + 1
        else:
            return 0
        while p < len(b) and b[p]:
            p += b[p] + 1
        p += 1
    return 0


def _fim_zip(b, o):
    f = b.find(b"PK\x05\x06", o)
    while f >= 0 and f + 22 <= len(b):
        tam, off = u32(b, f + 12), u32(b, f + 16)
        if f - tam - off == o:
            return f + 22 + u16(b, f + 20)
        f = b.find(b"PK\x05\x06", f + 4)
    return 0


def _fim_mp4(b, o):
    p, n = o, 0
    while p + 8 <= len(b):
        tm, tipo = struct.unpack_from(">I4s", b, p)
        if tipo not in (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"moof", b"mfra", b"sidx", b"styp", b"uuid", b"udta", b"meta"):
            break
        if tm == 1:
            tm = struct.unpack_from(">Q", b, p + 8)[0]
        if tm < 8:
            break
        p += tm
        n += 1
    return p if n > 1 and p <= len(b) else 0


def _fim_ttf(b, o):
    n = struct.unpack_from(">H", b, o + 4)[0]
    if not 4 <= n <= 64 or o + 12 + 16 * n > len(b):
        return 0
    fim = 0
    for i in range(n):
        tag, _, off, tm = struct.unpack_from(">4sIII", b, o + 12 + 16 * i)
        if not re.fullmatch(rb"[ -~]{4}", tag):
            return 0
        fim = max(fim, off + tm)
    return o + (fim + 3 & ~3) if o + fim <= len(b) else 0


def _fim_dds(b, o):
    alt, larg, _, _, mips = struct.unpack_from("<5I", b, o + 12)
    fl, cc, bits = struct.unpack_from("<I4sI", b, o + 80)
    if not (0 < larg <= 16384 and 0 < alt <= 16384):
        return 0
    ini, bloco = o + 128, 0
    if fl & 4:
        if cc == b"DX10":
            ini, bloco = o + 148, 8 if u32(b, o + 128) in (70, 71, 72, 79, 80, 81) else 16
        else:
            bloco = 8 if cc in (b"DXT1", b"ATI1", b"BC4U") else 16
    faces = 6 if u32(b, o + 112) & 0x200 else 1
    tam = 0
    for i in range(max(1, min(mips, 16))):
        w, h = max(1, larg >> i), max(1, alt >> i)
        tam += (w + 3) // 4 * ((h + 3) // 4) * bloco if bloco else (w * bits + 7) // 8 * h
    fim = ini + tam * faces
    return fim if fim <= len(b) else 0


def _fim_riff(b, o):
    return o + 8 + u32(b, o + 4) if b[o + 8:o + 12] in (b"WAVE", b"WEBP", b"AVI ", b"RMID", b"sfbk") else 0


def _fim_swf(b, o):
    tam = u32(b, o + 4)
    if not 3 <= b[o + 3] <= 60 or not 21 < tam < 1 << 30:
        return 0
    if b[o] == 0x46:
        return o + tam
    if b[o] == 0x43:
        d = zlib.decompressobj()
        try:
            d.decompress(b[o + 8:o + 8 + (64 << 20)], 1 << 30)
        except zlib.error:
            return 0
        return o + 8 + min(64 << 20, len(b) - o - 8) - len(d.unused_data) if d.eof else 0
    return o + 17 + u32(b, o + 8) if b[o] == 0x5A else 0


def _fim_midi(b, o):
    p = o + 8 + struct.unpack_from(">I", b, o + 4)[0]
    n = 0
    while b[p:p + 4] == b"MTrk":
        p += 8 + struct.unpack_from(">I", b, p + 4)[0]
        n += 1
    return p if n else 0


GARIMPO = [
    (b"\x89PNG\r\n\x1a\n", ".png", "imagens", _fim_png),
    (b"\xff\xd8\xff", ".jpg", "imagens", _fim_jpg),
    (b"GIF89a", ".gif", "imagens", _fim_gif),
    (b"GIF87a", ".gif", "imagens", _fim_gif),
    (b"DDS \x7c\0\0\0", ".dds", "imagens", _fim_dds),
    (b"\xabKTX 11\xbb\r\n\x1a\n", ".ktx", "imagens", None),
    (b"RIFF", None, None, _fim_riff),
    (b"OggS\0\x02", ".ogg", "sons", _fim_ogg),
    (b"MThd\0\0\0\x06", ".mid", "sons", _fim_midi),
    (b"UnityFS\0", ".unity3d", "outros", lambda b, o: 0),
    (b"PK\x03\x04", ".zip", "outros", _fim_zip),
    (b"FWS", ".swf", "outros", _fim_swf),
    (b"CWS", ".swf", "outros", _fim_swf),
    (b"ZWS", ".swf", "outros", _fim_swf),
    (b"\0\x01\0\0\0", ".ttf", "fontes", _fim_ttf),
    (b"OTTO\0", ".otf", "fontes", _fim_ttf),
    (b"\0\0\0\x18ftyp", ".mp4", "videos", _fim_mp4),
    (b"\0\0\0\x1cftyp", ".mp4", "videos", _fim_mp4),
    (b"\0\0\0\x20ftyp", ".mp4", "videos", _fim_mp4),
]
RIFFS = {b"WAVE": (".wav", "sons"), b"WEBP": (".webp", "imagens"), b"AVI ": (".avi", "videos"),
         b"RMID": (".rmi", "sons"), b"sfbk": (".sf2", "sons")}


def garimpar(caminho, por, limite=20000):
    """Acha arquivos conhecidos inteiros dentro de CAMINHO e chama POR(nome, bytes).

    Cada achado é conferido pela estrutura dele (tamanho, blocos, fim), então um
    número mágico por acaso não vira lixo. Devolve {tipo: quantos}.
    """
    marcas = {m: (ext, sub, fim) for m, ext, sub, fim in GARIMPO if fim}
    padrao = re.compile(b"|".join(re.escape(m) for m in sorted(marcas, key=len, reverse=True)))
    conta = {}
    if not os.path.getsize(caminho):
        return conta
    with open(caminho, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        o = 0
        while sum(conta.values()) < limite:
            m = padrao.search(b, o)
            if not m:
                break
            p = m.start()
            ext, sub, fim = marcas[m.group()]
            try:
                q = fim(b, p)
            except (struct.error, IndexError, ValueError):
                q = 0
            if ext is None:
                ext, sub = RIFFS.get(b[p + 8:p + 12], (None, None))
            if not q or not ext or q > len(b) or q - p < 40 or (p == 0 and q == len(b)):
                o = p + 1
                continue
            n = conta.get(ext, 0)
            conta[ext] = n + 1
            por(f"{sub}/{n + 1:05d}-{p:08x}{ext}", b[p:q])
            o = q
    return conta


# ─── dado escondido ─────────────────────────────────────────────────────────

# Cada conferência devolve quantos bits do arquivo bateram com o formato (0 = não
# é). Descobrir uma chave de XOR "gasta" 8 bits por byte da chave, e o que sobra é
# a prova: sem essa conta, qualquer ruído viraria um arquivo válido.
SOBRA = 24


def _e_png(b):
    return 160 if b[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" and zlib.crc32(b[12:29]) == int.from_bytes(b[29:33], "big") else 0


def _e_zip(b):
    metodo, nn = u16(b, 8), u16(b, 26)
    return 64 if b[:4] == b"PK\3\4" and b[5] == 0 and metodo in (0, 8, 12, 14, 93) and 0 < nn < 400 and \
        all(31 < c for c in b[30:30 + min(nn, 40)]) else 0


def _e_elf(b):
    return 158 if b[:4] == b"\x7fELF" and b[4] in (1, 2) and b[5:7] == b"\1\1" and b[7] < 4 and b[8:16] == b"\0" * 8 and \
        u16(b, 18) in (3, 40, 62, 183) and u32(b, 20) == 1 else 0


def _e_pe(b):
    o = u32(b, 60)
    if b[:2] != b"MZ" or not 64 <= o < min(len(b) - 6, 4096) or b[o:o + 4] != b"PE\0\0":
        return 0
    return 68 + (100 if b"This program" in b[64:256] or b"must be run" in b[64:256] else 0)


def _e_unity(b):
    return 108 if b[:11] == b"UnityFS\0\0\0\0" and b[11] < 12 and b[12:14] == b"5." and b[14] in b"x0123456789" else 0


def _e_metadata(b):
    # O cabeçalho é uma lista de (posição, tamanho) em ordem.
    return 78 if b[:4] == b"\xaf\x1b\xb1\xfa" and 16 <= u32(b, 4) <= 110 and 64 <= u32(b, 8) <= 1024 and u32(b, 16) >= u32(b, 8) else 0


def _e_ogg(b):
    if b[:14] != b"OggS\0\2" + b"\0" * 8 or b[18:22] != b"\0" * 4 or b[26] != 1:
        return 0
    return 152 + (56 if b[28:35] in (b"\1vorbis", b"OpusHea", b"\x80theora", b"\x7fFLAC\1") else 0)


def _e_dex(b):
    return 146 if b[:6] == b"dex\n03" and b[7] == 0 and u32(b, 36) == 112 and u32(b, 40) == 0x12345678 else 0


def _e_wav(b):
    return 120 if b[:4] == b"RIFF" and b[8:16] == b"WAVEfmt " and b[17:20] == b"\0\0\0" else 0


def _e_webp(b):
    return 98 if b[:4] == b"RIFF" and b[8:15] == b"WEBPVP8" and b[15] in b" LX" and u32(b, 16) < 1 << 28 else 0


def _e_jpg(b):
    if b[:3] != b"\xff\xd8\xff" or b[6:12] not in (b"JFIF\0\1", b"Exif\0\0") or b[12] > 77:
        return 0
    o = 4 + int.from_bytes(b[4:6], "big")
    return 74 + (12 if b[o:o + 1] == b"\xff" and b[o + 1:o + 2] > b"\xbf" else 0)


def _e_bmp(b):
    return 114 if b[:2] == b"BM" and b[6:10] == b"\0\0\0\0" and u32(b, 10) < 2048 and u32(b, 14) in (12, 40, 56, 108, 124) and \
        b[26:28] == b"\1\0" else 0


def _e_sqlite(b):
    return 166 if b[:16] == b"SQLite format 3\0" and b[18] in (1, 2) and b[19] in (1, 2) and b[21:24] == b"\x40\x20\x20" else 0


def _e_pck(b):
    return 115 if b[:4] == b"GDPC" and u32(b, 4) < 5 and u32(b, 8) < 5 and u32(b, 12) < 20 else 0


def _e_gamemaker(b):
    return 80 if b[:4] == b"FORM" and b[8:12] == b"GEN8" and b[14:16] == b"\0\0" else 0


def _e_swf(b):
    return 32 if b[:3] in (b"FWS", b"CWS", b"ZWS") and 0 < b[3] < 50 and 21 < u32(b, 4) < 1 << 28 else 0


def _e_lua(b):
    if b[:4] != b"\x1bLua" or b[5]:
        return 0
    return {0x51: 68 if b[6:8] == b"\1\4" and b[9] == 4 else 0, 0x52: 68 if b[6:8] == b"\1\4" and b[9] == 4 else 0,
            0x53: 92 if b[6:12] == b"\x19\x93\r\n\x1a\n" else 0, 0x54: 92 if b[6:12] == b"\x19\x93\r\n\x1a\n" else 0}.get(b[4], 0)


def _e_rpyc(b):
    return 112 if b[:10] == b"RENPY RPC2" and u32(b, 10) == 1 else 0


def _le32(n):
    return struct.pack("<I", n & 0xFFFFFFFF)


CONHECIDOS = (
    # nome, começos possíveis (alguns dependem do tamanho do arquivo), conferência, extensão
    ("imagem PNG", [b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"], _e_png, ".png"),
    ("metadata do Unity", [b"\xaf\x1b\xb1\xfa" + _le32(v) for v in (24, 27, 28, 29, 31, 35, 38, 39, 23, 22, 21)], _e_metadata, ".dat"),
    ("pacote do Unity", [b"UnityFS\0\0\0\0" + bytes((v,)) + b"5." for v in (6, 7, 8)], _e_unity, ".unity3d"),
    ("biblioteca ELF", [b"\x7fELF" + bytes((c, 1, 1, so)) + b"\0" * 8 for c in (2, 1) for so in (0, 3)], _e_elf, ".so"),
    ("programa de Windows", [b"MZ\x90\0\3\0\0\0\4\0\0\0\xff\xff\0\0"], _e_pe, ".exe"),
    ("som OGG", [b"OggS\0\2" + b"\0" * 8], _e_ogg, ".ogg"),
    ("arquivo zip", [b"PK\3\4" + v for v in (b"\x14\0\0\0", b"\x14\0\x08\0", b"\x0a\0\0\0", b"\x14\0\x08\x08", b"\x14\0\0\x08", b"\x0a\0\0\x08",
                                                    b"\0\0\0\0", b"\0\0\0\x08", b"\x14\0\2\0", b"\x0a\0\x08\0")], _e_zip, ".zip"),
    ("código Android", [b"dex\n03" + v + b"\0" for v in (b"5", b"7", b"8", b"9")], _e_dex, ".dex"),
    ("som WAV", lambda t: [b"RIFF" + _le32(t - 8) + b"WAVEfmt ", b"RIFF"], _e_wav, ".wav"),
    ("imagem WebP", lambda t: [b"RIFF" + _le32(t - 8) + b"WEBPVP8", b"RIFF"], _e_webp, ".webp"),
    ("imagem JPEG", [b"\xff\xd8\xff\xe0\0\x10JFIF\0\1", b"\xff\xd8\xff"], _e_jpg, ".jpg"),
    ("imagem BMP", lambda t: [b"BM" + _le32(t) + b"\0\0\0\0"], _e_bmp, ".bmp"),
    ("banco SQLite", [b"SQLite format 3\0"], _e_sqlite, ".db"),
    ("pacote Godot", [b"GDPC" + _le32(v) for v in (1, 2, 3)], _e_pck, ".pck"),
    ("jogo GameMaker", lambda t: [b"FORM" + _le32(t - 8) + b"GEN8", b"FORM"], _e_gamemaker, ".win"),
    ("Flash", lambda t: [b"FWS" + bytes((v,)) + _le32(t) for v in range(5, 40)] + [b"CWS"], _e_swf, ".swf"),
    ("Lua compilado", [b"\x1bLua"], _e_lua, ".luac"),
    ("script do Ren'Py", [b"RENPY RPC2"], _e_rpyc, ".rpyc"),
)


def conhecido(b, minimo=30):
    """(nome, extensão) se B começa como um formato que o motor sabe conferir."""
    for nome, _, confere, ext in CONHECIDOS:
        try:
            if confere(b) >= minimo:
                return nome, ext
        except (IndexError, struct.error):
            pass
    return None


def _confirma(ext, tudo):
    """Para chaves longas: olha o resto do arquivo já aberto."""
    if ext == ".zip":
        fim = tudo.rfind(b"PK\5\6", max(0, len(tudo) - 70000))
        return fim >= 0 and tudo[u32(tudo, fim + 16):][:4] == b"PK\1\2"
    return False


def xor(dados, chave):
    n = len(dados)
    if not chave or not any(chave):
        return bytes(dados)
    k = (bytes(chave) * (n // len(chave) + 1))[:n]
    return (int.from_bytes(dados, "little") ^ int.from_bytes(k, "little")).to_bytes(n, "little")


def _abrir_comprimido(b):
    """(como, bytes) se B inteiro é um dado comprimido. Só o deflate não tem cabeçalho."""
    def zl(d, w):
        # O começo primeiro: num dado qualquer o erro aparece logo.
        o = zlib.decompressobj(w)
        s = o.decompress(d[:1 << 16], 1 << 16)
        if not s and not o.eof:
            return None
        o = zlib.decompressobj(w)
        s = o.decompress(d)
        return s if o.eof else None

    tentativas = []
    if len(b) > 2 and b[0] & 15 == 8 and (b[0] << 8 | b[1]) % 31 == 0:
        tentativas.append(("zlib", lambda: zl(b, 15)))
    if b[:3] == b"\x1f\x8b\x08":
        tentativas.append(("gzip", lambda: zl(b, 31)))
    if b[:3] == b"BZh":
        tentativas.append(("bzip2", lambda: bz2.decompress(b)))
    if b[:6] == b"\xfd7zXZ\0":
        tentativas.append(("xz", lambda: lzma.decompress(b)))
    if len(b) > 13 and b[0] in (0x5D, 0x6D) and u32(b, 1) & 0xFFF == 0 and u32(b, 1):
        tentativas.append(("lzma", lambda: lzma.decompress(b, lzma.FORMAT_ALONE)))
    tentativas.append(("deflate", lambda: zl(b, -15)))
    for como, f in tentativas:
        try:
            s = f()
        except (zlib.error, lzma.LZMAError, OSError, EOFError, ValueError):
            continue
        # O deflate cru aceita quase tudo por alguns bytes: só vale se rendeu bem.
        if s and (len(s) > 16 if como != "deflate" else len(s) > 2000 or conhecido(s)):
            return como, s
    return None


def desembrulhar(dados):
    """Procura um formato conhecido por trás de DADOS: cabeçalho a mais, XOR, compressão, base64, bytes trocados.

    Devolve (como, bytes inteiros, nome, extensão), ou None.
    """
    b = bytes(dados[:1 << 16])
    if len(b) < 32 or conhecido(b):  # já está à vista
        return None

    aberto = _abrir_comprimido(bytes(dados))
    if aberto:
        como, s = aberto
        return (f"estava comprimido ({como})", s, *(conhecido(s) or ("conteúdo descomprimido", "")))
    # XOR com uma chave que se repete: o começo de cada formato entrega a chave.
    for nome, comecos, confere, ext in CONHECIDOS:
        for comeco in comecos(len(dados)) if callable(comecos) else comecos:
            k = bytes(x ^ y for x, y in zip(b, comeco))
            for t in (1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 16):
                if t > len(k) or any(k[i] != k[i % t] for i in range(t, len(k))) or not any(k[:t]):
                    continue
                ch = k[:t]
                try:
                    bits = confere(xor(b[:4096], ch))
                except (IndexError, struct.error):
                    bits = 0
                if not bits:
                    continue
                tudo = xor(dados, ch)
                # O começo suposto também prova: a chave tem de se repetir por ele todo.
                if max(bits, 8 * len(comeco)) - 8 * t >= SOBRA or _confirma(ext, tudo):
                    return f"estava embaralhado com XOR (chave {ch.hex()})", tudo, nome, ext
                break
    for t in (2, 4):
        c = b[:len(b) // t * t]
        troca = bytearray(len(c))
        for i in range(t):
            troca[t - 1 - i::t] = c[i::t]
        if conhecido(bytes(troca), 48):
            d = bytes(dados[:len(dados) // t * t])
            tudo = bytearray(len(d))
            for i in range(t):
                tudo[t - 1 - i::t] = d[i::t]
            return (f"os bytes estavam trocados de {t} em {t}", bytes(tudo) + bytes(dados[len(d):]), *conhecido(bytes(troca)))
    limpo = b[:4000].translate(None, b"\r\n \t")
    if re.fullmatch(rb"[A-Za-z0-9+/]+={0,2}", limpo) or re.fullmatch(rb"[A-Za-z0-9_-]+={0,2}", limpo):
        t = bytes(dados).translate(None, b"\r\n \t")
        try:
            s = base64.b64decode(t.replace(b"-", b"+").replace(b"_", b"/") + b"=" * (-len(t) % 4), validate=True)
        except ValueError:
            s = b""
        if s:
            k = conhecido(s)
            if k:
                return ("estava em base64", s, *k)
    # Um cabeçalho próprio do jogo antes do arquivo de verdade.
    for o in range(1, min(len(b) - 32, 4096)):
        if b[o:o + 2] in _DOIS and conhecido(b[o:o + 4096], 48):
            return (f"tinha {o} bytes a mais no começo", bytes(dados[o:]), *conhecido(b[o:o + 4096], 48))
    for o in range(4, min(65, len(b)), 4):
        if b[o] in (0x78, 0x1F, 0x42, 0xFD, 0x5D, 0x58, 0x48):
            aberto = _abrir_comprimido(bytes(dados[o:]))
            if aberto and aberto[0] != "deflate":
                return (f"estava comprimido ({aberto[0]}) depois de {o} bytes", aberto[1], *(conhecido(aberto[1]) or ("conteúdo descomprimido", "")))
    return None


_DOIS = {c[:2] for _, cs, _, _ in CONHECIDOS for c in (cs(0) if callable(cs) else cs)} | {b"CW"}


def wav(pcm, taxa=22050, canais=1, bits=16):
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, canais, taxa, taxa * canais * bits // 8,
            canais * bits // 8, bits) + b"data" + struct.pack("<I", len(pcm)) + pcm)


def canais_de(pcm):
    """1 ou 2: em som estéreo a amostra parece mais com a de dois passos atrás."""
    a = array.array("h", pcm[:1 << 17 & ~1])
    if sys.byteorder == "big":
        a.byteswap()
    d1 = sum(abs(p - q) for p, q in zip(a, a[1:]))
    d2 = sum(abs(p - q) for p, q in zip(a, a[2:]))
    return 2 if d2 < d1 * 0.8 else 1


def imagem_crua(b):
    """PNG de uma imagem sem cabeçalho, quando o tamanho fecha com medidas de tela ou textura. Ou None."""
    melhor = None
    lados = sorted({2 ** i for i in range(4, 13)} | {240, 320, 360, 400, 480, 540, 600, 640, 720, 768, 800, 960, 1080, 1200, 1280, 1440, 1536, 1920,
                   96, 192, 384, 48, 80, 160, 176, 208, 220, 272, 352})
    for bpp in (4, 3, 2, 1):
        for cab in (0, 4, 8, 12, 16, 18, 24, 32, 54, 64, 128):
            pts = len(b) - cab
            if pts <= 0 or pts % bpp:
                continue
            pts //= bpp
            for w in lados:
                h = pts // w
                if pts % w or not 16 <= h <= 4096 or not 1 / 8 <= w / h <= 8:
                    continue
                # A linha de baixo se parece com a de cima só na largura certa.
                li, passos = w * bpp, max(1, h // 24)
                dif = n = 0
                for y in range(0, h - 1, passos):
                    p = cab + y * li
                    a, c = b[p:p + li:7], b[p + li:p + 2 * li:7]
                    dif += sum(abs(x - z) for x, z in zip(a, c))
                    n += len(a)
                nota = dif / max(1, n) + (0.5 if cab else 0) + (0.3 if h not in lados else 0)
                if melhor is None or nota < melhor[0]:
                    melhor = (nota, bpp, cab, w, h)
    if not melhor or melhor[0] > 24:
        return None
    _, bpp, cab, w, h = melhor
    d = b[cab:cab + w * h * bpp]
    s = bytearray(b"\xff" * (w * h * 4))
    if bpp == 4:
        s[:] = d
        if not any(d[3::4]):
            s[3::4] = b"\xff" * (w * h)
    elif bpp == 3:
        for c in range(3):
            s[c::4] = d[c::3]
    elif bpp == 1:
        for c in range(3):
            s[c::4] = d
    else:
        lo, hi = d[::2], d[1::2]
        s[0::4] = bytes((x >> 3) * 255 // 31 for x in hi)
        s[1::4] = bytes(((x & 7) << 3 | y >> 5) * 255 // 63 for x, y in zip(hi, lo))
        s[2::4] = bytes((y & 31) * 255 // 31 for y in lo)
    return png(w, h, bytes(s)), w, h, bpp
