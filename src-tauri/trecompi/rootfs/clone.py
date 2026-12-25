"""O clone de um app: o mesmo APK com outro nome de pacote, para instalar ao lado do original.

É a mesma troca que um projeto Android faz quando muda o applicationId: muda
o nome com que o aparelho conhece o app, e as classes ficam como estão. Troca o
pacote, as autoridades dos provedores e as permissões próprias em todo lugar
onde aparecem: no manifesto, na tabela de recursos, nos XML, nas bibliotecas
nativas e nos textos do código (DEX).

O nome novo tem o mesmo tamanho do velho, e assim cada texto é trocado no
lugar. No DEX a lista de textos tem de continuar em ordem alfabética: os que
mudaram vão para o lugar novo, e os índices que apontam para a lista são
corrigidos (instruções, anotações, valores iniciais e nomes de variáveis).
"""

import array
import bisect
import hashlib
import re
import struct
import sys
import zipfile
import zlib

import apk

LETRAS = "abcdefghijklmnopqrstuvwxyz"
GRANDE = 256 << 20  # um arquivo de dados maior que isto não é lido à procura do nome
# Quantas unidades de 16 bits ocupa cada instrução do Dalvik.
TAMANHOS = bytes(
    [1, 1, 2, 3, 1, 2, 3, 1, 2, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 3, 2, 2, 3, 5, 2, 2, 3, 2, 1, 1, 2, 2, 1, 2, 2, 3, 3, 3, 1, 1, 2, 3, 3, 3]
    + [2] * 17 + [1] * 6 + [2] * 42 + [3] * 5 + [1] + [3] * 5 + [1] * 2 + [1] * 21 + [2] * 32 + [1] * 32 + [2] * 19 + [1] * 23 + [4, 4, 3, 3, 2, 2])
CONST_STRING, CONST_STRING_GRANDE = 0x1A, 0x1B


class NaoCabe(Exception):
    """Este nome novo não serve para este DEX: outro pode servir."""


# ─── o que muda de nome ─────────────────────────────────────────────────────


def outra_letra(nome, vez=0, ate=None):
    """NOME com uma letra trocada: a última que tiver para onde ir, na VEZ pedida. Só mexe até a posição ATE."""
    ops = []
    for i in range((len(nome) if ate is None else ate) - 1, 0, -1):
        c = nome[i]
        if not c.isalnum():
            continue
        maiores = [x for x in LETRAS if x > c]  # um nome que fica depois do velho na ordem só empurra os outros para trás
        ops += [nome[:i] + x + nome[i + 1:] for x in maiores]
        if len(ops) > vez:
            return ops[vez]
    raise apk.ErroApk(f"não achei outro nome para {nome}")


class Nomes:
    """O pacote velho e o novo, e tudo o que muda com ele."""

    def __init__(self, velho, novo, outros=()):
        self.velho, self.novo = velho, novo
        self.ids, inteiro = {}, re.compile(r"(?<![\w.])" + re.escape(velho) + r"(?!\w)|(?<=\.)" + re.escape(velho) + r"(?!\w)")
        for x in outros:  # autoridades, permissões e tipos de conta declarados aqui: dois apps não podem ter os mesmos
            y = inteiro.sub(novo, x)
            y = outra_letra(x) if y == x else y
            n = 0
            while y in self.ids.values() or y in outros:
                n += 1
                y = outra_letra(x, n)
            self.ids[x] = y
        self.pasta = re.compile("(?<=/)" + re.escape(velho) + "(?=/|$)")
        self.marcas = [velho] + [x for x in self.ids if velho not in x]

    def __call__(self, s):
        v = self.velho
        if s == v:
            return self.novo
        if s in self.ids:
            return self.ids[s]
        if v in s:
            if s.startswith(v + ":") and s[len(v) + 1:len(v) + 2] != "/" or s in (v + "_preferences", "package:" + v):  # outro processo do app; o arquivo de ajustes
                return s.replace(v, self.novo, 1)
            if "://" not in s:
                return self.pasta.sub(self.novo, s)  # /data/data/PACOTE/…, Android/obb/PACOTE
        m = re.match(r"(content|android\.resource|file)://([^/]*)(.*)", s, re.S)
        if m:
            dono = self.ids.get(m[2]) or (self.novo if m[2] == v else m[2])
            return f"{m[1]}://{dono}{self.pasta.sub(self.novo, m[3]) if m[1] == 'file' else m[3]}"
        return s


def do_app(z, m, tab):
    """O que o app declara e o aparelho só aceita de um: autoridades, permissões e tipos de conta."""
    r = []

    def pegar(no, nome):
        a = no.atr(nome)
        if a is not None:
            r.extend([a.texto] if a.tipo == apk.TEXTO else tab.arquivos(a.dado) if a.tipo == apk.REFERENCIA and tab else [])
    for no in m.raiz.todos():
        if no.nome == "provider":
            pegar(no, "authorities")
        elif no.nome in ("permission", "permission-group", "permission-tree"):
            pegar(no, "name")
        elif no.nome == "meta-data" and no.valor("name") == "android.accounts.AccountAuthenticator" and tab:
            a = no.atr("resource")
            for x in tab.arquivos(a.dado) if a is not None and a.tipo == apk.REFERENCIA else ():
                pegar(apk.XmlBinario(z.read(x)).raiz, "accountType")
    return [x for x in dict.fromkeys(y for t in r if t for y in t.split(";")) if x and not x.startswith("android.")]


def renomear_manifesto(m, nomes, rotulo):
    m.renomear_pacote(nomes.novo)
    for no in m.raiz.todos():
        if no.nome == "data":  # o endereço de volta de um login é combinado com o servidor: fica
            continue
        for a in no.atributos:
            if a.tipo == apk.TEXTO and a.texto and a.ns == apk.ANDROID_NS and not (no.nome in apk.COM_CLASSE and a.nome in apk.DE_CLASSE):
                a.texto = ";".join(map(nomes, a.texto.split(";"))) if a.nome == "authorities" else nomes(a.texto)
    m.raiz.tirar("sharedUserId")  # só vale entre apps com a mesma assinatura
    m.raiz.tirar("sharedUserLabel")
    m.rotular(rotulo)
    m.sdk_minimo(apk.MIN_SDK_V2)


# ─── textos fora do DEX ─────────────────────────────────────────────────────


def trocar_no_pool(b, o, nomes):
    """Troca no lugar os textos do pool que começa em O. Devolve quantos."""
    tipo, tcab, _ = struct.unpack_from("<HHI", b, o)
    if tipo != 1:
        return 0
    n, _, flags, ini, _ = struct.unpack_from("<IIIII", b, o + 8)
    pool, _ = apk.Pool.ler(b, o)
    feitos = 0
    for i, t in enumerate(pool.textos):
        novo = nomes(t)
        if novo == t:
            continue
        cod = "utf-8" if flags & 0x100 else "utf-16-le"
        velho_b, novo_b = t.encode(cod, "surrogatepass"), novo.encode(cod, "surrogatepass")
        p = b.find(velho_b, o + ini + struct.unpack_from("<I", b, o + tcab + 4 * i)[0])
        if len(velho_b) != len(novo_b) or p < 0:
            raise apk.ErroApk(f"não dá para trocar {t!r} no lugar")
        b[p:p + len(velho_b)] = novo_b
        feitos += 1
    return feitos


def trocar_solto(b, nomes, dart=False):
    """Troca em B os textos inteiros, terminados em zero, e as pastas do app. Devolve quantos."""
    feitos = 0
    for velho in nomes.marcas:
        novo, v = nomes(velho).encode(), velho.encode()
        ops = [rb"(?<=\0)" + re.escape(v) + rb"(?=\0)"]
        if velho == nomes.velho:
            ops.append(rb"(?<=/)" + re.escape(v) + rb"(?![\w.])")
        if dart and len(v) < 64:  # no código do Flutter, o tamanho vem antes e não há zero no fim
            ops.append(rb"(?<=" + re.escape(bytes([128 + 2 * len(v)])) + rb")" + re.escape(v))
        for m in list(re.finditer(b"|".join(ops), b)):
            b[m.start():m.end()] = novo
            feitos += 1
    return feitos


# ─── DEX ────────────────────────────────────────────────────────────────────


def uleb(b, p):
    r = b[p] & 0x7F
    n = 0
    while b[p] & 0x80:
        p += 1
        n += 7
        r |= (b[p] & 0x7F) << n
    return r, p + 1


def pular_leb(b, p):
    while b[p] & 0x80:
        p += 1
    return p + 1


def por_uleb(b, p, fim, v):
    """Escreve V nos bytes P até FIM, enchendo com zeros à esquerda se sobrar lugar."""
    for q in range(p, fim):
        b[q] = v & 0x7F | (0x80 if q < fim - 1 else 0)
        v >>= 7
    if v:
        raise NaoCabe("um índice cresceu mais do que o lugar dele")


class Dex:
    """Um DEX que se edita no lugar: só os textos mudam, e o tamanho é o mesmo."""

    def __init__(self, dados):
        b = self.b = bytearray(dados)
        if b[:4] != b"dex\n" or b[4:7] not in (b"035", b"037", b"038", b"039", b"040") or struct.unpack_from("<I", b, 40)[0] != 0x12345678:
            raise apk.ErroApk("este .dex tem um formato que não conheço")
        self.cab = struct.unpack_from("<20I", b, 32)  # do file_size ao data_off
        self.n, self.ids = self.cab[6], self.cab[7]
        self.offs = list(struct.unpack_from(f"<{self.n}I", b, self.ids))

    def bruto(self, i):
        """Os bytes do texto I, sem o tamanho e sem o zero do fim."""
        p = pular_leb(self.b, self.offs[i])
        return bytes(self.b[p:self.b.index(0, p)])

    @staticmethod
    def ordem(x):
        """A ordem do DEX é a das unidades UTF-16; nestes bytes só o zero, escrito C0 80, foge dela."""
        return x.replace(b"\xc0\x80", b"\0")

    def achar(self, x):
        """A posição de X na lista, ou onde ele entraria."""
        a, z, k = 0, self.n, self.ordem(x)
        while a < z:
            m = (a + z) // 2
            if self.ordem(self.bruto(m)) < k:
                a = m + 1
            else:
                z = m
        return a

    def trocar(self, nomes):
        """Troca os textos que NOMES muda. Devolve quantos."""
        b = self.b
        lugares = {m.start() for marca in nomes.marcas for m in re.finditer(re.escape(marca.encode()), b)}
        if not lugares:
            return 0
        # De cada lugar onde a marca aparece, o texto que a contém.
        por_lugar = sorted((o, i) for i, o in enumerate(self.offs))
        inicios = [o for o, _ in por_lugar]
        achados = {}
        for p in lugares:
            k = bisect.bisect_right(inicios, p) - 1
            if k < 0:
                continue
            i = por_lugar[k][1]
            velho = self.bruto(i)
            ini = pular_leb(b, self.offs[i])
            if not ini <= p < ini + len(velho):
                continue
            try:
                novo = nomes(velho.decode("utf-8")).encode("utf-8")
            except UnicodeDecodeError:  # com emoji ou zero no meio, não é um nome de pacote
                continue
            if novo != velho:
                achados[i] = novo
        if not achados:
            return 0
        for i, novo in achados.items():
            if len(novo) != len(self.bruto(i)):
                raise apk.ErroApk("o texto novo tem outro tamanho")
            q = self.achar(novo)
            if q < self.n and self.bruto(q) == novo:
                raise NaoCabe(f"o app já tem o texto {novo.decode()!r}")
        self._reordenar(achados)
        for i, novo in achados.items():
            p = pular_leb(b, self.offs[i])
            b[p:p + len(novo)] = novo
        struct.pack_into(f"<{self.n}I", b, self.ids, *(self.offs[i] for i in self.lista))
        self._apontar()
        b[12:32] = hashlib.sha1(memoryview(b)[32:]).digest()
        struct.pack_into("<I", b, 8, zlib.adler32(memoryview(b)[12:]))
        return len(achados)

    def _reordenar(self, achados):
        """self.lista: na posição nova, o índice velho. self.novo: o contrário, só dos que mudam de lugar."""
        ficam = [i for i in range(self.n) if i not in achados]
        chaves = {}

        def chave(i):
            if i not in chaves:
                chaves[i] = self.ordem(self.bruto(i))
            return chaves[i]
        entram = []
        for i, x in achados.items():
            a, z, k = 0, len(ficam), self.ordem(x)
            while a < z:
                m = (a + z) // 2
                if chave(ficam[m]) < k:
                    a = m + 1
                else:
                    z = m
            entram.append((a, k, i))
        entram.sort()
        self.lista, antes = [], 0
        for a, _, i in entram:
            self.lista += ficam[antes:a]
            self.lista.append(i)
            antes = a
        self.lista += ficam[antes:]
        self.novo = {velho: novo for novo, velho in enumerate(self.lista) if velho != novo}

    def _mapa(self):
        o = self.cab[5]
        return {t: (n, p) for t, _, n, p in struct.iter_unpack("<HHII", bytes(self.b[o + 4:o + 4 + 12 * struct.unpack_from("<I", self.b, o)[0]]))}

    def _apontar(self):
        """Corrige tudo o que aponta para um texto que mudou de posição."""
        if not self.novo:
            return
        b, novo, cab, mapa = self.b, self.novo, self.cab, self._mapa()
        self.de, self.ate = min(novo), max(novo)

        def tabela(n, o, passo, campo):
            for p in range(o + campo, o + campo + n * passo, passo):
                v = struct.unpack_from("<I", b, p)[0]
                if v in novo:
                    struct.pack_into("<I", b, p, novo[v])
        tabela(cab[8], cab[9], 4, 0)     # tipos
        tabela(cab[10], cab[11], 12, 0)  # protótipos
        tabela(cab[12], cab[13], 8, 4)   # campos
        tabela(cab[14], cab[15], 8, 4)   # métodos
        tabela(cab[16], cab[17], 32, 16)  # arquivo-fonte de cada classe
        depuracao = self._codigo(*mapa.get(0x2001, (0, 0)))
        self._depuracao(depuracao, *mapa.get(0x2003, (0, 0)))
        n, p = mapa.get(0x2004, (0, 0))
        for _ in range(n):  # anotações: a visibilidade e o conteúdo
            p = self._anotacao(p + 1)
        n, p = mapa.get(0x2005, (0, 0))
        for _ in range(n):  # valores iniciais dos campos
            p = self._lista(p)

    def _codigo(self, n, p):
        """Percorre os métodos. Devolve onde estão os nomes de variáveis deles."""
        b, novo, de, ate, depuracao = self.b, self.novo, self.de, self.ate, set()
        for _ in range(n):
            p = (p + 3) & ~3
            _, _, _, tentativas, dep, tam = struct.unpack_from("<HHHHII", b, p)
            if dep:
                depuracao.add(dep)
            ini = p + 16
            fim = ini + 2 * tam
            q = b.find(CONST_STRING, ini, fim)
            tem = False
            while q >= 0 and not tem:  # há aqui algo com cara de carregar um texto que mudou?
                tem = not (q - ini) & 1 and de <= struct.unpack_from("<H", b, q + 2)[0] <= ate if q + 4 <= fim else False
                q = b.find(CONST_STRING, q + 1, fim)
            if tem or b.find(CONST_STRING_GRANDE, ini, fim) >= 0:
                self._instrucoes(ini, fim, novo)
            p = fim
            if tentativas:
                p += 2 * (tam & 1) + 8 * tentativas
                n_listas, p = uleb(b, p)
                for _ in range(n_listas):
                    t = b[p]  # sleb128: quantos pares; negativo ou zero tem também o "pega tudo"
                    p += 1
                    pares, bits = t & 0x7F, 7
                    while t & 0x80:
                        t = b[p]
                        p += 1
                        pares |= (t & 0x7F) << bits
                        bits += 7
                    if t & 0x40:
                        pares -= 1 << bits
                    for _ in range(2 * abs(pares) + (pares <= 0)):
                        p = pular_leb(b, p)
        return depuracao

    def _instrucoes(self, ini, fim, novo):
        b = self.b
        u = array.array("H", bytes(b[ini:fim]))
        if sys.byteorder == "big":
            u.byteswap()
        i, n = 0, len(u)
        while i < n:
            x = u[i]
            op = x & 0xFF
            if op == CONST_STRING:
                v = novo.get(u[i + 1])
                if v is not None:
                    if v > 0xFFFF:
                        raise NaoCabe("o texto foi para depois do 65.536º")
                    struct.pack_into("<H", b, ini + 2 * i + 2, v)
            elif op == CONST_STRING_GRANDE:
                v = novo.get(u[i + 1] | u[i + 2] << 16)
                if v is not None:
                    struct.pack_into("<I", b, ini + 2 * i + 2, v)
            elif not op and x:  # tabelas no meio do código
                if x == 0x100:
                    i += u[i + 1] * 2 + 4
                    continue
                if x == 0x200:
                    i += u[i + 1] * 4 + 2
                    continue
                if x == 0x300:
                    i += (u[i + 1] * (u[i + 2] | u[i + 3] << 16) + 1) // 2 + 4
                    continue
            i += TAMANHOS[op]

    def _depuracao(self, inicios, n, p):
        """Nomes de variáveis: só abre os blocos onde pode haver um que mudou."""
        if not inicios:
            return
        inicios = sorted(inicios)
        fim = self._fim(p)
        partes = set()
        for alto in range((self.de + 1) >> 7, ((self.ate + 1) >> 7) + 1):  # os índices valem 1 a mais aqui
            resto = bytearray()
            while alto:
                resto.append(alto & 0x7F | (0x80 if alto > 0x7F else 0))
                alto >>= 7
            partes.add((rb"[\x80-\xff]" if resto else rb"[\x00-\x7f]") + re.escape(bytes(resto)))
        suspeitos = {inicios[k] for m in re.finditer(b"(?=" + b"|".join(partes) + b")", memoryview(self.b)[p:fim], re.S)
                     if (k := bisect.bisect_right(inicios, p + m.start()) - 1) >= 0}
        b = self.b

        def um(q):
            v, f = uleb(b, q)
            if v and v - 1 in self.novo:
                por_uleb(b, q, f, self.novo[v - 1] + 1)
            return f
        for q in suspeitos:
            _, q = uleb(b, q)
            k, q = uleb(b, q)
            for _ in range(k):
                q = um(q)
            while b[q]:
                op = b[q]
                q += 1
                if op in (1, 2, 5, 6):
                    q = pular_leb(b, q)
                elif op in (3, 4):  # variável que começa: registro, nome, tipo e, às vezes, a assinatura
                    q = pular_leb(b, um(pular_leb(b, q)))
                    if op == 4:
                        q = um(q)
                elif op == 9:
                    q = um(q)

    def _fim(self, p):
        """Onde acaba a parte do arquivo que começa em P."""
        return min((o for _, o in self._mapa().values() if o > p), default=len(self.b))

    def _anotacao(self, p):
        b = self.b
        p = pular_leb(b, p)
        n, p = uleb(b, p)
        for _ in range(n):
            v, f = uleb(b, p)
            if v in self.novo:
                por_uleb(b, p, f, self.novo[v])
            p = self._valor(f)
        return p

    def _lista(self, p):
        n, p = uleb(self.b, p)
        for _ in range(n):
            p = self._valor(p)
        return p

    def _valor(self, p):
        b = self.b
        tipo, tam = b[p] & 0x1F, (b[p] >> 5) + 1
        p += 1
        if tipo == 0x17:  # texto
            v = int.from_bytes(b[p:p + tam], "little")
            if v in self.novo:
                if self.novo[v] >> 8 * tam:
                    raise NaoCabe("um valor inicial aponta para longe demais")
                b[p:p + tam] = self.novo[v].to_bytes(tam, "little")
        elif tipo == 0x1C:
            return self._lista(p)
        elif tipo == 0x1D:
            return self._anotacao(p)
        elif tipo in (0x1E, 0x1F):  # nulo e booleano não têm corpo
            return p
        return p + tam

    def em_ordem(self):
        """O Android recusa um DEX com a lista de textos fora de ordem ou com dois iguais."""
        self.offs = list(struct.unpack_from(f"<{self.n}I", self.b, self.ids))
        antes = None
        for i in range(self.n):
            x = self.ordem(self.bruto(i))
            if antes is not None and x <= antes:
                return False
            antes = x
        return True


# ─── o APK ──────────────────────────────────────────────────────────────────


def rotulo_de(m, tab):
    """O nome que aparece embaixo do ícone."""
    for no in [*m.lancadores(), m.aplicacao]:
        a = no.atr("label")
        if a is None:
            continue
        if a.tipo == apk.TEXTO:
            return a.texto
        if a.tipo == apk.REFERENCIA and tab:
            t = tab.arquivos(a.dado)
            if t:
                return t[0]
    return m.pacote.rsplit(".", 1)[-1]


def avisos_de(m):
    """O que não dá para levar para o clone deste app."""
    r = ["O clone começa vazio: os dados e o login do original não vêm junto."]
    metas = {no.valor("name") for no in m.raiz.todos() if no.nome == "meta-data"}
    if "com.google.android.gms.version" in metas:
        r.append("Este app usa serviços do Google: entrar com a conta Google, mapas, avisos e compras podem não funcionar no clone, porque são liberados só para o original.")
    if m.raiz.atr("sharedUserId"):
        r.append("O original divide dados com outros apps do mesmo autor (sharedUserId). O clone fica sem eles.")
    if m.raiz.valor("isSplitRequired") or m.aplicacao.valor("isSplitRequired") or "com.android.vending.splits.required" in metas:
        r.append("Este APK é só uma parte do app: se o clone não abrir, use o pacote inteiro (.apks ou .xapk).")
    return r


def clonar(orig, dest, chave, rotulo=None, dizer=lambda t: None, vez=0):
    """Escreve em DEST o clone do APK ORIG. Devolve {velho, novo, rotulo, textos, autoridades, avisos}."""
    with zipfile.ZipFile(orig) as z:
        m = apk.Manifesto(z.read("AndroidManifest.xml"))
        velho = m.pacote
        arsc = z.read("resources.arsc") if "resources.arsc" in z.namelist() else None
        tab = apk.Tabela(arsc) if arsc else None
        outros = do_app(z, m, tab)
        nome, avisos = rotulo or rotulo_de(m, tab) + " (clone)", avisos_de(m)
        for tentativa in range(vez, vez + 12):
            nomes = Nomes(velho, outra_letra(velho, tentativa), outros)
            try:
                por, textos = _trocas(z, arsc, nomes, dizer)
                break
            except NaoCabe as x:
                dizer(f"{nomes.novo} não serve: {x}")
        else:
            raise apk.ErroApk("nenhum nome de pacote parecido serviu para este app")
    apk.refazer(orig, dest, chave, por, lambda m: renomear_manifesto(m, nomes, nome))
    return {"velho": velho, "novo": nomes.novo, "rotulo": nome, "textos": textos, "autoridades": len(nomes.ids), "avisos": avisos}


def _trocas(z, arsc, nomes, dizer):
    por, textos = {}, 0
    marcas = [c for x in nomes.marcas for c in (x.encode(), x.encode("utf-16-le"))]
    for i in z.infolist():
        n = i.filename
        if i.file_size < 8 or i.file_size > GRANDE or n in ("AndroidManifest.xml", "resources.arsc") or apk.ASSINATURA_V1.match(n) or n.endswith(apk.SEM_COMPRESSAO):
            continue
        b = z.read(i)
        if not any(x in b for x in marcas):
            continue
        dex, xml = re.fullmatch(r"classes\d*\.dex", n), b[:4] == b"\3\0\x08\0"
        if dex:
            d = Dex(b)
            k = d.trocar(nomes)
            if k and not d.em_ordem():
                raise apk.ErroApk(f"{n} ficou com os textos fora de ordem")
            b = d.b
        else:
            b = bytearray(b)
            k = trocar_no_pool(b, 8, nomes) if xml else trocar_solto(b, nomes, n.endswith("/libapp.so"))
        if k:
            dizer(f"{n}: {k} textos")
            por[n] = (bytes(b), i.compress_type != 0)
            textos += k
    if arsc:
        b = bytearray(arsc)
        textos += trocar_no_pool(b, struct.unpack_from("<H", b, 2)[0], nomes)
        t = apk.Tabela(b)
        t.renomear_pacote(nomes.velho, nomes.novo)
        por["resources.arsc"] = (bytes(t.b), False)
    return por, textos
