"""As frases que os scripts de um jogo Unity guardam no código: no global-metadata.dat (IL2CPP) e nas DLLs do Mono.

As novas entram no fim da lista, e só quem usa cada uma passa a apontar para lá: nada do que já existe muda de lugar."""
import os
import re
import struct
import zlib

AQUI = os.path.dirname(os.path.abspath(__file__))


def do_motor():
    """As somas das frases que são da Unity e do .NET, e não do jogo."""
    with open(os.path.join(AQUI, "frases-do-motor.bin"), "rb") as f:
        b = zlib.decompress(f.read())
    return set(struct.unpack(f"<{len(b) // 4}I", b))


def soma(t):
    return zlib.crc32(t.encode("utf-8", "surrogatepass"))


class Metadados:
    """O global-metadata.dat."""

    def __init__(self, b):
        self.b = b
        if b[:4] != b"\xaf\x1b\xb1\xfa":
            raise ValueError("o código deste jogo está protegido: os textos dele ficaram como eram")
        self.lista, tam, self.dados, self.total = struct.unpack_from("<4I", b, 8)
        if tam % 8 or self.lista + tam > len(b) or self.dados + self.total > len(b):
            raise ValueError("esta versão da Unity guarda os textos do código de um jeito que ainda não sei ler")
        self.textos = {}
        for i in range(tam // 8):
            n, p = struct.unpack_from("<2I", b, self.lista + 8 * i)
            if p + n > self.total:
                raise ValueError("esta versão da Unity guarda os textos do código de um jeito que ainda não sei ler")
            try:
                self.textos[i] = b[self.dados + p:self.dados + p + n].decode()
            except UnicodeDecodeError:
                continue

    def com(self, novos):
        b, s = bytearray(self.b), bytearray(self.b[self.dados:self.dados + self.total])
        for i, t in novos.items():
            t = t.encode("utf-8", "surrogateescape")
            struct.pack_into("<2I", b, self.lista + 8 * i, len(t), len(s))
            s += t
        b += bytes(-len(b) % 16)
        struct.pack_into("<2I", b, 16, len(b), len(s))
        return bytes(b + s + bytes(-len(s) % 16))


def _tamanho(b, p):
    """(número, fim) de um número comprimido do .NET."""
    x = b[p]
    if x < 0x80:
        return x, p + 1
    if x < 0xc0:
        return (x & 0x3f) << 8 | b[p + 1], p + 2
    return (x & 0x1f) << 24 | b[p + 1] << 16 | b[p + 2] << 8 | b[p + 3], p + 4


def _comprimido(n):
    return bytes([n]) if n < 0x80 else struct.pack(">H", n | 0x8000) if n < 0x4000 else struct.pack(">I", n | 0xc0000000)


class Dll:
    """Um programa .NET."""

    def __init__(self, b):
        self.b = b
        self.pe = pe = struct.unpack_from("<I", b, 60)[0]
        if b[pe:pe + 4] != b"PE\0\0":
            raise ValueError("não é um programa .NET")
        n, opt = struct.unpack_from("<H", b, pe + 6)[0], struct.unpack_from("<H", b, pe + 20)[0]
        self.dirs = pe + 24 + (96 if b[pe + 24:pe + 26] == b"\x0b\x01" else 112)
        self.sec = [pe + 24 + opt + 40 * i for i in range(n)]
        self.cli = self.onde(struct.unpack_from("<I", b, self.dirs + 14 * 8)[0])
        rva, self.tam = struct.unpack_from("<2I", b, self.cli + 8)
        self.raiz = m = self.onde(rva)
        if b[m:m + 4] != b"BSJB":
            raise ValueError("não é um programa .NET")
        p = m + 16 + struct.unpack_from("<I", b, m + 12)[0]
        quantos, p = struct.unpack_from("<H", b, p + 2)[0], p + 4
        self.us = None
        for _ in range(quantos):
            ini, t = struct.unpack_from("<2I", b, p)
            nome = b[p + 8:b.index(b"\0", p + 8)]
            if nome == b"#US":
                self.us, self.lista = p - m, b[m + ini:m + ini + t]
            p += 8 + len(nome) + 4 - len(nome) % 4
        self.textos, p = {}, 1
        while self.us is not None and p < len(self.lista):
            t, q = _tamanho(self.lista, p)
            if t:
                self.textos[p] = self.lista[q:q + t - 1].decode("utf-16-le", "surrogatepass")
            p = q + t

    def onde(self, rva):
        for s in self.sec:
            v, va, r, raw = struct.unpack_from("<4I", self.b, s + 8)
            if va <= rva < va + max(v, r):
                return rva - va + raw
        raise ValueError("não é um programa .NET")

    def com(self, novos):
        b, us, para = bytearray(self.b), bytearray(self.lista), {}
        for p, t in novos.items():
            c = t.encode("utf-16-le", "surrogatepass")
            para[p] = len(us)
            us += _comprimido(len(c) + 1) + c + bytes([any(x > "~" or x in "'-" or x < " " for x in t)])
        if len(us) > 0xffffff:
            raise ValueError("a DLL não tem lugar para tantos textos")
        us += bytes(-len(us) % 4)
        # ldstr: 0x72 e o lugar do texto na lista. Só conta onde o número é, exatamente, o começo de um dos trocados.
        for m in re.finditer(rb"(?s)\x72(?=(...)\x70)", bytes(b[:self.raiz]) + bytes(self.tam) + bytes(b[self.raiz + self.tam:])):
            if (p := int.from_bytes(m[1], "little")) in para:
                b[m.start() + 1:m.start() + 4] = para[p].to_bytes(3, "little")
        raiz = bytearray(b[self.raiz:self.raiz + self.tam])
        raiz += bytes(-len(raiz) % 4)
        struct.pack_into("<2I", raiz, self.us, len(raiz), len(us))
        raiz += us
        s = max(self.sec, key=lambda x: struct.unpack_from("<I", b, x + 12)[0])
        v, va, r, raw = struct.unpack_from("<4I", b, s + 8)
        alinha_v, alinha = struct.unpack_from("<2I", b, self.pe + 24 + 32)
        dados = b[raw:raw + r] + bytes(max(0, v - r))
        dados += bytes(-len(dados) % 16)
        lugar = va + len(dados)
        dados += raiz
        b = b[:raw] + dados + bytes(-len(dados) % alinha)
        struct.pack_into("<4I", b, s + 8, len(dados), va, len(b) - raw, raw)
        struct.pack_into("<I", b, s + 36, struct.unpack_from("<I", b, s + 36)[0] & ~0x02000000)  # não é mais uma parte que se pode descartar
        struct.pack_into("<I", b, self.pe + 24 + 56, (va + len(dados) + alinha_v - 1) // alinha_v * alinha_v)
        struct.pack_into("<2I", b, self.dirs + 4 * 8, 0, 0)  # a assinatura era do arquivo de antes
        struct.pack_into("<2I", b, self.cli + 8, lugar, len(raiz))
        return bytes(b)


def abrir(nome, b):
    return Metadados(b) if nome.lower().endswith(".dat") else Dll(b)
