"""Os textos dos jogos feitos com o Godot 3 e 4.

O próprio Godot troca os textos da tela pela tradução da língua em que abriu. A mesa junta os textos das cenas e dos scripts numa
tradução nova, registra-a nas opções do projeto e faz o jogo abrir nela. As cenas e a lógica ficam como estão."""
import hashlib
import os
import re
import struct
import subprocess

import formatos
import textos
from formatos import u32
from nucleo import achar
from textos_jogos import Jogo
from textos_pacotes import Dentro

# As sequências do smaz (Salvatore Sanfilippo, BSD), com que o Godot encolhe os textos.
_SMAZ = (
    ' ', 'the', 'e', 't', 'a', 'of', 'o', 'and', 'i', 'n', 's', 'e ', 'r', ' th', ' t', 'in', 'he', 'th',
    'h', 'he ', 'to', '\r\n', 'l', 's ', 'd', ' a', 'an', 'er', 'c', ' o', 'd ', 'on', ' of', 're', 'of ', 't ',
    ', ', 'is', 'u', 'at', '   ', 'n ', 'or', 'which', 'f', 'm', 'as', 'it', 'that', '\n', 'was', 'en', '  ', ' w',
    'es', ' an', ' i', '\r', 'f ', 'g', 'p', 'nd', ' s', 'nd ', 'ed ', 'w', 'ed', 'http://', 'for', 'te', 'ing', 'y ',
    'The', ' c', 'ti', 'r ', 'his', 'st', ' in', 'ar', 'nt', ',', ' to', 'y', 'ng', ' h', 'with', 'le', 'al', 'to ',
    'b', 'ou', 'be', 'were', ' b', 'se', 'o ', 'ent', 'ha', 'ng ', 'their', '"', 'hi', 'from', ' f', 'in ', 'de', 'ion',
    'me', 'v', '.', 've', 'all', 're ', 'ri', 'ro', 'is ', 'co', 'f t', 'are', 'ea', '. ', 'her', ' m', 'er ', ' p',
    'es ', 'by', 'they', 'di', 'ra', 'ic', 'not', 's, ', 'd t', 'at ', 'ce', 'la', 'h ', 'ne', 'as ', 'tio', 'on ', 'n t',
    'io', 'we', ' a ', 'om', ', a', 's o', 'ur', 'li', 'll', 'ch', 'had', 'this', 'e t', 'g ', 'e\r\n', ' wh', 'ere', ' co',
    'e o', 'a ', 'us', ' d', 'ss', '\n\r\n', '\r\n\r', '="', ' be', ' e', 's a', 'ma', 'one', 't t', 'or ', 'but', 'el', 'so',
    'l ', 'e s', 's,', 'no', 'ter', ' wa', 'iv', 'ho', 'e a', ' r', 'hat', 's t', 'ns', 'ch ', 'wh', 'tr', 'ut', '/',
    'have', 'ly ', 'ta', ' ha', ' on', 'tha', '-', ' l', 'ati', 'en ', 'pe', ' re', 'there', 'ass', 'si', ' fo', 'wa', 'ec',
    'our', 'who', 'its', 'z', 'fo', 'rs', '>', 'ot', 'un', '<', 'im', 'th ', 'nc', 'ate', '><', 'ver', 'ad', ' we',
    'ly', 'ee', ' n', 'id', ' cl', 'ac', 'il', '</', 'rt', ' wi', 'div', 'e, ', ' it', 'whi', ' ma', 'ge', 'x', 'e c',
    'men', '.com',
)
_NOVA = "zz_traducao.po"
_LOCAL = re.compile(r"(?:^|[._/-])([a-z]{2,3}(?:[_-][A-Za-z]{2,4})?)\.(?:translation|po|mo)$")
_CAMINHO = re.compile(r"^(?:res|uid|user|local|https?)://|^[\w./-]+/[\w./-]+$|^[\w-]+\.\w{2,5}$")


class DentroDoPck(Dentro):
    """O pacote de um jogo Godot, solto ou no fim do programa dele."""

    def abrir(self):
        self.k = formatos.Pck(self.caminho)
        self.nomes = list(self.k.arquivos)

    def ler(self, n):
        return self.k.ler(n)

    def tamanho(self, n):
        return self.k.arquivos[n][1]

    def refazer(self, mudou, dest):
        k, novos = self.k, []
        nomes = self.nomes + [n for n in mudou if n not in k.arquivos]
        crus = [(("res://" if k.com_res else "") + n).encode() for n in nomes]
        crus = [c + bytes(-len(c) % 4) for c in crus]
        with open(self.caminho, "rb") as de, open(dest, "wb") as para:
            def copiar(ini, n):
                de.seek(ini)
                while n and (b := de.read(min(n, 1 << 20))):
                    para.write(b)
                    n -= len(b)

            def alinhar():
                para.write(bytes(-(para.tell() - k.ini) % 32))
            copiar(0, k.ini)
            cab = b"GDPC" + struct.pack("<4I", k.formato, *k.motor)
            por_arquivo = 4 + 8 + 8 + 16 + (4 if k.formato >= 2 else 0)
            indice = 4 + sum(por_arquivo + len(c) for c in crus)
            para.write(cab + bytes((12 if k.formato >= 2 else 0) + (8 if k.formato >= 3 else 0) + 64 + (indice if k.formato < 3 else 0)))
            alinhar()
            base = para.tell()
            for n in nomes:
                pos = para.tell()
                if n in mudou:
                    b = mudou[n]
                    if isinstance(b, str):
                        with open(b, "rb") as f:
                            b = f.read()
                    para.write(b)
                    novos.append((pos, len(b), hashlib.md5(b).digest(), 0))
                else:
                    ini, tam, md5, fl = k.arquivos[n]
                    # O cifrado ocupa mais que o tamanho dele: vai até onde começa o seguinte.
                    seguinte = min((v[0] for v in k.arquivos.values() if v[0] > ini), default=k.fim) if fl & 1 else ini + tam
                    copiar(ini, seguinte - ini)
                    novos.append((pos, tam, md5, fl))
                alinhar()
            onde = para.tell()
            zero = k.ini if k.formato == 1 else base
            i = struct.pack("<I", len(nomes)) + b"".join(
                struct.pack("<I", len(c)) + c + struct.pack("<QQ", p - zero, t) + m + (struct.pack("<I", fl) if k.formato >= 2 else b"") for c, (p, t, m, fl) in zip(crus, novos))
            if k.formato >= 3:
                para.write(i)
            if k.ini:
                para.write(struct.pack("<Q", para.tell() - k.ini) + b"GDPC")
            para.seek(k.ini + 20)
            if k.formato >= 2:
                para.write(struct.pack("<IQ", k.flags, base - (k.ini if k.formato >= 3 or k.flags & 2 or k.somou else 0)))
            if k.formato >= 3:
                para.write(struct.pack("<Q", onde - k.ini))
            else:
                para.seek(64, 1)
                para.write(i)


def _zstd(b):
    if not achar("zstd"):
        raise formatos.Erro("falta o zstd")
    p = subprocess.run([achar("zstd"), "-dcq"], input=b, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300)
    return p.stdout


def aberto(b):
    """O recurso B sem a compressão dele."""
    if b[:4] != b"RSCC":
        return b
    modo, bloco, total = struct.unpack_from("<3I", b, 4)
    if modo != 2:
        raise formatos.Erro("recurso comprimido de um jeito que não sei abrir")
    n = total // bloco + 1
    tams, p, r = struct.unpack_from(f"<{n}I", b, 16), 16 + 4 * n, []
    for t in tams:
        r.append(_zstd(b[p:p + t]) if t else b"")
        p += t
    r = b"".join(r)[:total]
    if len(r) != total:
        raise formatos.Erro("recurso danificado")
    return r


def _valores(b, tipo, nulo):
    """Os textos que B guarda como valor: o tipo, o tamanho e as letras."""
    for m in re.finditer(re.escape(struct.pack("<I", tipo)), b):
        n = u32(b, m.end()) if m.end() + 4 <= len(b) else 0
        t = b[m.end() + 4:m.end() + 4 + n]
        if 1 < n < 65536 and len(t) == n and (not nulo or t[-1] == 0) and b"\0" not in t[:-1]:
            try:
                yield t.rstrip(b"\0").decode()
            except UnicodeDecodeError:
                continue


_TEXTUAL = re.compile(r'(?:=\s*|\[\s*|,\s*)"((?:\\.|[^"\\])*)"')
_DO_GD = re.compile(r'(?m)^[^#"\']*|#[^\n]*|(?<![\w$%&^@])"((?:\\.|[^"\\\n])*)"')
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}


def _solto(t):
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m[1], m[1]), t, flags=re.S)


def do_arquivo(n, b):
    """Os textos do arquivo N que podem chegar à tela. Um que não chega não faz mal: a tradução dele só não é usada."""
    if n.endswith((".scn", ".res")):
        return _valores(aberto(b), 5, True)
    if n.endswith((".tscn", ".tres")):
        return [_solto(t) for li in re.split(r"(?m)^(?=\[)", b.decode("utf-8", "replace")) if not li.startswith(("[ext_resource", "[gd_")) for t in _TEXTUAL.findall(li.split("]\n", 1)[-1])]
    if n.endswith(".gd"):
        return [_solto(t) for t in _DO_GD.findall(b.decode("utf-8", "replace")) if t]
    if n.endswith(".gdc") and b[:4] == b"GDSC":
        if u32(b, 4) >= 100:
            b = _zstd(b[12:]) if u32(b, 8) else b[12:]
        return _valores(b, 4, False)
    return ()


def _hash(d, b):
    d = d or 0x1000193
    for c in b:
        d = d * 0x1000193 & 0xffffffff ^ c
    return d


def _smaz(b, tam):
    r, i = bytearray(), 0
    while i < len(b):
        if b[i] == 254:
            r.append(b[i + 1])
            i += 2
        elif b[i] == 255:
            r += b[i + 2:i + 3 + b[i + 1]]
            i += 3 + b[i + 1]
        else:
            r += _SMAZ[b[i]].encode()
            i += 1
    return bytes(r[:tam])


class Tabela:
    """Um .translation: guarda as mensagens de uma língua, e das chaves só o hash."""

    def __init__(self, b):
        self.b = b = aberto(b)
        p = b.find(b"\x18\0\0\0resource_local_to_scene\0")
        classe = next((c for c in (b"OptimizedTranslation\0", b"PHashTranslation\0") if c in b), None)
        if b[:4] != b"RSRC" or p < 4 or not classe:
            raise formatos.Erro("não é uma tradução do Godot que eu saiba ler")
        self.nomes = []
        for _ in range(u32(b, p - 4)):
            n = u32(b, p)
            self.nomes.append(b[p + 4:p + 3 + n].decode())
            p += 4 + n
        self.conta = b.rindex(classe) + len(classe)
        p, self.onde = self.conta + 4, {}
        for _ in range(u32(b, self.conta)):
            nome, tipo, ini = self.nomes[u32(b, p)], u32(b, p + 4), p + 8
            if tipo == 1:  # vazio
                p = ini
                continue
            if tipo not in (5, 31, 32):
                raise formatos.Erro("tradução do Godot com um campo que não conheço")
            n = u32(b, ini) * (4 if tipo == 32 else 1)
            p = ini + 4 + n + (-n % 4 if tipo == 31 else 0)
            self.onde[nome] = ini, p, b[ini + 4:ini + 4 + n]
        self.lingua = self.onde["locale"][2][:-1].decode() if "locale" in self.onde else "en"
        h, self.baldes, s = (self.onde[x][2] for x in ("hash_table", "bucket_table", "strings"))
        self.hashes, self.mensagens = struct.unpack(f"<{len(h) // 4}I", h), {}
        self.lugares = {}
        for i, p in enumerate(self.hashes):
            if p == 0xffffffff:
                continue
            quantos, f = struct.unpack_from("<2I", self.baldes, p * 4)
            for j in range(quantos):
                q = p * 4 + 8 + 16 * j
                chave, ini, comp, tam = struct.unpack_from("<4I", self.baldes, q)
                t = s[ini:ini + comp]
                self.lugares[i, f, chave] = q
                self.mensagens[i, f, chave] = (t if comp == tam else _smaz(t, tam)).rstrip(b"\0").decode("utf-8", "replace")

    def tem(self, t):
        b = t.encode("utf-8", "surrogateescape")
        i = _hash(0, b) % len(self.hashes)
        p = self.hashes[i]
        if p == 0xffffffff:
            return False
        f = u32(self.baldes, p * 4 + 4)
        return (i, f, _hash(f, b)) in self.mensagens

    def com(self, lingua, trocas):
        """Esta tradução em outra LÍNGUA. TROCAS: {lugar: texto}; os que faltam ficam como estão."""
        baldes, s = bytearray(self.baldes), bytearray()
        for k, q in self.lugares.items():
            t = trocas.get(k, self.mensagens[k]).encode("utf-8", "surrogateescape") + b"\0"
            struct.pack_into("<3I", baldes, q + 4, len(s), len(t), len(t))
            s += t
        nome = lingua.encode() + b"\0"
        novos = {"bucket_table": struct.pack("<I", len(baldes) // 4) + baldes, "strings": struct.pack("<I", len(s)) + s + bytes(-len(s) % 4), "locale": struct.pack("<I", len(nome)) + nome}
        b, conta = self.b, u32(self.b, self.conta)
        for n in sorted((x for x in novos if x in self.onde), key=lambda x: -self.onde[x][0]):
            ini, fim, _ = self.onde[n]
            b = b[:ini] + novos[n] + b[fim:]
        if "locale" not in self.onde:  # o inglês é o de fábrica, e não vem escrito
            if "locale" not in self.nomes:
                raise formatos.Erro("a tradução do jogo não diz a língua dela")
            conta += 1
            b = b[:self.conta + 4] + struct.pack("<2I", self.nomes.index("locale"), 5) + novos["locale"] + b[self.conta + 4:]
        return b[:self.conta] + struct.pack("<I", conta) + b[self.conta + 4:]


def _do_po(b):
    """[(msgid, msgstr)] de um .po, sem os de contexto e os de plural."""
    r = []
    for m in re.finditer(r'(?m)^msgid ((?:\s*"(?:\\.|[^"\\])*")+)\s*^msgstr ((?:\s*"(?:\\.|[^"\\])*")+)', b.decode("utf-8", "replace").replace("\r", "")):
        a, t = ("".join(_solto(x) for x in re.findall(r'"((?:\\.|[^"\\])*)"', p)) for p in m.groups())
        if a:
            r.append((a, t))
    return r


def _po(lingua, de):
    def cru(t):
        return '"' + t.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r") + '"'
    cab = f"Language: {lingua}\nMIME-Version: 1.0\nContent-Type: text/plain; charset=UTF-8\nContent-Transfer-Encoding: 8bit\n"
    return ("".join(f"msgid {cru(a)}\nmsgstr {cru(t)}\n\n" for a, t in {"": cab, **de}.items())).encode("utf-8", "surrogateescape")


class Opcoes:
    """O project.binary."""

    def __init__(self, b):
        if b[:4] != b"ECFG":
            raise formatos.Erro("project.binary que não sei ler")
        self.itens, p = [], 8
        for _ in range(u32(b, 4)):
            par = []
            for _ in range(2):
                n = u32(b, p)
                par.append(b[p + 4:p + 4 + n])
                p += 4 + n
            self.itens.append(par)

    def lista(self, nome):
        for k, v in self.itens:
            if k.rstrip(b"\0").decode() == nome:
                r, p = [], 8
                for _ in range(u32(v, 4) & 0x7fffffff):
                    n = u32(v, p)
                    r.append(v[p + 4:p + 4 + n].rstrip(b"\0").decode())
                    p += 4 + n + -n % 4
                return r
        return []

    def por(self, nome, valor, tipo_da_lista):
        if isinstance(valor, str):
            b = valor.encode()
            v = struct.pack("<2I", 4, len(b)) + b + bytes(-len(b) % 4)
        else:
            cs = [x.encode() + b"\0" for x in valor]
            v = struct.pack("<2I", tipo_da_lista, len(cs)) + b"".join(struct.pack("<I", len(c)) + c + bytes(-len(c) % 4) for c in cs)
        for par in self.itens:
            if par[0].rstrip(b"\0").decode() == nome:
                par[1] = v
                return
        self.itens.append([nome.encode(), v])

    def bytes(self):
        return b"ECFG" + struct.pack("<I", len(self.itens)) + b"".join(struct.pack("<I", len(x)) + x for par in self.itens for x in par)


class Godot(Jogo):
    """Os textos de um jogo Godot, solto numa pasta, num APK ou dentro do pacote dele."""
    nome = "Godot"

    @classmethod
    def achar(cls, lugar, para):
        r = []
        for n in lugar.nomes:
            if os.path.basename(n) == "project.binary":
                x = cls(lugar, para, n[:-len("project.binary")])
                if x.itens or x.pronta or x.avisos:
                    r.append(x)
        return r

    def __init__(self, lugar, para, raiz):
        super().__init__()
        self.lugar, self.raiz, self.arquivo = lugar, raiz, raiz + "project.binary"
        self.local, self.tabelas, self.pos = para.replace("-", "_"), [], {}
        self.quatro = any(n.startswith(raiz + ".godot/") for n in lugar.nomes) or b"config/features" in lugar.ler(self.arquivo)
        self.antes = "internationalization/" if self.quatro else ""
        meus = [n for n in lugar.nomes if n.startswith(raiz)]
        self.meus = {n for n in meus if n.endswith((".po", ".mo", ".translation", ".tscn", ".tres", ".gd"))} | {self.arquivo}
        if any(n.endswith("assets.sparsepck") for n in meus):
            self.avisos.append("este APK do Godot guarda uma lista com a soma de cada arquivo dele, que ainda não sei refazer: traduza o jogo de PC (.pck ou .exe)")
            return
        linguas = {}
        for n in meus:
            if n.endswith(".translation"):
                try:
                    t = Tabela(lugar.ler(n))
                except (formatos.Erro, struct.error, IndexError, ValueError, KeyError):
                    self.avisos.append(f"não deu para ler {n[len(raiz):]}")
                    continue
                linguas.setdefault(t.lingua, []).append(n)
                self.tabelas.append((n, t))
            elif n.endswith(".po") and (m := _LOCAL.search(n)):
                linguas.setdefault(m[1].replace("-", "_"), []).append(n)
                self.pos[n] = m[1], _do_po(lugar.ler(n))
        if tem := next((x for x in (self.local, self.local.split("_")[0]) if x in linguas), None):
            self.pronta, self.local = True, tem
            return
        fontes = {}  # de cada conjunto de tabelas com as mesmas chaves, a de inglês ou a primeira
        for n, t in self.tabelas:
            grupo = tuple(sorted(t.mensagens))
            if grupo not in fontes or t.lingua.split("_")[0] == "en":
                fontes[grupo] = n, t
        self.fontes = {}
        for n, t in fontes.values():
            for i, (k, m) in enumerate(t.mensagens.items()):
                if textos.vale(m):
                    c = self.chave(f"{n[len(raiz):]}:{i + 1}")
                    self.itens[c], self.fontes[c] = m, (n, k)
        self.tabela = dict(fontes.values())
        self.por_chave = {}  # {chave do .po: item}, quando o msgid não é o próprio texto
        for n, (li, pares) in self.pos.items():
            if li.split("_")[0].split("-")[0] == "en":
                for a, t in pares:
                    if t and t != a and textos.vale(t) and a not in self.por_chave:
                        c = self.chave(f"{n[len(raiz):]}:{a[:40]}")
                        self.itens[c], self.por_chave[a] = t, c
        for n, (_, pares) in self.pos.items():
            for a, _ in pares:
                if a not in self.por_chave and textos.frase(a):
                    self.texto(n[len(raiz):], a)
        for n in meus:
            if n.endswith((".scn", ".res", ".tscn", ".tres", ".gd", ".gdc")):
                try:
                    achados = list(do_arquivo(n, lugar.ler(n)))
                except (formatos.Erro, struct.error, IndexError):
                    self.avisos.append(f"não deu para ler {n[len(raiz):]}")
                    continue
                cena = not n.endswith((".gd", ".gdc"))
                for t in achados:
                    if (textos.frase(t) or cena and textos.vale(t) and t[:1].isupper()) and not _CAMINHO.search(t) and t != "Script" and t not in self.por_chave and not any(x.tem(t) for x in self.tabela.values()):
                        self.texto(re.sub(r"^\.godot/exported/\d+/export-\w{32}-", "", n[len(raiz):]), t)

    def gravar(self, trocas):
        o = Opcoes(self.lugar.ler(self.arquivo))
        r, lista = {}, o.lista(self.antes + "locale/translations")
        if not self.pronta:
            novos = self.novos(trocas)
            das_chaves = {c: a for a, c in self.por_chave.items()}
            de, das_tabelas = {}, {}
            for c, t in novos.items():
                if c in self.fontes:
                    n, k = self.fontes[c]
                    das_tabelas.setdefault(n, {})[k] = t
                else:
                    de[das_chaves.get(c, self.itens[c])] = t
            for i, (n, ts) in enumerate(das_tabelas.items()):
                novo = f"zz_traducao_{i + 1}.translation"
                r[self.raiz + novo] = self.tabela[n].com(self.local, ts)
                lista.append("res://" + novo)
            if de:
                r[self.raiz + _NOVA] = _po(self.local, de)
                lista.append("res://" + _NOVA)
            if not r:
                return {}
            o.por(self.antes + "locale/translations", list(dict.fromkeys(lista)), 34 if self.quatro else 23)
        o.por(self.antes + "locale/test", self.local, 0)
        return {**r, self.arquivo: o.bytes()}
