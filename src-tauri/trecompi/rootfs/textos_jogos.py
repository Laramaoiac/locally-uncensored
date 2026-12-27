"""Os textos dos jogos que os guardam nos pacotes do próprio motor.

Cada leitor aqui olha o lugar inteiro (uma pasta, um zip ou um APK) e fica com os arquivos do jogo. Ao gravar, ele não
mexe no que já existe: quase sempre põe ao lado um arquivo a mais, que o jogo carrega por cima.
"""

import io
import json
import os
import pickle
import re
import struct
import tokenize
import zlib

import antigos
import formatos
import idioma
import textos
from textos import frase, vale


class Jogo(textos.Leitor):
    """Um leitor de muitos arquivos. `meus` são os que nenhum outro leitor deve abrir; `gravar` devolve {nome: conteúdo}."""

    def __init__(self):
        super().__init__()
        self.meus, self.vistos, self.pronta = set(), set(), None
        self.completadas = {}  # {nome: bytes} das fontes de letra que ganharam o que faltava
        self.ruins = []  # os arquivos que não aceitaram a tradução

    def letras(self, usa):
        """{nome: como ler} das fontes de letra que estão dentro dos pacotes do jogo. USA: as letras do texto novo."""
        return {}

    def texto(self, onde, t):
        """T, uma vez só: o que o jogo troca é o texto, onde quer que ele apareça."""
        if t not in self.vistos and vale(t):
            self.vistos.add(t)
            self.itens[self.chave(onde)] = t


# ─── Ren'Py ─────────────────────────────────────────────────────────────────


class _No:
    """Um objeto de um script compilado: só os dados. O código da classe nunca roda."""

    def __new__(cls, *a, **_):
        o = object.__new__(cls)
        o.args, o.estado, o.itens, o.mapa = a, None, [], {}
        return o

    def __init__(self, *a, **k):
        pass

    def __setstate__(self, e):
        self.estado = e

    def append(self, x):
        self.itens.append(x)

    def extend(self, x):
        self.itens.extend(x)

    def __setitem__(self, k, v):
        self.mapa[k] = v

    def campos(self):
        """{nome: valor}: o estado é um dicionário, um par deles (o segundo, dos __slots__) ou o que a classe quis."""
        e, r = self.estado, {}
        for x in e if isinstance(e, tuple) and len(e) == 2 and all(y is None or isinstance(y, dict) for y in e) else (e,):
            r.update(x if isinstance(x, dict) else {} if x is None else {"estado": x})
        return r


class _Expr(str):
    """Um pedaço de Python guardado no script."""

    def __new__(cls, s="", *_):
        return str.__new__(cls, s if isinstance(s, str) else "")

    def __setstate__(self, _):
        pass


class _Abrir(pickle.Unpickler):
    def __init__(self, dados):
        super().__init__(io.BytesIO(dados), encoding="utf-8", errors="surrogateescape")
        self.classes = {}

    def find_class(self, modulo, nome):
        if nome == "_reconstructor":
            return lambda cls, *_: cls.__new__(cls)
        k = modulo, nome
        if k not in self.classes:
            self.classes[k] = _Expr if nome == "PyExpr" else type(nome, (_No,), {})
        return self.classes[k]


def abrir_rpyc(b):
    """(dados, comandos) de um .rpyc, sem rodar nada do que há nele. ValueError se não é um script que dê para ler."""
    try:
        if b[:10] == b"RENPY RPC2":
            for p in range(10, len(b), 12):
                parte, ini, tam = struct.unpack_from("<III", b, p)
                if parte in (0, 1):
                    break
            if not parte:
                raise ValueError("sem o script")
            b = b[ini:ini + tam]
        d, cmds = _Abrir(zlib.decompressobj().decompress(b, 512 << 20)).load()
        return d if isinstance(d, dict) else {}, cmds
    except (zlib.error, struct.error, pickle.UnpicklingError, EOFError, TypeError, AttributeError, IndexError, KeyError, UnicodeError, MemoryError) as x:
        raise ValueError(f"script que não deu para ler ({type(x).__name__})") from x


def literais(s):
    """(o que vem antes, texto, linha) de cada texto entre aspas de um pedaço de Python."""
    antes, junto, r = ["", ""], [], []

    def fechar():
        if junto:
            r.append((antes[0] if antes[1] == "(" else "", "".join(t for t, _ in junto), junto[0][1]))
            junto.clear()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(s).readline):
            if tok.type == tokenize.STRING:
                m = re.fullmatch(r"([A-Za-z]*)('''|\"\"\"|'|\")(.*)\2", tok.string, re.S)
                if m and "b" not in m[1].lower():
                    junto.append((m[3] if "r" in m[1].lower() else textos._barras(m[3].replace("\\\n", "")), tok.start[0]))
            elif tok.type not in (tokenize.NL, tokenize.COMMENT):
                fechar()
                antes = [antes[1], tok.string]
    except (tokenize.TokenError, SyntaxError):  # Python 2, ou cortado: fica o que já veio
        pass
    fechar()
    return r


def paragrafos(t):
    """O _p() do Ren'Py: as linhas de um parágrafo viram uma só."""
    return re.sub(r"(\{p\}) ", r"\1", "\n\n".join(" ".join(filter(None, map(str.strip, p.split("\n")))) for p in re.split(r"\n[ \t]*\n", t.strip())))


_DE_TELA = {"_", "__", "_p", "Character", "Notify", "notify", "Text", "text", "Confirm", "confirm", "say", "input", "Tooltip", "Label", "TextButton", "textbutton", "label"}
_ARQUIVO = re.compile(r"\.(?:png|jpe?g|webp|avif|gif|bmp|ogg|opus|mp3|wav|mid|ttf|otf|webm|mp4|mkv|ogv|rpy\w?|json|txt|csv|html?)\b", re.I)


def solta(t):
    """T, solto no meio de um programa, é claramente uma frase."""
    return frase(t) and not _ARQUIVO.search(t) and bool(re.search(r"[.!?…,;:]|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", t) or t.lstrip("{[(\"'“«¿¡ ")[:1].isupper() or len(t.split()) > 3)


# Do próprio Ren'Py, só os avisos que quem joga vê: nem os de quem desenvolve, nem os de placa de vídeo e de atualização.
_DE_QUEM_FAZ = re.compile(
    r"Develop|[Cc]onsole|OpenGL|DirectX|Angle|Render|Accelerat|[Gg]raphics|traceback|\.txt|\b[Uu]pdat|[Rr]eload|[Dd]isplayable|<\w|[Gg]amepad|Inspect|Image L|Rectangle|Mouse pos|Ren'Py|[Ww]atch|BBCode|Markdown|"
    r"Theme Test|Variable|[Ss]imulat|[Tt]race|statement|expression|Hide del|\[u\.|\[kind\]|Translation Info|Show (?:Tex|Tra|Fil|Hot|Me|this w)|^\s*(?:help|clear|stack|exit|load|save|commands)\b|copied to|default prop|"
    r"^(?:Ignore|Open|Edit|Copy|Quit|Cancel|Proceed|Return|Restart|Enable|Disable|Size|Style|Location|Position|Calibrat)|shaders|inspect|predicted|unpack|exception|drivers|Parsing|^When setup|^An error|Don't show w")
_DO_RENPY = re.compile(r"(?:^|/)renpy/common/(?:00accessibility|00action_file|00gui|00layout|00library|00preferences|00voice|_layout/screen_yesno_prompt)\.rpym?c?$")
_LINGUA_RENPY = """\
def _mesa():
    import json
    import sys
    import unicodedata
    f = renpy.file("zz_traducao.json")
    d = json.loads(f.read().decode("utf-8"))
    f.close()
    cfg, tr, sub = [sys.modules["renpy." + i] for i in ("config", "translation", "exports")]
    textos, sem, ditos = d["textos"], set(), set()
    for nome, faltam in d["fontes"].items():
        if hasattr(cfg, "font_name_map"):
            g = FontGroup()
            for c in faltam:
                g.add("DejaVuSans.ttf", c, c)
            g.add(nome, None, None)
            for n in (nome, nome.split("/")[-1]):
                cfg.font_name_map.setdefault(n, g)
        else:
            sem.update(faltam)
    if sem:
        for k in textos:
            textos[k] = "".join(unicodedata.normalize("NFKD", c)[0] if c in sem else c for c in textos[k])
    antes = tr.translate_string

    def na_tela(s, *a, **k):
        if s in ditos:
            return s
        n = antes(s, *a, **k)
        return textos.get(n, n)
    tr.translate_string = na_tela
    if hasattr(sub, "translate_string"):
        sub.translate_string = na_tela
    filtro = cfg.say_menu_text_filter

    def fala(s):
        n = textos.get(s, s)
        if n != s and n in textos:
            ditos.add(n)
        return filtro(n) if filtro else n
    cfg.say_menu_text_filter = fala
    cfg.default_language = d["lingua"]
    for n, v in (("enable_language_autodetect", False), ("rtl", d["direita"])):
        if hasattr(cfg, n) and (v or n != "rtl"):
            setattr(cfg, n, v)
_mesa()
"""


def _rpyc(fonte, chave, campos):
    """Um .rpyc que roda FONTE no fim da preparação do jogo. O formato é o mais antigo que o Ren'Py 6, o 7 e o 8 abrem."""
    arq = "game/zz_traducao.rpy"

    def s(t):
        t = t.encode()
        return b"X" + struct.pack("<I", len(t)) + t

    def i(n):
        return b"J" + struct.pack("<i", n)

    def d(x):
        return b"}(" + b"".join(s(k) + v for k, v in x.items()) + b"u"

    def no(nome, n, **x):
        eu = bytes([n])
        x = {"name": b"(" + s(arq) + i(1) + i(n) + b"t", "filename": s(arq), "linenumber": i(1), "next": b"N", "statement_start": b"h" + eu, **x}
        return f"crenpy.ast\n{nome}\n".encode() + b")\x81q" + eu + b"N" + d({k: v for k, v in x.items() if k != "statement_start" or k in campos}) + b"\x86b"
    codigo = b"crenpy.ast\nPyCode\n)\x81(" + i(1) + s(fonte) + b"(" + s(arq) + i(1) + b"t" + s("exec") + b"tb"
    python = no("Python", 2, code=codigo, hide=b"\x88", store=s("store"))
    dados = d({"version": i(5003000), "key": s(chave), "deferred_parse_errors": b"}"})
    corpo = zlib.compress(b"\x80\x02" + dados + b"](" + no("Init", 1, block=b"](" + python + b"e", priority=i(999)) + b"e\x86.")
    return b"RENPY RPC2" + struct.pack("<IIIIII", 1, 34, len(corpo), 0, 0, 0) + corpo + b"\0" * 16


class Renpy(Jogo):
    """As falas, escolhas e telas de um jogo Ren'Py. O jogo ganha um dicionário e um script que troca cada texto na hora de mostrar."""
    nome = "Ren'Py"

    @classmethod
    def achar(cls, lugar, para):
        raizes = {m[1] for n in lugar.nomes if (m := re.match(r"((?:[^/]+/)*?(?:game|x-game)/).*\.(?:rpyc?|rpa)$", n))}
        return [cls(lugar, para, r) for r in sorted(raizes) if not any(r != o and r.startswith(o) for o in raizes)]

    def __init__(self, lugar, para, raiz):
        super().__init__()
        self.lugar, self.raiz, self.para = lugar, raiz, para
        self.arquivo = raiz.rstrip("/")
        self.x = raiz.endswith("x-game/")  # no APK, cada parte do caminho leva um x- na frente
        self.chave_dos_scripts, self.campos, self.fontes_usadas = "unlocked", set(), {}
        de_fora = os.path.dirname(self.arquivo) + "/" if "/" in self.arquivo else ""
        self.dentro = {}  # {nome no jogo: como ler}
        for n in sorted(lugar.nomes):
            if n.startswith(raiz):
                self.dentro[self.curto(n)] = lambda n=n: lugar.ler(n)
        for n in sorted((n for n in list(self.dentro) if n.lower().endswith(".rpa")), reverse=True):
            try:
                arq = lugar.arquivo(self.longo(n))
                for k, p in formatos.indice_rpa(arq).items():
                    self.dentro.setdefault(k, lambda arq=arq, p=p: formatos.ler_rpa(arq, p))
            except (formatos.Erro, ValueError, OSError, zlib.error, pickle.UnpicklingError, EOFError):
                self.avisos.append(f"não deu para abrir {n}, que está num formato próprio do jogo: os textos dele ficaram como eram")
        # Os scripts são deste leitor; e o Ren'Py inteiro, com as bibliotecas dele, não é texto do jogo.
        self.meus = {n for n in lugar.nomes if n.startswith(raiz) and re.search(r"\.rpy\w?$|\.rpym\w?$|\.rpa$|/zz_traducao\.json$", n) or n.startswith((de_fora + "renpy/", de_fora + "lib/", de_fora + "x-renpy/"))
                     or n.startswith(raiz + ("x-tl/" if self.x else "tl/"))}
        linguas = {n.split("/")[1] for n in self.dentro if n.startswith("tl/") and n.count("/") > 1} - {"None"}
        self.pronta = next((li for s in idioma.servem(para) for li in sorted(linguas) if idioma.etiqueta(li) == s), None)
        self.ler([n for n in self.dentro if not n.startswith("tl/") or n.startswith("tl/None/")])
        if self.pronta:  # dos scripts só interessa a chave
            self.itens, self.avisos = {}, []
            return
        for n in sorted(n for n in lugar.nomes if n.startswith(de_fora) and _DO_RENPY.search(re.sub(r"(^|/)x-", r"\1", n))):
            if n.endswith("c") or n + "c" not in lugar.nomes:
                self.script("renpy/" + os.path.basename(n), lugar.ler(n), marcados=True)

    def curto(self, n):
        n = n[len(self.raiz):]
        return "/".join(p.removeprefix("x-") for p in n.split("/")) if self.x else n

    def longo(self, n):
        return self.raiz + ("/".join("x-" + p for p in n.split("/")) if self.x else n)

    def ler(self, nomes):
        for n in nomes:
            base, ext = os.path.splitext(n)
            if ext in (".rpy", ".rpym") and base + ext + "c" in self.dentro:
                continue  # o compilado diz a fala exata, sem precisar entender a escrita
            if ext in (".rpy", ".rpym", ".rpyc", ".rpymc") and base != "zz_traducao":
                try:
                    self.script(n, self.dentro[n]())
                except ValueError:
                    fonte = self.dentro.get(base + ext[:-1]) if ext.endswith("c") else None
                    if fonte:
                        self.script(n[:-1], fonte())
                    else:
                        self.avisos.append(f"não deu para ler {n}: os textos dele ficaram como eram")

    def script(self, n, b, marcados=False):
        if not n.endswith("c") and marcados:
            s = textos.decodificar(b)[2]
            for m in re.finditer(r"\b_{1,2}\(\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')\s*\)", s):
                self.do_motor(f"{n}:{s.count(chr(10), 0, m.start()) + 1}", textos._barras(m[1][1:-1]))
            return
        if not n.endswith("c"):
            x = textos.Renpy(b)
            for c, t in x.itens.items():
                self.texto(f"{n}:{c.split('~')[0]}", t)
            return
        dados, cmds = abrir_rpyc(b)
        if not marcados:
            self.chave_dos_scripts = dados.get("key", "unlocked")
        self.percorrer(cmds, n, marcados)

    def do_motor(self, onde, t):
        """Um aviso do próprio Ren'Py. Os que começam com minúscula só servem para o leitor de tela montar uma frase."""
        if t[:1].isupper() or t.startswith("{#"):
            self.texto(onde, t)

    def percorrer(self, raiz, arq, marcados):
        """Cada fala, escolha e texto de tela, na ordem em que estão no script."""
        pilha, visto = [(raiz, 0)], set()
        while pilha:
            x, linha = pilha.pop()
            if isinstance(x, _Expr):
                self.python(x, arq, linha, marcados)
                continue
            if isinstance(x, (list, tuple, dict)):
                pilha += [(y, linha) for y in reversed(list(x.values() if isinstance(x, dict) else x))]
                continue
            if not isinstance(x, _No) or id(x) in visto:
                continue
            visto.add(id(x))
            nome, e = type(x).__name__, x.campos()
            linha = e.get("linenumber") or linha
            if e.get("language") is not None:
                continue  # um trecho que só vale em outra língua do jogo
            if nome == "Init":
                self.campos |= set(e)
            if nome == "Define" and e.get("store") == "store.config" and e.get("varname") in ("name", "window_title"):
                continue  # o nome do jogo fica como é
            if nome == "PyCode" and isinstance(e.get("estado"), tuple) and len(e["estado"]) > 2:
                self.python(e["estado"][1], arq, e["estado"][2][1], marcados)
                continue
            onde = f"{arq.removesuffix('c')}:{linha}"
            if nome in ("Say", "TranslateSay") and not marcados:
                quem = e.get("who")
                if isinstance(quem, str) and quem[:1] in "\"'":
                    self.texto(onde, textos._barras(quem[1:-1]))
                self.texto(onde, e.get("what") or "")
            elif nome == "Menu" and not marcados:
                for item in e.get("items") or ():
                    if isinstance(item, (list, tuple)) and item and isinstance(item[0], str):
                        self.texto(onde, item[0])
            elif nome == "TranslateString" and not marcados and not ("tl/None/common." in arq and _DE_QUEM_FAZ.search(e.get("new") or "")):
                self.texto(onde, e.get("new") or "")
            elif nome == "SLDisplayable" and not marcados and e.get("positional") and re.search("text|label", getattr(e.get("displayable"), "__name__", ""), re.I):
                p = e["positional"][0]
                if isinstance(p, str) and (ls := literais(p)) and len(ls) == 1 and re.match(r"[uU]?[\"']", p.strip()):
                    self.texto(onde, ls[0][1])
            pilha += [(v, linha) for k, v in reversed(list(e.items())) if k not in ("next", "after", "statement_start", "name", "_name", "filename")]
            pilha += [(v, linha) for v in (*reversed(x.itens), *reversed(list(x.mapa.values())))]

    def python(self, s, arq, linha, marcados):
        if not isinstance(s, str) or '"' not in s and "'" not in s:
            return
        for antes, t, k in literais(s):
            if re.search(r"\.(?:ttf|otf|ttc|woff2?)$", t, re.I):
                self.fontes_usadas[t] = None
            elif marcados:
                if antes in ("_", "__"):
                    self.do_motor(f"{arq.removesuffix('c')}:{linha + k - 1}", t)
            elif antes in ("_", "__", "_p") or antes in _DE_TELA or solta(t):
                self.texto(f"{arq.removesuffix('c')}:{linha + k - 1}", paragrafos(t) if antes == "_p" else t)

    def onde(self, fonte):
        """O arquivo da FONTE que um script cita, se ela é do jogo."""
        return next((n for n in (fonte, "fonts/" + fonte) if n in self.dentro), None)

    def letras(self, usa):
        return {self.longo(n): self.dentro[n] for f in self.fontes_usadas if (n := self.onde(f))}

    def fracas(self, precisa):
        """{fonte do jogo: as letras de PRECISA que ela não tem}."""
        r = {}
        for f in self.fontes_usadas:
            n = self.onde(f)
            tem = n and textos.letras_da_fonte(self.completadas.get(self.longo(n)) or self.dentro[n]())
            if tem and (faltam := sorted(c for c in precisa if ord(c) not in tem)) and textos.que_escrevem({f: tem}):
                r[f] = "".join(faltam)
        return r

    def gravar(self, trocas):
        de = {self.itens[c]: t for c, t in self.novos(trocas).items()}
        dados = {"textos": de, "lingua": self.pronta, "direita": self.para.split("-")[0] in ("ar", "he", "fa", "ur", "yi", "ug", "ps", "sd", "ckb"),
                 "fontes": self.fracas({c for t in de.values() for c in t if c.isalpha() or c in "¿¡«»“”‘’–—…ºª"})}
        return {self.longo("zz_traducao.json"): json.dumps(dados, ensure_ascii=False).encode(), self.longo("zz_traducao.rpyc"): _rpyc(_LINGUA_RENPY, self.chave_dos_scripts, self.campos)}


# ─── LÖVE ───────────────────────────────────────────────────────────────────

# Quem recebe estes textos não os mostra a quem joga: são arquivos, moldes de busca, avisos para quem fez o jogo.
_NAO_MOSTRA = re.compile(r"(?:^print|(?:^|[.:])(?:require|error|assert|new(?:Image|Font|ImageFont|BMFont|Shader|Source|File|FileData|ImageData|Video|Canvas|Thread)|setNewFont|p?open|g?match|find|gsub|rep|byte|sub|isDown|"
                         r"load(?:file|string)?|dofile|read|write|append|lines|getInfo|exists|is(?:File|Directory)|setTitle|setIdentity|createDirectory|mkdir|remove|rename|setBlendMode|setDefaultFilter|send|getenv|execute|date|"
                         r"log|trace|debug|warn|info|[gs]et_?[Ii]tem|declare|class|extend))$")
_CAMPO_DE_TELA = re.compile(r"(?:^|_|[a-z](?=[A-Z]))(?:text|title|name|label|desc\w*|message|msg|tooltip|hint|caption|dialog\w*|lines?|say|prompt|button|header|subtitle|question|answer|options?|quote|help|plural|singular|display\w*)\d*$", re.I)
_ALINHAR = {"center", "left", "right", "justify"}
_SHADER = re.compile(r"\b(?:vec[234]|uniform|varying|extern|float|sampler2D)\b.*[;{]", re.S)
_LETRAS_DO_LOVE = {c for a, b in ((0x20, 0x7e), (0xa0, 0xff), (0x106, 0x107), (0x10c, 0x10d), (0x111, 0x111), (0x11e, 0x11f), (0x130, 0x131), (0x141, 0x142), (0x152, 0x153), (0x15e, 0x161), (0x178, 0x178), (0x17d, 0x17e),
                                  (0x2013, 0x2014), (0x2018, 0x201a), (0x201c, 0x201e), (0x2020, 0x2022), (0x2026, 0x2026), (0x2039, 0x203a), (0x20ac, 0x20ac), (0x2122, 0x2122)) for c in range(a, b + 1)}


def _so_de_ler(t):
    """T não serve para mais nada num programa: é uma frase inteira, ou leva marcas de cor e de efeito."""
    return len(re.findall(r"[^\W\d_]{2,}", t)) > 3 or bool(re.search(r"\w[^\W\d_]\s+\S.*[^\W\d_][.!?…]", t, re.S)) or bool(re.match(r"\[[^\]\n]+\][^\[\]]*\w|\{[^}\n]+\}[^{}]*\w|<[^>\n]+>[^<>]*\w", t))


class Love(Jogo):
    """Os textos do código de um jogo LÖVE. As frases inteiras são trocadas no próprio código. As curtas podem ter outro uso nele: o jogo
    ganha um script que as troca na hora de desenhar, e a lógica não muda."""
    nome = "LÖVE"

    @classmethod
    def achar(cls, lugar, para):
        raizes = [n[:-8] for n in lugar.nomes if n == "main.lua" or n.endswith("/main.lua")]
        return [cls(lugar, para, r) for r in raizes if not any(r != o and r.startswith(o) for o in raizes) and (r + "conf.lua" in lugar.nomes or b"love." in lugar.ler(r + "main.lua"))]

    def __init__(self, lugar, para, raiz):
        super().__init__()
        self.lugar, self.raiz, self.arquivo, self.compilado, self.no_codigo = lugar, raiz, raiz + "main.lua", False, {}
        scripts, chaves, padrao, propria = {}, set(), False, False
        for n in sorted(n for n in lugar.nomes if n.startswith(raiz) and n.lower().endswith(".lua")):
            b = lugar.ler(n)
            if b[:3] in (b"\x1bLJ", b"\x1bLu"):
                self.compilado = True
                self.meus.add(n)
            elif textos.ler(n, b) is None:  # as tabelas de textos, uma por língua, são do leitor delas
                self.meus.add(n)
                try:
                    scripts[n] = textos.decodificar(b)[2]
                except ValueError:
                    continue
                padrao = padrao or bool(re.search(r"\bsetNewFont\s*\(\s*[\d)]|\bnewFont\s*\(\s*[\d)]", scripts[n]))
                propria = propria or bool(re.search(r"\bnew(?:Image|BM)?Font\b", scripts[n]))
        self.letra_padrao = padrao or not propria
        _, de_outras = textos.conjuntos(list(scripts), para)
        for n, s in scripts.items():
            if n in de_outras or os.path.basename(n) in ("zz_traducao.lua", "conf.lua"):
                continue
            for x in textos.lua(s):
                if x.uso:
                    chaves.add(x.texto)
                    continue
                de_tela = _CAMPO_DE_TELA.search(x.campo) or re.search(r"(?:^|[.:])(?:printf?|newText|setf?|addf?|say|speak|talk|notify|showMessageBox)$", x.quem)
                if x.texto not in _ALINHAR and not _NAO_MOSTRA.search(x.quem) and not _SHADER.search(x.texto) and not _ARQUIVO.search(x.texto) and (de_tela or frase(x.texto)):
                    self.texto(f"{n[len(raiz):]}:{s.count(chr(10), 0, x.ini) + 1}", x.texto)
                    if _so_de_ler(x.texto):
                        self.no_codigo.setdefault(n, []).append(x)
        self.no_codigo = {n: xs for n, todos in self.no_codigo.items() if (xs := [x for x in todos if x.texto not in chaves])}
        if self.compilado:
            self.avisos.append("parte do código deste jogo já vem compilada: os textos que estão ali ficaram como eram")

    def letras(self, usa):
        """A letra que vem com o LÖVE só escreve com o alfabeto latino: em outro, o jogo ganha uma."""
        return {self.raiz + "zz_letra.ttf": lambda: b""} if self.letra_padrao and any(ord(c) not in _LETRAS_DO_LOVE for c in usa) else {}

    def gravar(self, trocas):
        def limpo(t):
            return t.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
        de = {self.itens[c]: t for c, t in self.novos(trocas).items()}
        outras = sorted({c for t in de.values() for c in t if ord(c) > 127})
        sem = {c: textos.caber(c, set(range(32, 127)))[0] for c in outras}
        r = {}
        for n, xs in self.no_codigo.items():
            marca, codec, s = textos.decodificar(self.lugar.ler(n))
            partes, p = [], 0
            for x in xs:
                if x.texto in de:
                    partes += [s[p:x.ini], textos.em_lua(de[x.texto])]
                    p = x.fim
            if partes and codec == "utf-8" and textos.esqueleto_lua(novo := "".join(partes) + s[p:]) == textos.esqueleto_lua(s):
                r[n] = marca + novo.encode("utf-8", "surrogateescape")
        trocados = {x.texto for n in r for x in self.no_codigo[n]} - {x.texto for n, xs in self.no_codigo.items() if n not in r for x in xs}
        linhas = [("=sem", " ".join(f"{c}={x}" for c, x in sem.items() if x != c)), ("=alta", " ".join(f"{c}={c.upper()}" for c in outras if c.upper() != c and len(c.upper()) == 1)),
                  ("=usa", "".join(c for c in outras if c.isalpha())), *((limpo(a), limpo(b) + ("\t1" if a in trocados else "")) for a, b in de.items())]
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "traducao.lua"), "rb") as f:
            r |= {self.raiz + "zz_traducao.lua": f.read(), self.raiz + "zz_traducao.txt": "".join(f"{a}\t{b}\n" for a, b in linhas).encode("utf-8", "surrogateescape")}
        b, chama = r.get(self.arquivo) or self.lugar.ler(self.arquivo), b'pcall(require, "zz_traducao")'
        if b[:1] == b"\x1b":  # compilado: quem abre é outro, e chama este
            r |= {self.raiz + "zz_main.lua": b, self.arquivo: chama + b' return love.filesystem.load("zz_main.lua")(...)\n'}
        elif chama not in b[:80]:
            bom = b[:3] if b[:3] == b"\xef\xbb\xbf" else b""
            r[self.arquivo] = bom + chama + b" " + b[len(bom):]
        return r


# ─── RPG Maker XP, VX e VX Ace ──────────────────────────────────────────────

_RGSS_NOMES = {"display_name": "displayName", "currency_unit": "currencyUnit", "words": "terms", "weapon_types": "weaponTypes", "armor_types": "armorTypes",
               "skill_types": "skillTypes", "description": "description"}


class Rgss(Jogo):
    """Os dados do RPG Maker antigo são os do MV gravados pelo Ruby: viram o JSON que o leitor do MV entende, e o que ele troca volta para o lugar."""
    nome = "RPG Maker XP/VX/VX Ace"

    @classmethod
    def achar(cls, lugar, para):
        pacotes = [n for n in lugar.nomes if n.lower().endswith(antigos.RGSS_EXT)]
        soltos = {}
        for n in lugar.nomes:
            if antigos.RGSS_DADOS.search("/" + n):
                soltos.setdefault(n.rsplit("/", 2)[0] if n.count("/") > 1 else "", []).append(n)
        return [x for a in pacotes if (x := cls._abrir(lugar, a, None))] or [x for ns in soltos.values() if (x := cls._abrir(lugar, ns[0], ns))]

    @classmethod
    def _abrir(cls, lugar, arquivo, soltos):
        try:
            return cls(lugar, arquivo, soltos)
        except (formatos.Erro, ValueError, IndexError, struct.error):
            return None

    def __init__(self, lugar, arquivo, soltos):
        super().__init__()
        self.arquivo, self.pacote, self.partes, self.de = arquivo, None if soltos else lugar.ler(arquivo), {}, {}
        self.meus |= set(soltos or [arquivo])
        if soltos:
            fontes = {n: lugar.ler(n) for n in soltos}
        else:
            fontes = {n: antigos.rgss_ler(self.pacote, o) for n, o in antigos.rgss_indice(self.pacote).items() if antigos.RGSS_DADOS.search("/" + n)}
        for n, b in fontes.items():
            base = os.path.splitext(os.path.basename(n))[0]
            if not textos.RPG.search(f"data/{base}.json"):
                continue
            try:
                d = antigos.Marshal(b).ler()
                leitor = textos.RpgMaker(json.dumps(self._mv(d), ensure_ascii=False).encode(), f"data/{base}.json")
            except (formatos.Erro, ValueError, IndexError, struct.error, RecursionError):
                self.ruins.append(n)
                continue
            self.partes[n] = b, d, leitor
            for c, t in leitor.itens.items():
                k = self.chave(f"{base}: {c}")
                self.itens[k], self.de[k] = t, (n, c)

    def _mv(self, x):
        if isinstance(x, antigos.Texto):
            return x.decode("utf-8", "replace")
        if isinstance(x, bytes):
            return None
        if isinstance(x, antigos.Objeto):
            return {self._nome(k): self._mv(v) for k, v in x.items()}
        if isinstance(x, list) and x and all(isinstance(v, antigos.Objeto) and "@code" in v for v in x):
            return self._comandos(x)
        if isinstance(x, list):
            # Uma tabela do Ruby vem em pares: a chave também conta, para a volta achar o mesmo lugar.
            return [[self._mv(v[0]), self._mv(v[1])] if isinstance(v, tuple) else self._mv(v) for v in x]
        return x

    @staticmethod
    def _nome(k):
        k = k.lstrip("@")
        return _RGSS_NOMES.get(k, k)

    def _comandos(self, x):
        """No XP a fala começa no próprio comando 101: cada caixa vira uma sequência de um código só, e a vizinha usa o outro."""
        r, cod = [], 401
        for v in x:
            j = {self._nome(k): self._mv(y) for k, y in v.items()}
            ps = j.get("parameters") or []
            if j["code"] == 101 and len(ps) == 1 and isinstance(ps[0], str):
                cod = 405 if cod == 401 else 401
                j["code"] = cod
            elif j["code"] == 401 and r and r[-1]["code"] in (401, 405):
                j["code"] = r[-1]["code"]
            r.append(j)
        return r

    def gravar(self, trocas):
        por, feitos = {}, {}
        for k, t in self.novos(trocas).items():
            n, c = self.de[k]
            por.setdefault(n, {})[c] = t
        for n, tr in por.items():
            b, d, leitor = self.partes[n]
            lugares = {}
            self._juntar(d, json.loads(leitor.gravar(tr)), lugares)
            partes, p = [], 0
            for ini, (fim, novo) in sorted(lugares.items()):
                partes += [b[p:ini], antigos.numero_ruby(len(novo)), novo]
                p = fim
            feitos[n] = b"".join(partes) + b[p:]
        if self.pacote is None or not feitos:
            return feitos
        return {self.arquivo: antigos.rgss_trocar(self.pacote, feitos)}

    def _juntar(self, x, novo, lugares):
        if isinstance(x, antigos.Texto):
            if isinstance(novo, str) and novo != x.decode("utf-8", "replace"):
                lugares[x.ini] = x.fim, novo.encode("utf-8")
        elif isinstance(x, antigos.Objeto):
            for k, v in x.items():
                self._juntar(v, novo[self._nome(k)], lugares)
        elif isinstance(x, (list, tuple)):
            for a, b in zip(x, novo):
                self._juntar(a, b, lugares)


MOTORES = (Renpy, Love, Rgss)


def achar(lugar, para):
    """Os leitores dos jogos que há em LUGAR."""
    from textos_godot import Godot  # estes partem da classe Jogo
    from textos_unity import Unity
    return [x for m in (*MOTORES, Godot, Unity) for x in m.achar(lugar, para)]
