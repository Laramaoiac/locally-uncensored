"""APK em Python puro: manifesto binário, tabela de recursos, zip e assinatura.

O motor usa isto para montar um APK a partir de um modelo (Ren'Py, LÖVE,
Godot, web...) sem Java, sem aapt2 e sem descompactar nada: as entradas do
modelo são copiadas comprimidas como estão, o jogo entra alinhado, o manifesto
e os recursos são editados no formato binário e a assinatura (APK Signature
Scheme v2) sai daqui mesmo. A chave é criada no aparelho na primeira vez.
"""

import hashlib
import json
import mmap
import os
import re
import secrets
import struct
import time
import zipfile
import zlib

ANDROID_NS = "http://schemas.android.com/apk/res/android"
# Atributos do manifesto que o motor escreve (id fixo do framework).
ATRIBUTOS = {
    "label": 0x01010001, "icon": 0x01010002, "name": 0x01010003, "permission": 0x01010006,
    "exported": 0x01010010, "authorities": 0x01010018, "initOrder": 0x0101001A, "screenOrientation": 0x0101001E, "debuggable": 0x0101000F,
    "minSdkVersion": 0x0101020C, "versionCode": 0x0101021B, "versionName": 0x0101021C,
    "targetSdkVersion": 0x01010270, "extractNativeLibs": 0x010104EA, "roundIcon": 0x0101052C,
}
REFERENCIA, TEXTO, INTEIRO, BOOLEANO = 0x01, 0x03, 0x10, 0x12
# Atributos cujo valor é o nome de uma classe do pacote.
DE_CLASSE = ("name", "targetActivity", "parentActivityName", "backupAgent", "manageSpaceActivity",
             "appComponentFactory", "zygotePreloadName")
COM_CLASSE = ("application", "activity", "activity-alias", "service", "receiver", "provider", "instrumentation")
MIN_SDK_V2 = 24


class ErroApk(Exception):
    pass


# ─── pool de textos ─────────────────────────────────────────────────────────


class Pool:
    """ResStringPool: a lista de textos do manifesto e da tabela de recursos."""

    def __init__(self, textos=(), utf8=True):
        self.textos, self.utf8 = list(textos), utf8
        self.estilos, self.dados_estilos, self.flags = [], b"", 0

    @classmethod
    def ler(cls, b, o):
        tipo, tcab, tam = struct.unpack_from("<HHI", b, o)
        if tipo != 1:
            raise ErroApk("pool de textos não encontrado")
        n, nest, flags, ini, iniest = struct.unpack_from("<IIIII", b, o + 8)
        p = cls(utf8=bool(flags & 0x100))
        p.flags = flags & ~0x101  # o bit "ordenado" cai: os textos mudam
        offs = struct.unpack_from(f"<{n}I", b, o + tcab)
        p.estilos = list(struct.unpack_from(f"<{nest}I", b, o + tcab + 4 * n))
        if nest:
            p.dados_estilos = bytes(b[o + iniest:o + tam])
        for x in offs:
            q = o + ini + x
            if p.utf8:
                q += 2 if b[q] & 0x80 else 1
                t = b[q]
                q += 1
                if t & 0x80:
                    t = (t & 0x7F) << 8 | b[q]
                    q += 1
                p.textos.append(bytes(b[q:q + t]).decode("utf-8", "surrogatepass"))
            else:
                t = struct.unpack_from("<H", b, q)[0]
                q += 2
                if t & 0x8000:
                    t = (t & 0x7FFF) << 16 | struct.unpack_from("<H", b, q)[0]
                    q += 2
                p.textos.append(bytes(b[q:q + 2 * t]).decode("utf-16-le", "surrogatepass"))
        return p, tam

    def spans(self):
        """{texto: [(marca, primeira letra, última)]}: os pedaços em negrito, com link… Tudo em números do pool e letras de 16 bits."""
        r = {}
        for i, o in enumerate(self.estilos):
            r[i] = []
            while o + 12 <= len(self.dados_estilos) and (nome := struct.unpack_from("<I", self.dados_estilos, o)[0]) != 0xFFFFFFFF:
                r[i].append((nome, *struct.unpack_from("<II", self.dados_estilos, o + 4)))
                o += 12
        return r

    def por_spans(self, spans):
        if not self.estilos:
            return
        dados = bytearray()
        for i in range(len(self.estilos)):
            self.estilos[i] = len(dados)
            for x in spans.get(i, ()):
                dados += struct.pack("<III", *x)
            dados += b"\xff" * 4
        self.dados_estilos = bytes(dados) + b"\xff" * 8

    def gravar(self):
        corpo, offs = bytearray(), []
        for t in self.textos:
            offs.append(len(corpo))
            u16 = t.encode("utf-16-le", "surrogatepass")
            if self.utf8:
                d = t.encode("utf-8", "surrogatepass")
                for n in (len(u16) // 2, len(d)):
                    if n > 0x7FFF:
                        raise ErroApk("texto grande demais para o pool")
                    corpo += bytes((n >> 8 | 0x80, n & 0xFF)) if n > 0x7F else bytes((n,))
                corpo += d + b"\0"
            else:
                n = len(u16) // 2
                corpo += struct.pack("<HH", n >> 16 | 0x8000, n & 0xFFFF) if n > 0x7FFF else struct.pack("<H", n)
                corpo += u16 + b"\0\0"
        corpo += b"\0" * (-len(corpo) % 4)
        ini = 28 + 4 * (len(offs) + len(self.estilos))
        iniest = ini + len(corpo) if self.estilos else 0
        tam = ini + len(corpo) + len(self.dados_estilos)
        return (struct.pack("<HHIIIIII", 1, 28, tam, len(offs), len(self.estilos),
                            self.flags | (0x100 if self.utf8 else 0), ini, iniest)
                + struct.pack(f"<{len(offs)}I", *offs) + struct.pack(f"<{len(self.estilos)}I", *self.estilos)
                + bytes(corpo) + self.dados_estilos)


# ─── XML binário ────────────────────────────────────────────────────────────


class Atributo:
    __slots__ = ("ns", "nome", "resid", "tipo", "dado", "texto")

    def __init__(self, ns, nome, resid, tipo, dado, texto):
        self.ns, self.nome, self.resid, self.tipo, self.dado, self.texto = ns, nome, resid, tipo, dado, texto


class No:
    __slots__ = ("ns", "nome", "atributos", "filhos", "linha", "indices", "texto")

    def __init__(self, ns, nome, linha=1):
        self.ns, self.nome, self.linha = ns, nome, linha
        self.atributos, self.filhos, self.indices, self.texto = [], [], (0, 0, 0), None

    def atr(self, nome, ns=ANDROID_NS):
        return next((a for a in self.atributos if a.nome == nome and (a.ns or None) == ns), None)

    def valor(self, nome, ns=ANDROID_NS):
        a = self.atr(nome, ns)
        return None if a is None else a.texto if a.tipo == TEXTO else a.dado

    def por(self, nome, valor, tipo=TEXTO, ns=ANDROID_NS):
        a = self.atr(nome, ns)
        if a is None:
            a = Atributo(ns, nome, ATRIBUTOS.get(nome) if ns else None, tipo, 0, None)
            self.atributos.append(a)
        a.tipo = tipo
        a.texto, a.dado = (valor, 0) if tipo == TEXTO else (None, valor & 0xFFFFFFFF)

    def tirar(self, nome, ns=ANDROID_NS):
        self.atributos = [a for a in self.atributos if not (a.nome == nome and (a.ns or None) == ns)]

    def todos(self):
        yield self
        for f in self.filhos:
            if f.texto is None:
                yield from f.todos()


class XmlBinario:
    def __init__(self, b):
        tipo, tcab, _ = struct.unpack_from("<HHI", b, 0)
        if tipo != 3:
            raise ErroApk("não é XML binário do Android")
        o, resids, pilha, self.espacos, self.raiz = tcab, [], [], [], None
        # APKs protegidos põem blocos falsos antes do pool de textos.
        while o + 8 <= len(b) and struct.unpack_from("<H", b, o)[0] != 1:
            o += max(8, struct.unpack_from("<I", b, o + 4)[0])
        if o + 28 > len(b):
            raise ErroApk("manifesto sem o pool de textos")
        pool, tam = Pool.ler(b, o)
        self.utf8 = pool.utf8
        t = pool.textos
        o += tam

        def s(i):
            return None if i in (0xFFFFFFFF, -1) else t[i]

        while o + 8 <= len(b):
            tipo, tcab, tam = struct.unpack_from("<HHI", b, o)
            if tam < 8:
                break
            c = o + tcab
            if tipo == 0x180:
                resids = struct.unpack_from(f"<{(tam - tcab) // 4}I", b, c)
            elif tipo == 0x100:
                pre, uri = struct.unpack_from("<II", b, c)
                if (s(pre), s(uri)) not in self.espacos:
                    self.espacos.append((s(pre), s(uri)))
            elif tipo == 0x102:
                linha = struct.unpack_from("<I", b, o + 8)[0]
                ns, nome, ini, passo, n, i1, i2, i3 = struct.unpack_from("<IIHHHHHH", b, c)
                no = No(s(ns), s(nome), linha)
                no.indices = (i1, i2, i3)
                for i in range(n):
                    p = c + ini + i * passo
                    ans, anome, bruto, _, _, vt, dado = struct.unpack_from("<IIIHBBI", b, p)
                    texto = s(dado) if vt == TEXTO else s(bruto)
                    no.atributos.append(Atributo(s(ans), t[anome], resids[anome] if anome < len(resids) else None,
                                                 vt, dado, texto))
                if pilha:
                    pilha[-1].filhos.append(no)
                elif self.raiz is None:
                    self.raiz = no
                pilha.append(no)
            elif tipo == 0x103:
                pilha.pop()
            elif tipo == 0x104 and pilha:
                no = No(None, None)
                no.texto = s(struct.unpack_from("<I", b, c)[0]) or ""
                pilha[-1].filhos.append(no)
            o += tam
        if self.raiz is None:
            raise ErroApk("XML binário vazio")

    def gravar(self):
        # Os nomes de atributos com id vêm primeiro no pool, na ordem do mapa.
        ids = sorted({(a.resid, a.nome) for no in self.raiz.todos() for a in no.atributos if a.resid})
        textos, pos = [n for _, n in ids], {(n, r): i for i, (r, n) in enumerate(ids)}

        def idx(texto, resid=None):
            if texto is None:
                return 0xFFFFFFFF
            k = (texto, resid)
            if k not in pos:
                pos[k] = len(textos)
                textos.append(texto)
            return pos[k]

        corpo = bytearray()

        def no_xml(tipo, linha, ext):
            corpo.extend(struct.pack("<HHIII", tipo, 16, 16 + len(ext), linha, 0xFFFFFFFF) + ext)

        def escrever(no):
            if no.texto is not None:
                i = idx(no.texto)
                return no_xml(0x104, no.linha, struct.pack("<IHBBI", i, 8, 0, TEXTO, i))
            # O Android percorre os atributos esperando os ids em ordem crescente.
            atrs = sorted(no.atributos, key=lambda a: (a.resid is None, a.resid or 0))
            velhos, i123 = no.atributos, []
            for i in no.indices:  # posição (a partir de 1) de id, class e style
                i123.append(atrs.index(velhos[i - 1]) + 1 if 0 < i <= len(velhos) else 0)
            ext = struct.pack("<IIHHHHHH", idx(no.ns), idx(no.nome), 20, 20, len(atrs), *i123)
            for a in atrs:
                bruto = idx(a.texto)
                ext += struct.pack("<IIIHBBI", idx(a.ns), idx(a.nome, a.resid), bruto, 8, 0, a.tipo,
                                   bruto if a.tipo == TEXTO else a.dado)
            no_xml(0x102, no.linha, ext)
            for f in no.filhos:
                escrever(f)
            no_xml(0x103, no.linha, struct.pack("<II", idx(no.ns), idx(no.nome)))

        for pre, uri in self.espacos:
            no_xml(0x100, self.raiz.linha, struct.pack("<II", idx(pre), idx(uri)))
        escrever(self.raiz)
        for pre, uri in reversed(self.espacos):
            no_xml(0x101, self.raiz.linha, struct.pack("<II", idx(pre), idx(uri)))
        pool = Pool(textos, self.utf8).gravar()
        mapa = struct.pack("<HHI", 0x180, 8, 8 + 4 * len(ids)) + struct.pack(f"<{len(ids)}I", *(r for r, _ in ids))
        dados = pool + mapa + bytes(corpo)
        return struct.pack("<HHI", 3, 8, 8 + len(dados)) + dados


class Manifesto(XmlBinario):
    @property
    def pacote(self):
        return self.raiz.valor("package", None)

    def filho(self, nome):
        return next((f for f in self.raiz.filhos if f.nome == nome), None)

    @property
    def aplicacao(self):
        return self.filho("application")

    def lancadores(self):
        """As atividades (ou apelidos) com MAIN + LAUNCHER (ou LEANBACK)."""
        achados = []
        for no in self.aplicacao.filhos:
            if no.nome not in ("activity", "activity-alias"):
                continue
            for f in no.filhos:
                if f.nome != "intent-filter":
                    continue
                nomes = {x.valor("name") for x in f.filhos}
                if "android.intent.action.MAIN" in nomes and nomes & {"android.intent.category.LAUNCHER",
                                                                       "android.intent.category.LEANBACK_LAUNCHER"}:
                    achados.append(no)
                    break
        return achados

    def classe(self, nome):
        if nome.startswith("."):
            return self.pacote + nome
        return nome if "." in nome else f"{self.pacote}.{nome}"

    def atividade_principal(self):
        """O nome completo da classe que abre com o app."""
        for no in self.lancadores():
            return self.classe(no.valor("targetActivity") or no.valor("name") or "")
        return None

    def renomear_pacote(self, novo):
        velho = self.pacote

        def trocar(t):
            return novo + t[len(velho):] if t == velho or t.startswith(velho + ".") else t

        for no in self.raiz.todos():
            for a in no.atributos:
                if a.tipo != TEXTO or not a.texto or a.ns != ANDROID_NS:
                    continue
                if no.nome in COM_CLASSE and a.nome in DE_CLASSE:
                    a.texto = self.classe(a.texto)
                elif a.nome == "authorities":
                    a.texto = ";".join(trocar(x) for x in a.texto.split(";"))
                elif a.nome in ("permission", "readPermission", "writePermission", "taskAffinity"):
                    a.texto = trocar(a.texto)
                elif a.nome == "name" and no.nome.startswith(("permission", "uses-permission")):
                    a.texto = trocar(a.texto)
        self.raiz.por("package", novo, ns=None)
        return velho

    def rotular(self, nome):
        for no in [self.aplicacao, *self.lancadores()]:
            no.por("label", nome)

    def versao(self, texto, codigo=None):
        self.raiz.por("versionName", texto)
        if codigo:
            self.raiz.por("versionCode", codigo, INTEIRO)

    def orientar(self, valor):
        for no in self.lancadores():
            alvo = no.valor("targetActivity")
            nos = [no] if not alvo else [n for n in self.aplicacao.filhos if n.valor("name") == alvo] or [no]
            for n in nos:
                n.por("screenOrientation", valor, INTEIRO)

    def permitir(self, nome):
        if not any(f.nome == "uses-permission" and f.valor("name") == nome for f in self.raiz.filhos):
            no = No(None, "uses-permission")
            no.por("name", nome)
            self.raiz.filhos.insert(0, no)

    def sdk_minimo(self, minimo):
        """Só assinatura v2: o Android 6 e anteriores não a conhecem."""
        no = self.filho("uses-sdk")
        if no is None:
            no = No(None, "uses-sdk")
            self.raiz.filhos.insert(0, no)
        atual = no.valor("minSdkVersion")
        if not isinstance(atual, int) or atual < minimo:
            no.por("minSdkVersion", minimo, INTEIRO)


# ─── tabela de recursos ─────────────────────────────────────────────────────


PLURAIS = {0x01000004: "other", 0x01000005: "zero", 0x01000006: "one", 0x01000007: "two", 0x01000008: "few", 0x01000009: "many"}


def lingua_de(cfg):
    """A língua de uma configuração de recursos (CFG vem sem o tamanho), como pt-BR, ou None."""
    def abre(a, b, base):
        if a & 0x80:  # três letras em 16 bits
            return "".join(chr(base + x) for x in (b & 0x1F, b >> 5 | (a & 3) << 3, a >> 2 & 0x1F))
        return bytes((a, b)).decode("latin-1").strip("\0")
    li = abre(cfg[4], cfg[5], ord("a"))
    if not li:
        return None
    escrita, pais = cfg[32:36].decode("latin-1").strip("\0"), abre(cfg[6], cfg[7], ord("0"))
    return "-".join(filter(None, (li, escrita, pais)))


def rotulo_de(cfg):
    """O resto da configuração, só para uma pessoa distinguir (v26, land, sw600dp…)."""
    r = []
    def u16(o):
        return struct.unpack_from("<H", cfg, o)[0] if len(cfg) >= o + 2 else 0
    if u16(0):
        r.append(f"mcc{u16(0)}")
    if len(cfg) > 8 and cfg[8]:
        r.append({1: "port", 2: "land"}.get(cfg[8], f"o{cfg[8]}"))
    if u16(10):
        r.append(f"{u16(10)}dpi")
    if u16(26):
        r.append(f"sw{u16(26)}dp")
    if u16(28):
        r.append(f"w{u16(28)}dp")
    if u16(20):
        r.append(f"v{u16(20)}")
    return "-".join(r)


class Tabela:
    """resources.arsc: o suficiente para trocar textos, o pacote e o ícone."""

    def __init__(self, b):
        self.b = bytearray(b)
        tipo, self.tcab, _ = struct.unpack_from("<HHI", self.b, 0)
        if tipo != 2:
            raise ErroApk("resources.arsc inválido")
        self.pool, self.tam_pool = Pool.ler(self.b, self.tcab)

    def _pacotes(self):
        o = self.tcab + self.tam_pool
        while o + 8 <= len(self.b):
            tipo, tcab, tam = struct.unpack_from("<HHI", self.b, o)
            if tam < 8:
                break
            if tipo == 0x200:
                yield o, tcab, tam
            o += tam

    def pacotes(self):
        return [bytes(self.b[o + 12:o + 268]).decode("utf-16-le").split("\0")[0] for o, _, _ in self._pacotes()]

    def renomear_pacote(self, velho, novo):
        if len(novo) > 127:
            raise ErroApk("nome de pacote longo demais")
        n = 0
        for o, _, _ in self._pacotes():
            if bytes(self.b[o + 12:o + 268]).decode("utf-16-le").split("\0")[0] == velho:
                self.b[o + 12:o + 268] = novo.encode("utf-16-le").ljust(256, b"\0")
                n += 1
        return n

    def trocar_textos(self, mapa):
        n = 0
        for i, t in enumerate(self.pool.textos):
            if t in mapa:
                self.pool.textos[i] = mapa[t]
                n += 1
        return n

    def _entradas(self, resid):
        """(posição do deslocamento, largura, valor textual) de RESID em cada configuração."""
        pid, tid, eid = resid >> 24, resid >> 16 & 0xFF, resid & 0xFFFF
        for o, tcab, tam in self._pacotes():
            if struct.unpack_from("<I", self.b, o + 8)[0] != pid:
                continue
            q, fim = o + tcab, o + tam
            while q + 8 <= fim:
                tipo, tc, tm = struct.unpack_from("<HHI", self.b, q)
                if tm < 8:
                    break
                if tipo == 0x201 and self.b[q + 8] == tid:
                    marca = self.b[q + 9]
                    n, ini = struct.unpack_from("<II", self.b, q + 12)
                    pos = None
                    if marca & 1:  # esparsa: pares (índice, deslocamento / 4)
                        for i in range(n):
                            ix, d = struct.unpack_from("<HH", self.b, q + tc + 4 * i)
                            if ix == eid:
                                pos = (None, 0, d * 4)
                    elif eid < n:
                        if marca & 2:
                            d = struct.unpack_from("<H", self.b, q + tc + 2 * eid)[0]
                            pos = None if d == 0xFFFF else (q + tc + 2 * eid, 2, d * 4)
                        else:
                            d = struct.unpack_from("<I", self.b, q + tc + 4 * eid)[0]
                            pos = None if d == 0xFFFFFFFF else (q + tc + 4 * eid, 4, d)
                    if pos:
                        e = q + ini + pos[2]
                        tam_e, flags = struct.unpack_from("<HH", self.b, e)
                        valor = None
                        if flags & 8:  # entrada compacta
                            if flags >> 8 == TEXTO:
                                valor = self.pool.textos[struct.unpack_from("<I", self.b, e + 4)[0]]
                        elif not flags & 1 and self.b[e + tam_e + 3] == TEXTO:
                            valor = self.pool.textos[struct.unpack_from("<I", self.b, e + tam_e + 4)[0]]
                        yield pos[0], pos[1], valor
                q += tm

    def _tipos(self):
        """(id do pacote, id do tipo, nome do tipo, configuração, onde começa) de cada bloco de valores."""
        for o, tcab, tam in self._pacotes():
            pid = struct.unpack_from("<I", self.b, o + 8)[0]
            nomes = Pool.ler(self.b, o + struct.unpack_from("<I", self.b, o + 268)[0])[0].textos
            antes = struct.unpack_from("<I", self.b, o + 284)[0] if tcab >= 288 else 0
            q, fim = o + tcab, o + tam
            while q + 8 <= fim:
                tipo, _, tm = struct.unpack_from("<HHI", self.b, q)
                if tm < 8:
                    break
                if tipo == 0x201:
                    tid = self.b[q + 8]
                    n = struct.unpack_from("<I", self.b, q + 20)[0]
                    nome = nomes[tid - 1 - antes] if 0 < tid - antes <= len(nomes) else ""
                    yield pid, tid, nome, bytes(self.b[q + 24:q + 20 + n]), q
                q += tm

    def _posicoes(self, q):
        """(número da entrada, onde ela está) do bloco em Q."""
        tc = struct.unpack_from("<H", self.b, q + 2)[0]
        marca, (n, ini) = self.b[q + 9], struct.unpack_from("<II", self.b, q + 12)
        for i in range(n):
            if marca & 1:
                eid, d = struct.unpack_from("<HH", self.b, q + tc + 4 * i)
                yield eid, q + ini + 4 * d
            elif marca & 2:
                d = struct.unpack_from("<H", self.b, q + tc + 2 * i)[0]
                if d != 0xFFFF:
                    yield i, q + ini + 4 * d
            else:
                d = struct.unpack_from("<I", self.b, q + tc + 4 * i)[0]
                if d != 0xFFFFFFFF:
                    yield i, q + ini + d

    def textos(self):
        """(pacote, tipo, entrada, configuração, língua ou None, [(parte, onde está o número do texto, número)]) dos textos, plurais e listas."""
        for pid, tid, nome, cfg, q in self._tipos():
            if nome not in ("string", "plurals", "array"):
                continue
            lingua, rotulo = lingua_de(cfg), rotulo_de(cfg)
            for eid, e in self._posicoes(q):
                tam_e, flags = struct.unpack_from("<HH", self.b, e)
                itens = []
                if flags & 8:
                    if flags >> 8 == TEXTO:
                        itens.append((None, e + 4))
                elif flags & 1:
                    for k in range(struct.unpack_from("<I", self.b, e + 12)[0]):
                        p = e + tam_e + 12 * k
                        if self.b[p + 7] == TEXTO:
                            ident = struct.unpack_from("<I", self.b, p)[0]
                            itens.append((PLURAIS.get(ident, ident & 0xFFFF), p + 8))
                elif self.b[e + tam_e + 3] == TEXTO:
                    itens.append((None, e + tam_e + 4))
                if itens:
                    yield pid, tid, eid, rotulo, lingua, [(parte, p, struct.unpack_from("<I", self.b, p)[0]) for parte, p in itens]

    def nomes(self):
        """{(pacote, tipo, entrada): "string/app_name"}. Quando os nomes foram apagados, não há o que dizer."""
        r, pools = {}, {}
        for o, _, _ in self._pacotes():
            pid = struct.unpack_from("<I", self.b, o + 8)[0]
            pools[pid] = Pool.ler(self.b, o + struct.unpack_from("<I", self.b, o + 276)[0])[0].textos
        vezes = {}
        for pid, tid, tipo, _, q in self._tipos():
            if tipo not in ("string", "plurals", "array"):
                continue
            for eid, e in self._posicoes(q):
                tam_e, flags = struct.unpack_from("<HH", self.b, e)
                k = tam_e if flags & 8 else struct.unpack_from("<I", self.b, e + 4)[0]
                if k < len(pools[pid]) and (pid, tid, eid) not in r:
                    r[pid, tid, eid] = n = f"{tipo}/{pools[pid][k]}"
                    vezes[n] = vezes.get(n, 0) + 1
        return {k: n for k, n in r.items() if vezes[n] == 1}

    def arquivos(self, resid):
        return [v for _, _, v in self._entradas(resid) if v]

    def so_imagens(self, resid):
        """Tira de RESID as versões em XML (ícone adaptável), se houver em imagem."""
        ent = list(self._entradas(resid))
        if not any(v and not v.endswith(".xml") for _, _, v in ent):
            return 0
        n = 0
        for pos, larg, v in ent:
            if v and v.endswith(".xml") and pos is not None:
                self.b[pos:pos + larg] = b"\xff" * larg
                n += 1
        return n

    def gravar(self):
        novo = self.pool.gravar()
        resto = bytes(self.b[self.tcab + self.tam_pool:])
        cab = bytearray(self.b[:self.tcab])
        struct.pack_into("<I", cab, 4, self.tcab + len(novo) + len(resto))
        return bytes(cab) + novo + resto


# ─── zip ────────────────────────────────────────────────────────────────────

# O que o Android ou o motor do jogo lê direto do APK fica sem compressão.
SEM_COMPRESSAO = (".jpg", ".jpeg", ".png", ".gif", ".wav", ".mp2", ".mp3", ".ogg", ".aac", ".mpg", ".mpeg", ".mid",
                  ".midi", ".smf", ".jet", ".rtttl", ".imy", ".xmf", ".mp4", ".m4a", ".m4v", ".3gp", ".3gpp", ".3g2",
                  ".3gpp2", ".amr", ".awb", ".wma", ".wmv", ".webp", ".webm", ".opus", ".mkv", ".zip", ".love", ".rpa",
                  ".arsc")
LIMITE = 0xFFFF0000


class EscritorApk:
    """Escreve um APK: copia entradas de outro sem recomprimir e alinha as novas."""

    def __init__(self, caminho):
        self.f = open(caminho, "wb")
        self.entradas, self.nomes = [], set()

    def _cabeca(self, nome, metodo, crc, comp, tam, flags, alinhar):
        n = nome.encode("utf-8")
        if any(c > 0x7F for c in n):
            flags |= 0x800
        ini = self.f.tell()
        if ini > LIMITE:
            raise ErroApk("o APK passaria de 4 GB: o Android não aceita")
        extra = b""
        if alinhar > 1:
            falta = -(ini + 30 + len(n) + 6) % alinhar
            extra = struct.pack("<HHH", 0xD935, 2 + falta, alinhar) + b"\0" * falta
        self.f.write(struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, flags, metodo, 0, 0x21, crc, comp, tam, len(n), len(extra))
                     + n + extra)
        self.nomes.add(nome)
        self.entradas.append([n, metodo, crc, comp, tam, flags, ini])

    @staticmethod
    def _alinhamento(nome, metodo):
        if metodo != 0:
            return 1
        return 16384 if nome.startswith("lib/") and nome.endswith(".so") else 4

    def copiar(self, z, info, nome=None):
        """Copia INFO do zip Z (zipfile aberto) como NOME, com os bytes comprimidos que ele já tem."""
        nome = nome or info.filename
        z.fp.seek(info.header_offset)
        cab = z.fp.read(30)
        if cab[:4] != b"PK\x03\x04":
            raise ErroApk(f"{info.filename}: entrada corrompida")
        nn, ne = struct.unpack_from("<HH", cab, 26)
        z.fp.seek(info.header_offset + 30 + nn + ne)
        self._cabeca(nome, info.compress_type, info.CRC, info.compress_size, info.file_size,
                     info.flag_bits & 0x800, self._alinhamento(nome, info.compress_type))
        resta = info.compress_size
        while resta:
            d = z.fp.read(min(resta, 1 << 20))
            if not d:
                raise ErroApk(f"{info.filename}: entrada truncada")
            self.f.write(d)
            resta -= len(d)

    def por(self, nome, origem, comprimir=None):
        """Põe ORIGEM (bytes ou caminho) como NOME."""
        if nome in self.nomes:
            return
        if comprimir is None:
            comprimir = not nome.lower().endswith(SEM_COMPRESSAO)
        if isinstance(origem, (bytes, bytearray)):
            dados = bytes(origem)
            crc, tam = zlib.crc32(dados), len(dados)
            metodo = 0
            if comprimir and tam > 32:
                c = zlib.compressobj(6, zlib.DEFLATED, -15)
                d = c.compress(dados) + c.flush()
                if len(d) < tam:
                    dados, metodo = d, 8
            self._cabeca(nome, metodo, crc, len(dados), tam, 0, self._alinhamento(nome, metodo))
            self.f.write(dados)
            return
        # Arquivo grande: passa em pedaços e o cabeçalho é corrigido no fim.
        metodo = 8 if comprimir else 0
        self._cabeca(nome, metodo, 0, 0, 0, 0, self._alinhamento(nome, metodo))
        ini, crc, tam, comp = self.entradas[-1][6], 0, 0, 0
        c = zlib.compressobj(6, zlib.DEFLATED, -15) if comprimir else None
        with open(origem, "rb") as src:
            while True:
                d = src.read(1 << 20)
                if not d:
                    break
                crc, tam = zlib.crc32(d, crc), tam + len(d)
                if c:
                    d = c.compress(d)
                comp += len(d)
                self.f.write(d)
        if c:
            d = c.flush()
            comp += len(d)
            self.f.write(d)
        if tam > LIMITE:
            raise ErroApk(f"{nome}: maior que 4 GB")
        fim = self.f.tell()
        self.f.seek(ini + 14)
        self.f.write(struct.pack("<III", crc, comp, tam))
        self.f.seek(fim)
        self.entradas[-1][2:5] = [crc, comp, tam]

    def fechar(self):
        ini = self.f.tell()
        if len(self.entradas) > 0xFFFE:
            raise ErroApk(f"{len(self.entradas)} arquivos: um APK aceita até 65534")
        for n, metodo, crc, comp, tam, flags, pos in self.entradas:
            self.f.write(struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, flags, metodo, 0, 0x21, crc, comp, tam,
                                     len(n), 0, 0, 0, 0, 0, pos) + n)
        tam_dir = self.f.tell() - ini
        if ini + tam_dir > LIMITE:
            raise ErroApk("o APK passaria de 4 GB: o Android não aceita")
        self.f.write(struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(self.entradas), len(self.entradas), tam_dir, ini, 0))
        self.f.close()

    def abortar(self):
        self.f.close()


ASSINATURA_V1 = re.compile(r"META-INF/([^/]+\.(SF|RSA|DSA|EC)|MANIFEST\.MF)$", re.I)


def entradas_cruas(b):
    """As entradas do diretório central como o Android as lê, sem as conferências do zipfile.

    Devolve [(nome, método, crc, comprimido, tamanho, flags, posição dos dados)].
    """
    fim = b.rfind(b"PK\5\6", max(0, len(b) - 70000))
    if fim < 0:
        raise ErroApk("zip sem o fim do diretório")
    n, _, o = struct.unpack_from("<HII", b, fim + 10)
    r = []
    for _ in range(n):
        if b[o:o + 4] != b"PK\1\2":
            break
        flags, metodo, _, _, crc, comp, tam, nn, ne, nc = struct.unpack_from("<HHHHIIIHHH", b, o + 8)
        pos = struct.unpack_from("<I", b, o + 42)[0]
        nome = bytes(b[o + 46:o + 46 + nn]).decode("utf-8", "replace")
        ln, le = struct.unpack_from("<HH", b, pos + 26)
        r.append((nome, metodo, crc, comp, tam, flags, pos + 30 + ln + le))
        o += 46 + nn + ne + nc
    return r


def disfarcado(caminho):
    """True se o zip usa truques que o Android ignora e as ferramentas não: senha falsa, método inventado."""
    with open(caminho, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        try:
            return any(fl & 1 or m not in (0, 8) for _, m, _, _, _, fl, _ in entradas_cruas(b))
        except (ErroApk, struct.error):
            return False


def limpar(orig, dest):
    """Regrava o APK com um zip comum. Devolve quantas entradas estavam disfarçadas."""
    ruins = 0
    with open(orig, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        w = EscritorApk(dest)
        for nome, metodo, _, comp, tam, flags, pos in entradas_cruas(b):
            if nome.endswith("/") or nome in w.nomes or not nome:
                continue
            ruins += bool(flags & 1 or metodo not in (0, 8))
            # Método que não existe: o Android lê como "sem compressão".
            d = bytes(b[pos:pos + (comp if metodo == 8 else tam)])
            if metodo == 8:
                d = zlib.decompressobj(-15).decompress(d)
            w.por(nome, d, metodo == 8)
        w.fechar()
    return ruins


def refazer(orig, dest, chave, por=None, manifesto=None, tirar=()):
    """Copia o APK ORIG para DEST pondo as entradas POR ({nome: bytes ou caminho}) e assina com CHAVE.

    Um valor (dado, comprimir) escolhe a compressão. MANIFESTO recebe o Manifesto e o edita.
    """
    por = dict(por or {})
    with zipfile.ZipFile(orig) as z:
        if manifesto:
            m = Manifesto(z.read("AndroidManifest.xml"))
            manifesto(m)
            por["AndroidManifest.xml"] = m.gravar()
        w = EscritorApk(dest + ".parcial")
        try:
            for i in z.infolist():
                n = i.filename
                if n.endswith("/") or n in w.nomes or ASSINATURA_V1.match(n) or n.startswith(tuple(tirar)):
                    continue
                if n in por:
                    d = por.pop(n)
                    w.por(n, *(d if isinstance(d, tuple) else (d, i.compress_type != 0)))
                else:
                    w.copiar(z, i)
            for n, d in por.items():
                w.por(n, *(d if isinstance(d, tuple) else (d,)))
            w.fechar()
        except BaseException:
            w.abortar()
            os.remove(dest + ".parcial")
            raise
    os.replace(dest + ".parcial", dest)
    assinar(dest, chave)


def injetar(orig, dest, chave, biblioteca, dex, abi="arm64-v8a"):
    """O mesmo APK com BIBLIOTECA (lib*.so) carregada ao abrir, por um ContentProvider que vem em DEX."""
    nome = os.path.basename(biblioteca)[3:-3]
    with zipfile.ZipFile(orig) as z:
        nomes = z.namelist()
        # Se as outras .so estão sem compressão, o app as lê de dentro do APK: esta também.
        soltas = [i for i in z.infolist() if i.filename.startswith("lib/") and i.filename.endswith(".so")]
        cru = bool(soltas) and all(i.compress_type == 0 for i in soltas)
    n = 2
    while f"classes{n}.dex" in nomes:
        n += 1

    def por_provedor(m):
        no = No(None, "provider")
        no.por("name", "org.trecompi.injetor.Inicio")
        no.por("exported", False, BOOLEANO)
        no.por("authorities", f"{m.pacote}.trecompi.{nome}")
        no.por("initOrder", 1000, INTEIRO)
        m.aplicacao.filhos.append(no)
        m.sdk_minimo(MIN_SDK_V2)
        m.permitir("android.permission.WRITE_EXTERNAL_STORAGE")

    refazer(orig, dest, chave, {f"classes{n}.dex": dex, f"lib/{abi}/{os.path.basename(biblioteca)}": (biblioteca, not cru)}, por_provedor)


# ─── chave e assinatura ─────────────────────────────────────────────────────


def _der(tag, *partes):
    corpo = b"".join(partes)
    n = len(corpo)
    if n < 0x80:
        return bytes((tag, n)) + corpo
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes((tag, 0x80 | len(b))) + b + corpo


def _int(n):
    return _der(2, n.to_bytes(n.bit_length() // 8 + 1, "big"))


RSA_OID = _der(6, bytes.fromhex("2a864886f70d010101"))
RSA_SHA256 = _der(0x30, _der(6, bytes.fromhex("2a864886f70d01010b")), _der(5))
SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _primo(bits):
    pequenos = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]
    while True:
        n = secrets.randbits(bits) | 3 << bits - 2 | 1
        if any(n % p == 0 for p in pequenos):
            continue
        d, s = n - 1, 0
        while d % 2 == 0:
            d, s = d // 2, s + 1
        for _ in range(24):
            x = pow(secrets.randbelow(n - 3) + 2, d, n)
            if x in (1, n - 1):
                continue
            for _ in range(s - 1):
                x = x * x % n
                if x == n - 1:
                    break
            else:
                break
        else:
            return n


class Chave:
    """Um par RSA-2048 e o certificado dele, autoassinado."""

    def __init__(self, n, d, cert):
        self.n, self.d, self.cert = n, d, cert
        self.tam = (n.bit_length() + 7) // 8

    @classmethod
    def criar(cls, nome="Trecompi Studio (chave deste aparelho)"):
        e = 65537
        while True:
            p, q = _primo(1024), _primo(1024)
            fi = (p - 1) * (q - 1)
            if p != q and fi % e:
                break
        n = p * q
        k = cls(n, pow(e, -1, fi), b"")
        agora = time.gmtime()
        dn = _der(0x30, _der(0x31, _der(0x30, _der(6, bytes.fromhex("550403")), _der(12, nome.encode()))))
        datas = _der(0x30, _der(0x18, time.strftime("%Y%m%d000000Z", time.gmtime(time.time() - 86400)).encode()),
                     _der(0x18, f"{agora.tm_year + 40}0101000000Z".encode()))
        tbs = _der(0x30, _der(0xA0, _int(2)), _int(secrets.randbits(63) | 1), RSA_SHA256, dn, datas, dn, k.spki())
        k.cert = _der(0x30, tbs, RSA_SHA256, _der(3, b"\0", k.assinar(tbs)))
        return k

    def spki(self):
        return _der(0x30, _der(0x30, RSA_OID, _der(5)), _der(3, b"\0", _der(0x30, _int(self.n), _int(65537))))

    def assinar(self, dados):
        t = SHA256_INFO + hashlib.sha256(dados).digest()
        m = b"\0\x01" + b"\xff" * (self.tam - len(t) - 3) + b"\0" + t
        return pow(int.from_bytes(m, "big"), self.d, self.n).to_bytes(self.tam, "big")

    @classmethod
    def do_aparelho(cls, caminho):
        """A chave guardada em CAMINHO, criada se faltar (só o dono lê)."""
        try:
            with open(caminho) as f:
                c = json.load(f)
            return cls(int(c["n"], 16), int(c["d"], 16), bytes.fromhex(c["cert"]))
        except (OSError, ValueError, KeyError):
            pass
        k = cls.criar()
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        fd = os.open(caminho + ".novo", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"n": f"{k.n:x}", "d": f"{k.d:x}", "cert": k.cert.hex()}, f)
        os.replace(caminho + ".novo", caminho)
        return k


def _pref(b):
    return struct.pack("<I", len(b)) + b


def _fim_do_zip(f):
    f.seek(0, 2)
    tam = f.tell()
    f.seek(max(0, tam - 65557))
    cauda = f.read()
    i = cauda.rfind(b"PK\x05\x06")
    if i < 0:
        raise ErroApk("zip sem fim de diretório")
    eocd = tam - len(cauda) + i
    return eocd, struct.unpack_from("<I", cauda, i + 16)[0], cauda[i:]


def assinar(caminho, chave):
    """Assina o APK no lugar com o esquema v2 (Android 7 ou mais novo)."""
    with open(caminho, "r+b") as f:
        eocd, dir_ini, fim = _fim_do_zip(f)
        # Tira um bloco de assinatura que já exista.
        f.seek(max(0, dir_ini - 24))
        pe = f.read(24)
        ini_bloco = dir_ini
        if pe[8:] == b"APK Sig Block 42":
            ini_bloco = dir_ini - 8 - struct.unpack_from("<Q", pe)[0]
        f.seek(dir_ini)
        diretorio = f.read(eocd - dir_ini)
        f.seek(0)
        resumos, resta = [], ini_bloco
        while resta:
            d = f.read(min(resta, 1 << 20))
            resta -= len(d)
            resumos.append(hashlib.sha256(b"\xa5" + _pref(d)).digest())
        fim = fim[:16] + struct.pack("<I", ini_bloco) + fim[20:]
        for parte in (diretorio, fim):
            for i in range(0, len(parte), 1 << 20):
                resumos.append(hashlib.sha256(b"\xa5" + _pref(parte[i:i + (1 << 20)])).digest())
        resumo = hashlib.sha256(b"\x5a" + struct.pack("<I", len(resumos)) + b"".join(resumos)).digest()
        alg = struct.pack("<I", 0x0103)  # RSA PKCS#1 v1.5 com SHA-256
        assinado = (_pref(_pref(alg + _pref(resumo))) + _pref(_pref(chave.cert)) + _pref(b""))
        signatario = _pref(assinado) + _pref(_pref(alg + _pref(chave.assinar(assinado)))) + _pref(chave.spki())
        v2 = _pref(_pref(signatario))
        pares = struct.pack("<QI", 4 + len(v2), 0x7109871A) + v2
        # O bloco completa 4096 para não desalinhar nada depois dele.
        sobra = -(ini_bloco + 8 + len(pares) + 12 + 24) % 4096
        pares += struct.pack("<QI", 4 + sobra, 0x42726577) + b"\0" * sobra
        tam = struct.pack("<Q", len(pares) + 24)
        bloco = tam + pares + tam + b"APK Sig Block 42"
        f.seek(ini_bloco)
        f.write(bloco + diretorio + fim[:16] + struct.pack("<I", ini_bloco + len(bloco)) + fim[20:])
        f.truncate()


def conferir(caminho, sem_codigo=False):
    """Lê o APK inteiro (CRC de tudo) e confere o que o Android exige. Devolve o manifesto."""
    with zipfile.ZipFile(caminho) as z:
        ruim = z.testzip()
        if ruim:
            raise ErroApk(f"{ruim}: conteúdo corrompido")
        nomes = z.namelist()
        if len(nomes) != len(set(nomes)):
            raise ErroApk("há nomes repetidos no APK")
        if "AndroidManifest.xml" not in nomes:
            raise ErroApk("sem AndroidManifest.xml")
        m = Manifesto(z.read("AndroidManifest.xml"))
        if not m.pacote:
            raise ErroApk("manifesto sem o nome do pacote")
        tem_codigo = m.aplicacao is not None and m.aplicacao.valor("hasCode") != 0
        if "classes.dex" not in nomes and tem_codigo and not sem_codigo:
            raise ErroApk("sem classes.dex")
        if "resources.arsc" in nomes:
            i = z.getinfo("resources.arsc")
            alvo = m.filho("uses-sdk")
            alvo = alvo.valor("targetSdkVersion") if alvo is not None else None
            if i.compress_type != 0 and isinstance(alvo, int) and alvo >= 30:
                raise ErroApk("resources.arsc comprimido: o Android 11+ recusa")
    return m


def assinado(caminho):
    """True se o APK tem um bloco de assinatura (v2 ou mais novo) ou a assinatura v1."""
    with open(caminho, "rb") as f:
        _, dir_ini, _ = _fim_do_zip(f)
        f.seek(max(0, dir_ini - 16))
        if f.read(16) == b"APK Sig Block 42":
            return True
    with zipfile.ZipFile(caminho) as z:
        return any(n.startswith("META-INF/") and n.endswith((".RSA", ".DSA", ".EC")) for n in z.namelist())
