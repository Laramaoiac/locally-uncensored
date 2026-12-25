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

    def letras(self):
        """{nome: como ler} das fontes de letra que estão dentro dos pacotes do jogo."""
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

    def letras(self):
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


MOTORES = (Renpy,)


def achar(lugar, para):
    """Os leitores dos jogos que há em LUGAR."""
    return [x for m in MOTORES for x in m.achar(lugar, para)]
