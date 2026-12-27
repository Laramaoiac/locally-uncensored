"""Os textos que uma pessoa lê dentro de cada tipo de arquivo, e como trocá-los sem mexer em mais nada.

Cada leitor dá {chave: texto} e grava o mesmo arquivo com só esses textos trocados: nos arquivos de texto, o resto
fica byte por byte como estava. Nomes de arquivo, endereços, identificadores e códigos não entram na lista.
"""

import collections
import html
import io
import json
import os
import re
import struct
import unicodedata
import zipfile

import antigos
import apk
import idioma

GRANDE = 64 << 20  # um arquivo de texto maior que isto não é de textos

# ─── é para uma pessoa ler? ─────────────────────────────────────────────────

_NAO = re.compile(
    r"[a-z][a-z0-9+.-]*://\S*|www\.\S+|mailto:\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+"  # endereços
    r"|#[0-9A-Fa-f]{3,8}|0x[0-9A-Fa-f]+|[0-9A-Fa-f]{16,}|[A-Za-z0-9+/_=-]{40,}|--?[a-z][\w=.-]*|/[\w-]+"  # cores, números, chaves, opções de comando
    r"|[\w$~.@-]*[/\\][\w$~.@/\\{}%-]*[/\\.][\w$~.@/\\{}%-]*|[\w$-]+(?:\.[\w$-]+)*\.(?:[a-z][a-z0-9]{1,4}|[A-Z0-9]{2,4})"  # caminhos e arquivos
    r"|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+(?:\(\))?|[A-Za-z][A-Za-z0-9]*(?:[_-][A-Za-z0-9]+)*[_][A-Za-z0-9_-]*|_\w+"  # a.b.C e nome_de_variavel
    r"|[a-z]+[0-9]*(?:[A-Z][a-z0-9]*)+|[a-z]+(?:-[a-z0-9]+)+|(?:[A-Z][a-z0-9]+){3,}|[a-z]+[0-9]+[a-z0-9]*|[A-Za-z]")
_SQL = re.compile(r"\s*(?:SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|PRAGMA)\s+(?:\*|INTO|FROM|TABLE|INDEX|TRIGGER|VIEW|\w+\s+SET|\w+(?:,\s*\w+)*\s+FROM)\b")
_CODIGO = re.compile(r"[;{}]\s*$|^\s*(?:function|var|let|const|return|import|#include|uniform|varying|precision|attribute|void|if\s*\()\b|=>|==|&&|\|\||\w\(\)|</?\w+\s*/?>\s*</", re.M)
# Siglas, marcas e nomes de línguas na própria língua: iguais em qualquer tradução.
_IGUAIS = set("ok hp mp xp fps gps usb wifi wi-fi cpu gpu ram vram id url dpi hud npc bluetooth google facebook youtube twitter instagram whatsapp android ios iphone windows linux steam pdf "
              "html".split()) | {x.propria.lower() for x in idioma.LINGUAS.values()}


def vale(texto):
    """TEXTO é para uma pessoa ler, e não um nome de arquivo, um endereço ou um pedaço de código."""
    t = idioma.sem_codigos(texto).strip()
    if len(idioma.LETRA.findall(t)) < 2 and not re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", t):
        return False
    if t.lower().strip(" :") in _IGUAIS or re.fullmatch(r"(?:%[-#]?[A-Za-z]|[\W\d_])+", t):  # ... ou uma data por montar
        return False
    if " " not in t and "\n" not in t:
        return not _NAO.fullmatch(t.strip("\"'()[]:;,.!?…"))
    return not _SQL.match(t) and not (_CODIGO.search(t) and not re.search(r"[.!?…]\s|\w+ \w+ \w+ \w+", _CODIGO.sub(" ", t)))


def frase(texto):
    """Mais que uma palavra solta: serve quando não dá para saber para que o texto é usado."""
    t = idioma.sem_codigos(texto).strip()
    return vale(texto) and (" " in t and bool(re.search(r"[^\W\d_]{2,}\s+\S*[^\W\d_]", t)) or bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff\u0e00-\u0e7f]{2,}", t))
                            or bool(re.fullmatch(r"[A-ZÀ-Þ][^\W\d_]+[!?…:.]*", t)))


# ─── arquivos de texto ──────────────────────────────────────────────────────

_BOMS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))


def decodificar(b):
    """(marca do começo, codificação, texto). ValueError se não é um arquivo de texto."""
    for bom, c in _BOMS:
        if b.startswith(bom):
            return bom, c, b[len(bom):].decode(c)
    if b"\0" in b[:4096]:
        raise ValueError("não é texto")
    try:
        return b"", "utf-8", b.decode("utf-8")
    except UnicodeDecodeError:
        pass
    # Os jogos antigos da Ásia: a codificação certa é a que dá letras que aquela língua usa.
    for c, faixa in (("cp932", r"[\u3040-\u30ff]"), ("gb18030", r"[的一是了不我有在你人这个为上中大到说们来]"), ("euc_kr", r"[\uac00-\ud7af]"), ("cp1251", r"[а-я]{3}")):
        try:
            t = b.decode(c)
        except UnicodeDecodeError:
            continue
        if len(re.findall(faixa, t)) * 12 > len(re.findall(r"[^\x00-\x7f]", t)):
            return b"", c, t
    return b"", "cp1252", b.decode("cp1252", "surrogateescape")


def sem_acento(t):
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


class Leitor:
    """itens: {chave: texto}. prontas: {língua: {chave: texto}}, o que o próprio programa já traz traduzido. fontes: {nome: letras que ela tem}, se der para saber."""
    nome, fontes = "textos", {}
    por_nome = False  # a chave de cada texto é a mesma em todas as línguas

    def __init__(self):
        self.itens, self.avisos, self.prontas = {}, [], {}

    def chave(self, c):
        """C, ou C com um número se já houver outra igual."""
        n, base = 2, c
        while c in self.itens:
            c, n = f"{base}~{n}", n + 1
        return c

    def novos(self, trocas):
        return {c: t for c, t in trocas.items() if c in self.itens and t and t != self.itens[c]}


class Trechos(Leitor):
    """Um arquivo de texto: cada item é um trecho dele, trocado no lugar."""

    def __init__(self, dados):
        super().__init__()
        self.bom, self.codec, self.s = decodificar(dados)
        self.quebra = "\r\n" if "\r\n" in self.s else "\n"
        self.onde = {}

    def achou(self, chave, ini, fim, texto, escrever=None):
        """O trecho de INI a FIM diz TEXTO; ESCREVER devolve o texto novo do jeito que este arquivo escreve."""
        chave = self.chave(chave)
        self.itens[chave], self.onde[chave] = texto, (ini, fim, escrever)

    def gravar(self, trocas):
        r, p = [], 0
        for ini, fim, novo in sorted((*self.onde[c][:2], (self.onde[c][2] or str)(t)) for c, t in self.novos(trocas).items()):
            if ini < p:
                continue  # dois itens no mesmo trecho: vale o primeiro
            r += [self.s[p:ini], novo]
            p = fim
        s = "".join(r) + self.s[p:]
        try:
            return self.bom + s.encode(self.codec, "surrogateescape")
        except UnicodeEncodeError:
            self.avisos.append(f"o arquivo usa uma codificação antiga ({self.codec}) que não tem todas as letras desta língua: algumas ficaram sem acento")
            f = self.codec
            return self.bom + "".join(c if _cabe(c, f) else sem_acento(c) if _cabe(sem_acento(c), f) else "?" for c in s).encode(f, "surrogateescape")


def _cabe(c, codec):
    try:
        c.encode(codec, "surrogateescape")
        return True
    except UnicodeEncodeError:
        return False


# ── JSON ──

_JSON = re.compile(r'"(?:[^"\\]|\\.)*"|[{}\[\],:]|[^\s{}\[\],:"]+', re.S)
# Num JSON qualquer, só o que está em campos com estes nomes, ou que é claramente uma frase.
_CAMPOS = re.compile(r"(?:^|_|(?<=[a-z])(?=[A-Z]))(?:text|title|desc|description|label|message|msg|dialog|dialogue|line|lines|caption|tooltip|hint|content|subtitle|question|answer|options?|"
                     r"choices?|speech|say|story|quote|summary|header|body|button|display|prompt|help|tip|lore|flavor|quest|objective|speaker|menu|greeting|reply|warning|error|success)s?\d*$", re.I)
_NAO_CAMPOS = re.compile(r"(?:^|_|(?<=[a-z])(?=[A-Z]))(?:id|ids|key|keys|type|class|file|filename|path|src|url|uri|href|icon|image|img|sprite|sound|audio|music|font|color|colour|style|tag|tags|code|ref|"
                         r"target|event|action|script|command|function|method|layer|layout|anim|animation|locale|lang|language|version|format|mime|hash|token|package|model|texture|shader|material|namespace|schema|engine)$", re.I)
_NOME = re.compile(r"(?:^|_|(?<=[a-z])(?=[A-Z]))names?$", re.I)  # só vale ao lado de uma descrição
_DE_CODIGO = re.compile(r"(?:^|/)(?:META-INF|org|com|net|io|kotlin|kotlinx|okhttp3|javax?|google|node_modules|site-packages|jre|licen[sc]es?)/|(?:^|/)[^/]*licen[sc]e[^/]*$|(?:^|/)(?:notice|copying|robots|authors)\b"
                        r"|(?:^|/)(?:package(?:-lock)?|tsconfig|composer|bower)\.json$", re.I)
TRADUZIVEL = re.compile(r"(?:^|/)(?:i18n|l10n|intl|locales?|langs?|languages?|localizations?|localisations?|translations?|strings?|messages?|dialogs?|dialogues?|textos?|texts?|subtitles?|"
                        r"story|stories|quests?|conversations?|[^/]*[._-](?:strings|lang|i18n|text|dialog|dialogue)|[a-z]{2}(?:[-_][A-Za-z]{2,4})?|english|"
                        r"[^/]*[._-](?:en|en[-_]us|english))(?:/|\.\w+$)", re.I)


def valores_json(s):
    """[(caminho, começo, fim)] de cada valor de texto de S, com as aspas."""
    pilha, chave = [], False
    for m in _JSON.finditer(s):
        c = m[0]
        if c == "{":
            pilha.append([True, None])
            chave = True
        elif c == "[":
            pilha.append([False, 0])
            chave = False
        elif c in ("}", "]"):
            if pilha:
                pilha.pop()
            chave = False
        elif c == ",":
            if pilha and pilha[-1][0]:
                chave = True
            elif pilha:
                pilha[-1][1] += 1
        elif c == ":":
            chave = False
        elif c[0] == '"':
            if chave:
                try:
                    pilha[-1][1] = json.loads(c, strict=False)
                except ValueError:
                    pilha[-1][1] = c[1:-1]
            else:
                yield tuple(p[1] for p in pilha), m.start(), m.end()


def caminho_legivel(c):
    return "".join(f"[{x}]" if isinstance(x, int) else f".{x}" for x in c).lstrip(".")


class Json(Trechos):
    nome = "JSON"
    por_nome = True

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        self.cru = bool(re.search(r"[^\x00-\x7f]", self.s)) or "\\u" not in self.s  # acentos como letra, e não como \u00e1
        todos = [(c, i, f, json.loads(self.s[i:f], strict=False)) for c, i, f in valores_json(self.s)]
        todos, outras = self.por_lingua(todos)
        for c, i, f, t in self.escolher(todos, nome):
            self.achou(caminho_legivel(c), i, f, t, self.escrever)
            for li, x in outras.get(c, {}).items():
                self.prontas.setdefault(li, {})[list(self.itens)[-1]] = x

    @staticmethod
    def por_lingua(todos):
        """Num JSON que traz as línguas lado a lado ({"en": {…}, "fr": {…}}), só a de onde se traduz, e o que há nas outras."""
        filhos = {}
        for c, *_ in todos:
            for d, k in enumerate(c):
                if isinstance(k, str):
                    filhos.setdefault(c[:d], {}).setdefault(k)
        niveis = {}
        for pai, ks in filhos.items():
            if len(ks) < 2 or len(ks) > 120:
                continue
            linguas = {k: li for k in ks if (li := idioma.etiqueta(k))}
            if len(set(linguas.values())) * 2 > len(ks) and ("en" in linguas.values() or len(set(linguas.values())) > 3):
                niveis[pai] = linguas, next((k for k, li in linguas.items() if li == "en"), next(iter(linguas)))
        if not niveis:
            return todos, {}
        ficam, outras = [], {}
        for x in todos:
            c = x[0]
            d = next((d for d in range(len(c)) if c[:d] in niveis and c[d] in niveis[c[:d]][0]), None)
            if d is None:
                ficam.append(x)
                continue
            linguas, base = niveis[c[:d]]
            if c[d] == base:
                ficam.append(x)
            elif x[3].strip():
                outras.setdefault((*c[:d], base, *c[d + 1:]), {})[linguas[c[d]]] = x[3]
        return ficam, outras

    def escrever(self, t):
        return json.dumps(t, ensure_ascii=not self.cru)

    def escolher(self, todos, nome):
        bons = [x for x in todos if vale(x[3])]
        # Um arquivo de traduções: quase tudo nele é texto, e cada um tem a sua chave.
        if TRADUZIVEL.search(nome) and len(bons) * 2 > len(todos) or \
                len(todos) >= 5 and sum(frase(x[3]) for x in todos) * 10 > 7 * len(todos) and len({x[0][-1:] for x in todos}) * 2 > len(todos):
            return [x for x in bons if not (isinstance(x[0][-1] if x[0] else None, str) and _NAO_CAMPOS.search(x[0][-1]) and not frase(x[3]))]
        r, descritos = [], {x[0][:-1] for x in bons if x[0] and _CAMPOS.search(str(x[0][-1])) and " " in x[3]}
        for x in bons:
            campo = next((c for c in reversed(x[0]) if isinstance(c, str)), "")
            if _NAO_CAMPOS.search(campo):
                continue
            if (_CAMPOS.search(campo) or _NOME.search(campo) and x[0][:-1] in descritos) and frase(x[3]) or len(re.findall(r"[^\W\d_]{2,}", x[3])) >= 4 and re.search(r"[.!?…,'’]|^[A-Z]", x[3]):
                r.append(x)
        return r


# ── RPG Maker MV e MZ ──

RPG = re.compile(r"(?:^|/)data/(?:Map\d{3,}|Actors|Armors|Classes|CommonEvents|Enemies|Items|Skills|States|System|Troops|Weapons)\.json$")
_BANCO = {"Actors": "name nickname profile", "Classes": "name", "Skills": "name description message1 message2", "Items": "name description", "Weapons": "name description",
          "Armors": "name description", "Enemies": "name", "States": "name message1 message2 message3 message4"}
_LARGURA = 52  # letras que cabem numa linha da caixa de mensagem, com a letra padrão


def _ocupa(t):
    """Quantas letras T ocupa na tela: as cores não ocupam nada, e no lugar de um nome ou de um número entram umas seis."""
    t = idioma.CODIGO.sub(lambda m: "aaaaaa" if re.match(r"\\[NVPnvp][\[<]|[{%$]|\[[a-z_][\w.!]*\]$", m[0]) else "", t)
    return sum(2 if ord(c) >= 0x1100 else 1 for c in t)


def quebrar(texto, largura):
    """TEXTO em linhas de até LARGURA letras; quem escreve sem espaços quebra em qualquer letra."""
    linhas = []
    for p in texto.split("\n"):
        atual, n = "", 0
        for x in re.findall(r"\s*[\u3000-\u9fff\uac00-\ud7af\uff00-\uffef]|\s*[^\s\u3000-\u9fff\uac00-\ud7af\uff00-\uffef]+", p) or [""]:
            t = _ocupa(x)
            if n and n + t > largura and not re.match(r"\s*[、。，．！？」』）,.!?…)]", x):
                linhas.append(atual)
                x = x.lstrip()
                atual, n = "", 0
                t = _ocupa(x)
            atual += x
            n += t
        linhas.append(atual)
    return linhas


class RpgMaker(Json):
    """As falas vêm uma linha por comando: vão inteiras para a tradução e voltam quebradas na largura da caixa."""
    nome = "RPG Maker"

    def escolher(self, todos, nome):
        onde = {c: (i, f, t) for c, i, f, t in todos}
        d = json.loads(self.s, strict=False)
        base = os.path.splitext(os.path.basename(nome))[0]
        self.falas = {}
        r = []

        def um(c):
            if c in onde and vale(onde[c][2]):
                r.append((c, *onde[c]))
        if base in _BANCO:
            for i, x in enumerate(d):
                for campo in _BANCO[base].split() if isinstance(x, dict) else ():
                    um((i, campo))
        if base == "System":
            um(("currencyUnit",))
            for c in onde:
                if c[0] in ("terms", "armorTypes", "elements", "equipTypes", "skillTypes", "weaponTypes"):
                    um(c)
            return r
        if base.startswith("Map"):
            um(("displayName",))
        for c, lista in self.listas(d):
            self.comandos(c, lista, um)
        return r

    def listas(self, x, c=()):
        """As listas de comandos, em qualquer lugar do arquivo."""
        if isinstance(x, dict):
            if isinstance(x.get("list"), list) and any(isinstance(k, dict) and "code" in k for k in x["list"]):
                yield (*c, "list"), x["list"]
            else:
                for k, v in x.items():
                    yield from self.listas(v, (*c, k))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                yield from self.listas(v, (*c, i))

    def comandos(self, c, lista, um):
        i = 0
        while i < len(lista):
            k = lista[i]
            cod, ps = k.get("code"), k.get("parameters") or []
            if cod == 101 and len(ps) > 4:
                um((*c, i, "parameters", 4))  # quem fala, no MZ
                rosto = bool(ps[0])
            elif cod == 101:
                rosto = bool(ps and ps[0])
            if cod == 102 and ps and isinstance(ps[0], list):
                for j in range(len(ps[0])):
                    um((*c, i, "parameters", 0, j))
            elif cod in (320, 324, 325) and len(ps) > 1:
                um((*c, i, "parameters", 1))
            elif cod in (401, 405):
                j = i
                while j < len(lista) and lista[j].get("code") == cod:
                    j += 1
                cs = [(*c, n, "parameters", 0) for n in range(i, j) if lista[n].get("parameters")]
                linhas = [lista[x[-3]]["parameters"][0] for x in cs]
                if all(isinstance(t, str) for t in linhas) and any(vale(t) for t in linhas):
                    self.falas[(*c, i, "fala")] = (cs, linhas, _LARGURA - (12 if cod == 401 and lista[i - 1].get("code") == 101 and rosto else 0))
                i = j
                continue
            i += 1

    def __init__(self, dados, nome=""):
        super().__init__(dados, nome)
        self.partes = {}
        achados = {c: (i, f) for c, i, f in valores_json(self.s)}
        for c, (cs, linhas, largura) in self.falas.items():
            if not all(x in achados for x in cs):
                continue
            chave = self.chave(caminho_legivel(c))
            # Uma linha que acaba frase, ou que é curta, foi quebrada de propósito; as outras são a mesma frase.
            maior = max(map(_ocupa, linhas))
            t = linhas[0]
            for a, b in zip(linhas, linhas[1:]):
                junta = _ocupa(a) > 0.6 * maior and not re.search(r"[.!?…。！？:」』\"”]\s*$", idioma.CODIGO.sub("", a)) and b.strip()
                t = t.rstrip() + ("" if re.search(r"[\u3000-\u9fff]$", t.rstrip()) else " ") + b.lstrip() if junta else t + "\n" + b
            self.itens[chave] = t
            self.partes[chave] = ([achados[x] for x in cs], max(largura, min(maior, 70)))

    def gravar(self, trocas):
        extra = {}
        for c, t in self.novos(trocas).items():
            if c not in self.partes:
                continue
            lugares, largura = self.partes[c]
            linhas = quebrar(t, largura)
            linhas = linhas[:len(lugares) - 1] + ["\n".join(linhas[len(lugares) - 1:])] if len(linhas) > len(lugares) else linhas + [""] * (len(lugares) - len(linhas))
            for n, (lugar, linha) in enumerate(zip(lugares, linhas)):
                extra[f"{c}\0{n}"] = linha
                self.itens[f"{c}\0{n}"], self.onde[f"{c}\0{n}"] = None, (*lugar, self.escrever)
        try:
            return super().gravar({c: t for c, t in trocas.items() if c not in self.partes} | extra)
        finally:
            for c in extra:
                del self.itens[c], self.onde[c]

    def novos(self, trocas):
        return {c: t for c, t in trocas.items() if c in self.itens and (t or "\0" in c) and t != self.itens[c]}


# ── GDevelop ──

GDEVELOP = re.compile(r"(?:^|/)(?:data|code\d*)\.js$")
_GD_CAMPOS = {"text", "string", "labeltext", "placeholder", "initialvalue", "bbtext"}


class GDevelop(Json):
    """O projeto de um jogo GDevelop, que fica num .js: os textos dos objetos e as frases das variáveis."""
    nome = "GDevelop"

    def __init__(self, dados, nome=""):
        Trechos.__init__(self, dados)
        d = antigos.gdevelop_dados(self.s)
        if not d:
            raise ValueError("não é um projeto do GDevelop")
        _, ini, fim = d
        self.cru = True
        for c, i, f in valores_json(self.s[ini:fim]):
            t = json.loads(self.s[ini + i:ini + f], strict=False)
            campo = str(c[-1]).lower() if c else ""
            if vale(t) and ("objects" in c and campo in _GD_CAMPOS or "variables" in c and campo == "value" and frase(t) and " " in t):
                self.achou(caminho_legivel(c), ini + i, ini + f, t, self.escrever)


class GDevelopCodigo(Trechos):
    """Os eventos de um jogo GDevelop, já em JavaScript: o que eles escrevem num texto da tela."""
    nome = "GDevelop"

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        for m in re.finditer(r"\.set(?:Text|String|BBText)\((.*)\);", self.s):
            for x in re.finditer(r'(?:^|\+ *)("(?:[^"\\]|\\.)*")', m[1]):
                try:
                    t = json.loads(x[1], strict=False)
                except ValueError:
                    continue
                if vale(t):
                    self.achou(f"{self.s.count(chr(10), 0, m.start()) + 1}", m.start(1) + x.start(1), m.start(1) + x.end(1), t, lambda n: json.dumps(n, ensure_ascii=False))


# ── CSV ──

_LINGUA_COL = re.compile(r"(?:^|[^a-z])(en|eng|english|en[-_ ]?us|en[-_ ]?gb|source|original|default|text|value|string|texto)(?:$|[^a-z])", re.I)


class Csv(Trechos):
    """Tabelas: a coluna da língua em que o jogo começa, ou as que são texto. O que já houver na língua pedida é aproveitado."""
    nome = "tabela CSV"
    por_nome = True

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        self.sep = max(",;\t|", key=lambda c: self.s[:4000].count(c))
        linhas = list(self.linhas())
        if len(linhas) < 2 or len(linhas[0]) < 2 and not TRADUZIVEL.search(nome):
            return
        cab = [x[2].strip() for x in linhas[0]]
        corpo = linhas[1:]
        self.colunas, cols = {}, []
        for n, c in enumerate(cab):
            if li := idioma.etiqueta(c) or idioma.etiqueta(re.sub(r".*\(([\w-]+)\)\s*$|^(?:text|lang|string)?[_ ]?", r"\1", c, flags=re.I) or c):
                self.colunas[li] = n
        if len(self.colunas) >= 2 or self.colunas and TRADUZIVEL.search(nome):
            cols = [self.colunas.get("en", min(self.colunas.values()))]
        elif len(cab) >= 2 and any(_LINGUA_COL.search(c) for c in cab):
            cols = [next(n for n, c in enumerate(cab) if _LINGUA_COL.search(c))]
        else:
            for n in range(len(cab)):
                vs = [x[n][2] for x in corpo if len(x) > n and x[n][2].strip()]
                if vs and sum(frase(v) for v in vs) * 2 > len(vs) and any(" " in v for v in vs):
                    cols.append(n)
            if cols and all(frase(cab[n]) and " " in cab[n] for n in cols):
                corpo = linhas  # não tinha cabeçalho
        for linha in corpo:
            for n in cols:
                if len(linha) > n and vale(linha[n][2]):
                    ini, fim, t = linha[n]
                    chave = linha[0][2] if 0 not in cols and linha[0][2] else f"{self.s.count(chr(10), 0, ini) + 1}"
                    self.achou(chave if len(cols) == 1 else f"{chave}:{cab[n]}", ini, fim, t, self.escrever)
                    for li, k in self.colunas.items():
                        if k != n and len(linha) > k and linha[k][2].strip():
                            self.prontas.setdefault(li, {})[list(self.itens)[-1]] = linha[k][2]

    def linhas(self):
        """[[(começo, fim, valor)]]: as aspas entram no trecho e saem do valor."""
        linha, p, s, campo = [], 0, self.s, re.compile(rf'"((?:[^"]|"")*)"|([^{re.escape(self.sep)}\r\n]*)')
        while p < len(s):
            m = campo.match(s, p)
            linha.append((m.start(), m.end(), m[1].replace('""', '"') if m[1] is not None else m[2]))
            p = m.end()
            if p < len(s) and s[p] == self.sep:
                p += 1
                if p == len(s):
                    linha.append((p, p, ""))
                continue
            while p < len(s) and s[p] not in "\r\n" + self.sep:  # aspas soltas no meio
                p += 1
            if p < len(s):
                p += 2 if s.startswith("\r\n", p) else 1
            yield linha
            linha = []
        if linha:
            yield linha

    def escrever(self, t):
        return '"' + t.replace('"', '""') + '"' if re.search(rf'["\r\n{re.escape(self.sep)}]|^\s|\s$', t) else t


# ── uma linha por texto ──


def _barras(t, uni=False):
    """Tira as barras de um texto entre aspas."""
    def um(m):
        c = m[1]
        return chr(int(c[1:], 16)) if c[0] == "u" and len(c) == 5 else {"n": "\n", "r": "\r", "t": "\t", "f": "\f"}.get(c, c)
    return re.sub(r"\\(u[0-9A-Fa-f]{4}|.)", um, t, flags=re.S)


def _com_barras(t, aspas='"'):
    return t.replace("\\", "\\\\").replace(aspas, "\\" + aspas).replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")


class Propriedades(Trechos):
    """.properties do Java, .lang, .ini e parecidos: nome = texto."""
    nome = "nome = texto"
    por_nome = True

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        java = nome.lower().endswith(".properties")
        secao = ""
        for m in re.finditer(r"^[ \t]*(?:\[([^\]\r\n]+)\][^\r\n]*|([^#!;=:\s][^=:\r\n]*?)[ \t]*([=:])[ \t]*((?:\\\r?\n|[^\r\n])*))", self.s, re.M):
            if m[1]:
                secao = m[1] + "."
                continue
            cru = m[4].rstrip()
            aspas = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', cru)
            miolo = aspas[1] if aspas else cru
            t = _barras(re.sub(r"\\\r?\n[ \t]*", "", miolo)) if java or aspas else miolo
            if vale(t) and (java or TRADUZIVEL.search(nome) or frase(t)):
                ini = m.start(4) + bool(aspas)
                self.achou(secao + m[2].strip(), ini, ini + len(miolo), t, self.java if java else _com_barras if aspas else lambda x: x.replace("\n", "\\n"))

    def java(self, t):
        t = t.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")
        t = "\\" + t if t.startswith(" ") else t
        return t if self.codec == "utf-8" and re.search(r"[^\x00-\x7f]", self.s) else re.sub(r"[^\x00-\x7e]", lambda m: "".join(
            f"\\u{x:04x}" for x in struct.unpack(f">{len(m[0].encode('utf-16-be')) // 2}H", m[0].encode("utf-16-be"))), t)


class Apple(Trechos):
    nome = ".strings"
    por_nome = True

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        for m in re.finditer(r'(?:"((?:[^"\\]|\\.)*)"|([\w.]+))\s*=\s*"((?:[^"\\]|\\.)*)"\s*;', self.s):
            if vale(t := _barras(m[3])):
                self.achou(_barras(m[1] or m[2]), m.start(3), m.end(3), t, _com_barras)


class Po(Trechos):
    """gettext: a tradução vai no msgstr; o msgid, que é a chave, não muda."""
    nome = "gettext"
    por_nome = True

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        texto = r'((?:[ \t]*"(?:[^"\\]|\\.)*"[ \t]*(?:\r?\n|$))+)'
        for m in re.finditer(rf'^(?:msgctxt[ \t]+{texto})?msgid[ \t]+{texto}(?:msgid_plural[ \t]+{texto})?((?:msgstr(?:\[\d\])?[ \t]+{texto})+)', self.s, re.M):
            ident = self.junta(m[2])
            if not ident:
                continue  # o cabeçalho
            for k, x in enumerate(re.finditer(rf"msgstr(?:\[(\d)\])?[ \t]+{texto}", m[4])):
                ja = self.junta(x[2])
                t = ja or (self.junta(m[3]) if x[1] and x[1] != "0" and m[3] else ident)
                if vale(t):
                    ini = m.start(4) + x.start(2)
                    self.achou(ident[:120] + (f"#{x[1]}" if x[1] else ""), ini, ini + len(x[2].rstrip("\r\n")), t, self.escrever)

    @staticmethod
    def junta(t):
        return "".join(_barras(x) for x in re.findall(r'"((?:[^"\\]|\\.)*)"', t or ""))

    def escrever(self, t):
        ls = t.split("\n")
        ls = [x + "\n" for x in ls[:-1]] + ([ls[-1]] if ls[-1] else [])
        if len(ls) < 2:
            return f'"{_com_barras(t)}"'
        return self.quebra.join(['""', *(f'"{_com_barras(x)}"' for x in ls)])


class Yaml(Trechos):
    """Só o que dá para trocar com certeza: nome: texto, - texto, e os blocos com | e >."""
    nome = "YAML"
    por_nome = True

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        self.linha = re.compile(r"^([ ]*)((?:- +)*)(?:((?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s#:'\"\-\[{&*!|>%@`][^:\r\n]*?|-[^\s:][^:\r\n]*?)) *:(?: +|(?=\r?$)))?([^\r\n]*)", re.M)
        pilha, p = [], 0
        while p < len(self.s):
            m = self.linha.match(self.s, p)
            fim = m.end()
            p = fim + (2 if self.s.startswith("\r\n", fim) else 1)
            if not m[0].strip() or m[4].startswith("#") and not m[3]:
                continue
            recuo = len(m[1]) + len(m[2])
            while pilha and pilha[-1][0] >= recuo:
                pilha.pop()
            chave = m[3].strip("\"'") if m[3] else "-"
            pilha.append((recuo, chave))
            entre = re.match(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')\s*(?:#.*)?$""", m[4])
            v = entre[1] if entre else re.sub(r"\s+#.*$", "", m[4]).rstrip()
            onde = ".".join(c for _, c in pilha)
            if re.fullmatch(r"[|>][+-]?\d*", v):
                bloco = re.compile(rf"(?:[ ]{{{recuo + 1},}}[^\r\n]*(?:\r?\n|$)|[ \t]*(?:\r?\n))+").match(self.s, p)
                if bloco:
                    corpo = bloco[0].rstrip()
                    margem = min((len(x) - len(x.lstrip()) for x in corpo.splitlines() if x.strip()), default=recuo + 2)
                    t = "\n".join(x[margem:] for x in corpo.splitlines())
                    if v[0] == ">":
                        t = re.sub(r"(?<!\n)\n(?!\n)", " ", t)
                    if frase(t):
                        self.achou(onde, p, p + len(corpo), t, lambda n, k=" " * margem, dobra=v[0] == ">": self.quebra.join(
                            (k + x if x else "") for x in (re.sub(r"\n", "\n\n", n) if dobra else n).split("\n")))
                    p = bloco.end()
                continue
            aspas = re.fullmatch(r"\"((?:[^\"\\]|\\.)*)\"|'((?:[^']|'')*)'", v)
            if aspas:
                t = _barras(aspas[1]) if aspas[1] is not None else aspas[2].replace("''", "'")
            elif v[:1] and v[0] in "\"'[{&*!|>%@`" or re.fullmatch(r"(?i)true|false|yes|no|on|off|null|~|[-+.\d][\d.,:eE+-]*", v):
                continue
            else:
                t = v
            if vale(t) and (frase(t) or TRADUZIVEL.search(nome)) and not (m[3] and _NAO_CAMPOS.search(chave) and " " not in t):
                ini = m.start(4)
                self.achou(onde, ini, ini + len(v), t, lambda n, a=aspas and aspas[2] is not None: "'" + n.replace("'", "''") + "'" if a and "\n" not in n else f'"{_com_barras(n)}"')


# ── XML de textos ──


def _escapar(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class XmlDeTextos(Trechos):
    """strings.xml do Android, .resx, .xliff, .ts do Qt e outros em que cada texto tem a sua marca."""
    nome = "XML de textos"
    por_nome = True

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        s = self.s
        if re.search(r"<resources[\s>]", s):
            self.nome, grupo = "strings.xml", ""
            for m in re.finditer(r"<(string-array|plurals|array)\s[^>]*?name=\"([^\"]+)\"|<(string|item)\b([^>]*?)(?<!/)>(.*?)</\3>", s, re.S):
                if m[1]:
                    grupo = m[2]
                    continue
                n = re.search(r'(?:name|quantity)="([^"]+)"', m[4])
                if 'translatable="false"' in m[4] or re.match(r"\s*@[\w+]*[:/]|\s*\?", m[5]):
                    continue
                cd = re.fullmatch(r"\s*<!\[CDATA\[(.*)\]\]>\s*", m[5], re.S)
                t = self.de_android(cd[1] if cd else m[5], bool(cd))
                if vale(t):
                    chave = (grupo + "#" if m[3] == "item" else "") + (n[1] if n else str(len(self.itens)))
                    # Dentro de um CDATA há quem escreva as aspas com barra e quem não: fica como estava.
                    com_barras = not cd or "\\" in cd[1] or not re.search("[\"']", cd[1])
                    self.achou(chave, m.start(5), m.end(5), t, self.para_android if not cd else lambda n, b=com_barras: f"<![CDATA[{self.barras_android(n) if b else n}]]>")
        elif re.search(r"<xliff[\s>]", s):
            self.nome = "XLIFF"
            for m in re.finditer(r"<(?:trans-unit|segment|unit)\b([^>]*)>.*?<source\b[^>]*>(.*?)</source>(\s*)(?:<target\b[^>]*?(?:/>|>(.*?)</target>))?", s, re.S):
                t = html.unescape(m[4] or m[2])
                if vale(t):
                    ini, ident = m.end(3) if m.end() > m.end(3) else m.end(3) - len(m[3]), re.search(r'\bid="([^"]*)"', m[1])
                    self.achou(ident[1] if ident else t[:80], ini, m.end() if m.end() > m.end(3) else ini, t, lambda n: f"<target>{_escapar(n)}</target>")
        elif re.search(r"<TS[\s>]", s):
            self.nome = "Qt"
            for m in re.finditer(r"<source>(.*?)</source>.*?<translation\b[^>]*?(?:/>|>(.*?)</translation>)", s, re.S):
                t = html.unescape(m[2] or m[1])
                if vale(t):
                    ini = s.rindex("<translation", m.start(), m.end())
                    self.achou(html.unescape(m[1])[:80], ini, m.end(), t, lambda n: f"<translation>{_escapar(n)}</translation>")
        elif re.search(r"<root>.*<data ", s, re.S):
            self.nome = ".resx"
            for m in re.finditer(r"<data name=\"([^\"]+)\"(?![^>]*(?:mimetype|type)=)[^>]*>\s*<value>(.*?)</value>", s, re.S):
                if vale(t := html.unescape(m[2])) and not m[1].startswith((">>", "$this.")) or m[1].endswith(".Text") and vale(t):
                    self.achou(m[1], m.start(2), m.end(2), t, _escapar)
        else:
            for m in re.finditer(r"<([\w:.-]+)((?:\s+[\w:.-]+=\"[^\"]*\"|\s+[\w:.-]+='[^']*')*)\s*>([^<>]*)</\1>", s):
                t = html.unescape(m[3])
                n = re.search(r'(?:name|id|key)="([^"]+)"', m[2], re.I)
                if frase(t) and (" " in t.strip() or _CAMPOS.search(m[1]) or TRADUZIVEL.search(nome)):
                    self.achou(n[1] if n else m[1], m.start(3), m.end(3), t, _escapar)
            for m in re.finditer(r"\b([\w:.-]+)=\"([^\"<>]*)\"", s):
                t = html.unescape(m[2])
                if _CAMPOS.search(m[1]) and not _NAO_CAMPOS.search(m[1]) and frase(t) and " " in t.strip():
                    self.achou("@" + m[1], m.start(2), m.end(2), t, lambda n: _escapar(n).replace('"', "&quot;").replace("\n", "&#10;"))

    @staticmethod
    def de_android(t, cd=False):
        t = t.strip()
        if len(t) > 1 and t[0] == t[-1] == '"' and not t.endswith('\\"'):
            t = t[1:-1]
        else:
            t = re.sub(r"\s+", " ", t)
        t = re.sub(r"\\(u[0-9A-Fa-f]{4}|[nt'\"@?\\])", lambda m: chr(int(m[1][1:], 16)) if m[1][0] == "u" else {"n": "\n", "t": "\t"}.get(m[1], m[1]), t)
        return t if cd else re.sub(r"&(?:#\d+|#x[0-9a-fA-F]+|\w+);", lambda m: html.unescape(m[0]) if m[0] not in ("&lt;", "&gt;") else m[0], t)

    @staticmethod
    def barras_android(t):
        t = t.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
        return "\\" + t if t[:1] in ("@", "?") else t

    @staticmethod
    def para_android(t):
        # As marcas (<b>, <xliff:g>) são XML de verdade: as aspas dos atributos ficam como estão.
        return "".join(p if k % 2 else XmlDeTextos.barras_android(re.sub(r"&(?!lt;|gt;)", "&amp;", p).replace("<", "&lt;"))
                       for k, p in enumerate(re.split(r"(</?[A-Za-z][^<>]*>)", t)))


# ── legendas ──


class Legendas(Trechos):
    nome = "legendas"

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        ext = os.path.splitext(nome)[1].lower()
        if ext in (".ass", ".ssa"):
            campos = next((len(m[1].split(",")) for m in re.finditer(r"^Format:([^\r\n]*Text[^\r\n]*)", self.s, re.M)), 10)
            for m in re.finditer(rf"^Dialogue:((?:[^,\r\n]*,){{{campos - 1}}})([^\r\n]*)", self.s, re.M):
                if not re.search(r"\\p[1-9]", m[2]):  # um desenho
                    t = re.sub(r"\s*\\[Nn]\s*", " ", m[2]).replace("\\h", " ")
                    if vale(re.sub(r"\{\\[^}]*\}", "", t)):
                        self.achou(m[1].split(",")[1].strip(), m.start(2), m.end(2), t, lambda n: "\\N".join(quebrar(n, 42)))
            return
        tempo = r"(?:\d+:)?\d+:\d+[,.]\d+"
        for m in re.finditer(rf"^({tempo})[ \t]*(?:-->|,)[ \t]*{tempo}[^\r\n]*\r?\n((?:[^\r\n]*\S[^\r\n]*(?:\r?\n|$))+)", self.s, re.M):
            cru = m[2].rstrip()
            ls = [x.strip() for x in cru.splitlines()]
            conversa = sum(x.startswith(("-", "–")) for x in ls) > 1
            t = "\n".join(ls) if conversa else " ".join(ls)
            if vale(t):
                self.achou(m[1], m.start(2), m.start(2) + len(cru), t, lambda n: self.quebra.join(quebrar(n, 42)))


# ── páginas e livros ──

_BLOCOS = set("address article aside blockquote body br button caption center dd details dialog div dl dt fieldset figcaption figure footer form frame h1 h2 h3 h4 h5 h6 head header hr html iframe img "
              "input legend li link main meta nav noscript ol optgroup option p picture script section select source style summary svg table tbody td template textarea tfoot th thead title tr ul video".split())
_FORA = set("script style code pre kbd samp svg math template textarea noscript".split())


class Html(Trechos):
    """Cada parágrafo vai inteiro, com as marcas de dentro da frase (<b>, <a>), que voltam no lugar certo."""
    nome = "página"
    marca = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<[!?][^>]*>|<(/?)([A-Za-z][\w:.-]*)((?:[^<>\"']|\"[^\"]*\"|'[^']*')*)>", re.S)

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        self.ler(_BLOCOS, _FORA)
        for m in re.finditer(r"\s(alt|title|placeholder|aria-label|content|value)=(\"[^\"<>]*\"|'[^'<>]*')", self.s):
            marca = self.s[self.s.rfind("<", 0, m.start()):m.start()]
            t = html.unescape(m[2][1:-1])
            if not vale(t) or marca.startswith(("</", "<!")) or m[1] == "content" and not re.search(r"(?:name|property)=[\"'](?:og:|twitter:)?(?:description|title)[\"']", marca) \
                    or m[1] == "value" and not re.search(r"type=[\"'](?:submit|button|reset)", marca):
                continue
            self.achou("@" + m[1], m.start(2) + 1, m.end(2) - 1, t, lambda n, a=m[2][0]: html.escape(n, False).replace(a, "&quot;" if a == '"' else "&#39;"))

    def ler(self, blocos, fora):
        ini, fim, dentro, n, mudo = None, None, "", 0, []

        def fechar():
            nonlocal ini, n
            if ini is not None and fim is not None:
                cru = self.s[ini:fim]
                t = re.sub(r"\s+", " ", cru)
                # As marcas que abrem e fecham em volta do parágrafo todo não precisam ir junto.
                while m := re.fullmatch(r"(<([A-Za-z][\w:.-]*)(?:[^<>\"']|\"[^\"]*\"|'[^']*')*>)((?:(?!<\2[\s>]).)*?)(</\2>)", t, re.S):
                    a = cru.index(">", len(m[1]) - 1 if cru.startswith(m[1]) else 0) + 1
                    b = cru.rindex("<")
                    if not cru[a:b].strip():
                        break
                    cru, ini = cru[a:b], ini + a
                    t = re.sub(r"\s+", " ", cru)
                esq = len(cru) - len(cru.lstrip())
                miolo = cru.strip()
                if vale(self.visivel(miolo)):
                    n += 1
                    self.achou(f"{dentro}{n}", ini + esq, ini + esq + len(miolo), self.entra(re.sub(r"\s+", " ", miolo)), self.sai)
            ini = None
        p = 0
        for m in [*self.marca.finditer(self.s), None]:
            solto = self.s[p:m.start() if m else len(self.s)]
            if solto.strip() and not mudo:
                if ini is None:
                    ini = p
                fim = p + len(solto)
            if not m:
                break
            p = m.end()
            nome = (m[2] or "").lower()
            if not nome:
                if m[0].startswith("<!--"):
                    continue
                fechar()
                continue
            vazia = m[3].rstrip().endswith("/")
            if nome in fora or re.search(r"\btranslate=[\"']no", m[3] or ""):
                if m[1]:
                    if nome in mudo:
                        del mudo[mudo.index(nome):]
                elif not vazia:
                    mudo.append(nome)
                if nome in blocos:
                    fechar()
                elif not mudo and ini is not None:
                    fim = p
                continue
            if m[1] and mudo and mudo[-1] == nome:
                mudo.pop()
            if nome in blocos:
                fechar()
                if not m[1]:
                    dentro = nome + " "
            elif not mudo:
                if ini is None:
                    ini = m.start()
                    fim = None
                elif fim is not None and m[1]:
                    fim = p  # a marca que fecha pertence à frase
        fechar()

    @staticmethod
    def visivel(t):
        return html.unescape(Html.marca.sub(" ", t))

    @staticmethod
    def entra(t):
        return "".join(p if p.startswith("<") else html.unescape(p) for p in re.split(r"(<[^<>]*>)", t))

    @staticmethod
    def sai(t):
        return "".join(p if k % 2 else html.escape(p, False) for k, p in enumerate(re.split(r"(</?[A-Za-z][^<>]*>|<!--.*?-->)", t)))


class XmlOdf(Html):
    """O content.xml do LibreOffice: os parágrafos são text:p e text:h."""
    nome = "documento"

    def __init__(self, dados, nome=""):
        Trechos.__init__(self, dados)
        blocos = {x.lower() for x in re.findall(r"</?([A-Za-z][\w:.-]*)", self.s)} - {"text:span", "text:a", "text:s", "text:tab", "text:line-break", "text:soft-page-break", "text:bookmark",
                                                                                     "text:bookmark-start", "text:bookmark-end", "text:reference-mark", "text:note-ref"}
        self.ler(blocos, {"script:event-listeners", "office:styles", "office:automatic-styles", "office:font-face-decls", "office:scripts", "math:math", "text:tracked-changes"})


class XmlOffice(Trechos):
    """Word, PowerPoint e Excel: o parágrafo é cortado em pedaços pela formatação; vão juntos, com marcas onde ela muda."""
    nome = "documento"

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        self.pedacos = {}
        excel, slide = "sharedStrings" in nome, "ppt/" in nome
        par, pre = ("si", "") if excel else ("p", "a:" if slide else "w:")
        for k, m in enumerate(re.finditer(rf"<{pre}{par}(?:\s[^>]*)?>(.*?)</{pre}{par}>", self.s, re.S)):
            if f"<{pre}{par}>" in m[1] or f"<{pre}{par} " in m[1] or "<w:instrText" in m[1]:
                continue  # uma caixa de texto dentro do parágrafo, ou um campo
            runs = []
            for x in re.finditer(rf"<{pre}r(?:\s[^>]*)?>(.*?)</{pre}r>" if f"<{pre}r" in m[1] else r"()", m[1], re.S) if f"<{pre}r>" in m[1] or f"<{pre}r " in m[1] else [m]:
                corpo, base = (m[1], m.start(1)) if x is m else (x[1], m.start(1) + x.start(1))
                jeito = "" if x is m else re.sub(r"<w:lang [^>]*/>|<w:noProof/>|\s(?:lang|altLang|dirty|err|smtClean)=\"[^\"]*\"", "", (re.search(rf"<{pre}rPr\b(?:[^>]*/>|.*?</{pre}rPr>)", corpo, re.S) or [""])[0])
                jeito = "" if re.fullmatch(r"<\w+:rPr\s*(?:/>|>\s*</\w+:rPr>)", jeito) else jeito
                for t in re.finditer(rf"<{pre}t(\s[^>]*)?>(.*?)</{pre}t>|<{pre}(?:br|tab)\s*/>", corpo, re.S):
                    runs.append((base + t.start(), base + t.end(), html.unescape(t[2]) if t[2] is not None else "\n" if "br" in t[0] else "\t", jeito, t[2] is not None))
            if not runs:
                continue
            grupos = []  # [jeito, texto, [trechos]]
            for ini, fim, t, jeito, e_texto in runs:
                if grupos and (grupos[-1][0] == jeito or not t.strip()) and e_texto == grupos[-1][3]:
                    grupos[-1][1] += t
                    grupos[-1][2].append((ini, fim))
                elif not e_texto and grupos:
                    grupos.append([jeito, t, [(ini, fim)], False])
                else:
                    grupos.append([jeito, t, [(ini, fim)], e_texto])
            de_texto = [g for g in grupos if g[3]]
            if len(de_texto) != len(grupos):  # com quebras de linha dentro, cada pedaço é um texto
                for j, g in enumerate(de_texto):
                    if vale(g[1]):
                        self.por(f"{k + 1}.{j + 1}", g[1], [g], pre)
                continue
            t = grupos[0][1] if len(grupos) == 1 else "".join(f"<{j + 1}>{g[1]}</{j + 1}>" if g[1].strip() else g[1] for j, g in enumerate(grupos))
            if vale(t):
                self.por(str(k + 1), t, grupos, pre)

    def por(self, chave, t, grupos, pre):
        chave = self.chave(chave)
        self.itens[chave] = t
        self.pedacos[chave] = (grupos, pre)

    def gravar(self, trocas):
        extra = {}
        for c, t in self.novos(trocas).items():
            grupos, pre = self.pedacos[c]
            ts = [""] * len(grupos)
            if len(grupos) == 1:
                ts[0] = t
            else:
                p, dono = 0, 0  # o que sobra fora das marcas fica com o pedaço de antes
                for m in re.finditer(r"<(\d+)>(.*?)</\1>", t, re.S):
                    ts[dono] += t[p:m.start()]
                    dono = min(int(m[1]) - 1, len(grupos) - 1)
                    ts[dono] += m[2]
                    p = m.end()
                ts[dono] += t[p:]
                ts = [re.sub(r"</?\d+>", "", x) for x in ts]
            for j, (g, x) in enumerate(zip(grupos, ts)):
                for n, (ini, fim) in enumerate(g[2]):
                    k = f"{c}\0{j}.{n}"
                    self.itens[k], self.onde[k] = None, (ini, fim, None)
                    extra[k] = f'<{pre}t xml:space="preserve">{_escapar(x if not n else "")}</{pre}t>' if pre != "a:" else f"<a:t>{_escapar(x if not n else '')}</a:t>"
        try:
            return super().gravar(extra)
        finally:
            for k in extra:
                del self.itens[k], self.onde[k]


# ── texto corrido ──


class Corrido(Trechos):
    """.txt e .md: um item por parágrafo. O código dos .md fica de fora."""
    nome = "texto"

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        md, cerca, n = nome.lower().endswith((".md", ".markdown")), False, 0
        for m in re.finditer(r"[^\r\n]*(?:\r?\n|$)", self.s):
            if not m[0]:
                break
            linha = m[0].strip()
            if md and re.match(r"```|~~~", linha):
                cerca = not cerca
                continue
            if cerca or not linha or md and re.match(r"    |\t|\||<|\[[^\]]+\]:", m[0]):
                continue
            esq = re.match(r"\s*(?:(?:[-*+>]|\d+[.)]|#{1,6})\s+)*(?:\[[ xX]\]\s+)?" if md else r"\s*", m[0]).end()
            t = m[0][esq:].rstrip()
            if vale(t):
                n += 1
                self.achou(str(n), m.start() + esq, m.start() + esq + len(t), t)


# ── Ren'Py ──


class Renpy(Trechos):
    """Falas, escolhas e textos marcados com _() de um .rpy."""
    nome = "Ren'Py"
    palavras = set("scene show hide play stop queue with at jump call return pass image define default transform style screen init python label if elif else while for in as import from voice "
                   "window pause define use key timer action on add frame vbox hbox grid fixed button imagebutton bar vbar has text textbutton input hotspot imagemap viewport null side translate old new "
                   "ground hover idle selected_idle selected_hover insensitive auto id style_prefix style_group background foreground font color outlines xpos ypos xalign yalign zorder tag modal variant layeredimage "
                   "attribute group always camera nvl sound music".split())

    def __init__(self, dados, nome=""):
        super().__init__(dados)
        python, blocos = None, []
        for m in re.finditer(r"^[ \t]*(?:[\w.]+(?:[ \t]+@?-?\w+)*[ \t]+)?\"\"\"(.*?)\"\"\"", self.s, re.M | re.S):  # cada parágrafo é uma fala
            blocos.append((m.start(), m.end()))
            for x in re.finditer(r"\S(?:(?!\r?\n[ \t]*\r?\n).)*", m[1], re.S):
                cru = x[0].rstrip()
                if vale(t := _barras(re.sub(r"\s+", " ", cru))):
                    ini = m.start(1) + x.start()
                    self.achou(f"{self.s.count(chr(10), 0, ini) + 1}", ini, ini + len(cru), t, _com_barras)
        for m in re.finditer(r"^([ \t]*)([^\r\n]*)", self.s, re.M):
            linha = m[2]
            if any(i <= m.start() < f for i, f in blocos):
                continue
            if python is not None:
                if linha and len(m[1]) <= python:
                    python = None
                else:
                    for x in re.finditer(r"\b_{1,2}\(\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')\s*\)", linha):
                        self.um(m.start(2) + x.start(1), x[1])
                    continue
            if re.match(r"(?:init\s+(?:-?\d+\s+)?)?python\b.*:\s*$|init\s.*python.*:\s*$", linha):
                python = len(m[1])
                continue
            if not linha or linha[0] in "#$":
                continue
            texto = r"(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')"
            if x := re.match(rf"(?:([\w.]+)(?:\s+@?-?\w+)*\s+)?{texto}\s*(?:\([^)]*\)\s*)?(?:with\s+\w+(?:\([^)]*\))?\s*|nointeract\s*|id\s+\w+\s*)*(?:if\s[^\r\n]*)?(:?)\s*(?:#.*)?$", linha):
                if (x[1] or "") not in self.palavras or x[1] in ("text", "textbutton"):
                    self.um(m.start(2) + x.start(2), x[2])
                    continue
            if x := re.match(rf"(\"(?:[^\"\\]|\\.)*\")\s+{texto}", linha):  # "Nome" "fala"
                self.um(m.start(2) + x.start(1), x[1])
                self.um(m.start(2) + x.start(2), x[2])
                continue
            for x in re.finditer(rf"\b_{{1,2}}\(\s*{texto}\s*\)|\b(?:text|textbutton)\s+{texto}|Character\(\s*{texto}", linha):
                k = next(k for k in (1, 2, 3) if x[k])
                self.um(m.start(2) + x.start(k), x[k])

    def um(self, ini, cru):
        t = _barras(cru[1:-1])
        if vale(t):
            self.achou(f"{self.s.count(chr(10), 0, ini) + 1}", ini + 1, ini + len(cru) - 1, t, lambda n, a=cru[0]: _com_barras(n, a))


# ─── arquivos binários ──────────────────────────────────────────────────────


class Locres(Leitor):
    """As traduções da Unreal (.locres), das versões 0 a 3."""
    nome = "textos da Unreal"
    por_nome = True
    MAGIA = bytes.fromhex("0e147475674a03fc4a15909dc3377f1b")

    def __init__(self, dados, nome=""):
        super().__init__()
        self.b, self.o = dados, 0
        self.v = 0
        if dados[:16] == self.MAGIA:
            self.v, self.o = dados[16], 17
        self.textos = None
        if self.v >= 1:
            onde = self.le("q")
            volta, self.o = self.o, onde
            self.textos = []
            for _ in range(self.le("i")):
                t = self.texto()
                self.textos.append([t, self.le("i") if self.v >= 2 else 1])
            self.o = volta
        if self.v >= 2:
            self.total = self.le("i")
        self.espacos = []
        for _ in range(self.le("I")):
            h = self.le("I") if self.v >= 2 else None
            nome_e, chaves = self.texto(), []
            for _ in range(self.le("I")):
                hc = self.le("I") if self.v >= 2 else None
                c, origem = self.texto(), self.le("I")
                chaves.append([hc, c, origem, self.le("i") if self.v >= 1 else self.texto()])
            self.espacos.append((h, nome_e, chaves))
            for x in chaves:
                t = self.textos[x[3]][0] if self.v >= 1 else x[3]
                if vale(t):
                    self.itens[self.chave(f"{nome_e}/{x[1]}" if nome_e else x[1])] = t
        self.lugar = {}
        vistos = {}
        for e, (_, nome_e, chaves) in enumerate(self.espacos):
            for k, x in enumerate(chaves):
                t = self.textos[x[3]][0] if self.v >= 1 else x[3]
                if vale(t):
                    c = f"{nome_e}/{x[1]}" if nome_e else x[1]
                    vistos[c] = vistos.get(c, 0) + 1
                    self.lugar[c if vistos[c] == 1 else f"{c}~{vistos[c]}"] = (e, k)

    def le(self, f):
        v = struct.unpack_from("<" + f, self.b, self.o)[0]
        self.o += struct.calcsize("<" + f)
        return v

    def texto(self):
        n = self.le("i")
        if n < 0:
            t = self.b[self.o:self.o - 2 * n].decode("utf-16-le", "surrogatepass")
            self.o -= 2 * n
        else:
            t = self.b[self.o:self.o + n].decode("latin-1")
            self.o += n
        return t[:-1] if t.endswith("\0") else t

    @staticmethod
    def escreve(t):
        if t.isascii():
            return struct.pack("<i", len(t) + 1) + t.encode() + b"\0" if t else struct.pack("<i", 1) + b"\0"
        u = (t + "\0").encode("utf-16-le", "surrogatepass")
        return struct.pack("<i", -(len(u) // 2)) + u

    def gravar(self, trocas):
        novos = {self.lugar[c]: t for c, t in self.novos(trocas).items()}
        textos = [list(x) for x in self.textos] if self.v >= 1 else None
        de = {x[0]: i for i, x in enumerate(textos)} if textos is not None else {}
        corpo = io.BytesIO()
        if self.v >= 2:
            corpo.write(struct.pack("<i", self.total))
        corpo.write(struct.pack("<I", len(self.espacos)))
        for e, (h, nome_e, chaves) in enumerate(self.espacos):
            corpo.write((struct.pack("<I", h) if h is not None else b"") + self.escreve(nome_e) + struct.pack("<I", len(chaves)))
            for k, (hc, c, origem, valor) in enumerate(chaves):
                corpo.write((struct.pack("<I", hc) if hc is not None else b"") + self.escreve(c) + struct.pack("<I", origem))
                if (e, k) in novos:
                    t = novos[e, k]
                    if self.v >= 1:
                        textos[valor][1] -= 1
                        if t not in de:
                            de[t] = len(textos)
                            textos.append([t, 0])
                        valor = de[t]
                        textos[valor][1] += 1
                    else:
                        valor = t
                corpo.write(struct.pack("<i", valor) if self.v >= 1 else self.escreve(valor))
        c = corpo.getvalue()
        if self.v < 1:
            return c
        cab = self.MAGIA + bytes((self.v,))
        fim = struct.pack("<i", len(textos)) + b"".join(self.escreve(t) + (struct.pack("<i", max(0, n)) if self.v >= 2 else b"") for t, n in textos)
        return cab + struct.pack("<q", len(cab) + 8 + len(c)) + c + fim


class Recursos(Leitor):
    """resources.arsc: os textos do app na configuração padrão, que é a que vale quando não há outra da língua do aparelho."""
    nome = "textos do app"

    def __init__(self, dados, nome=""):
        super().__init__()
        self.t = apk.Tabela(dados)
        self.spans = self.t.pool.spans()
        self.onde = {}
        por_id, outras = {}, {}
        for pac, tipo, ent, cfg, lingua, itens in self.t.textos():
            for parte, pos, i in itens:
                if lingua is None:
                    por_id.setdefault((pac, tipo, ent, parte), []).append((cfg, pos, i))
                else:
                    outras.setdefault((pac, tipo, ent, parte), []).append((idioma.etiqueta(lingua) or lingua, pos, i))
        nomes = self.t.nomes()
        for (pac, tipo, ent, parte), lista in por_id.items():
            nome_r = nomes.get((pac, tipo, ent), f"0x{pac:02x}{tipo:02x}{ent:04x}")
            for cfg, pos, i in lista:
                t = self.com_marcas(i)
                if not vale(t) or not self.serve(nome_r, parte, t):
                    continue
                c = self.chave(nome_r + (f"#{parte}" if parte is not None else "") + (f"@{cfg}" if cfg else ""))
                iguais = outras.get((pac, tipo, ent, parte), ())
                self.itens[c], self.onde[c] = t, (pos, i, [(li, p) for li, p, _ in iguais] if not cfg else [])
                for li, _, k in iguais:
                    self.prontas.setdefault(li, {}).setdefault(c, self.com_marcas(k))

    @staticmethod
    def serve(nome_r, parte, t):
        """Os textos que as bibliotecas e o Google leem não são para gente; numa lista, os valores também não."""
        if re.search(r"(?:^|/)(?:google_|gcm_|firebase_|default_web_client_id|project_id|com_crashlytics|androidx_startup|path_password|mtrl_\w*(?:motion|curve|easing)|m3_\w*(?:motion|easing)|material_\w*(?:motion|easing)"
                     r"|\w*(?:_key|_url|_uri|_id|_behavior|_client_id|_api_key|_app_id|_scheme|_host|_path|_pattern|_format|_regex))$|(?:^|/)(?:google|gcm|firebase|mtrl_easing|mtrl_motion|m3_sys_motion)_", nome_r):
            return " " in t and bool(re.search(r"[^\W\d_]{2,}\s+[^\W\d_]{2,}", t)) and not re.search(r"/(?:mtrl|m3|material)_\w*(?:motion|easing)", nome_r)
        if parte is not None and re.match(r"array/", nome_r):
            return frase(t) and not re.search(r"(?:_values?|_ids?|_keys?|_codes?|_entryvalues|values)$", nome_r, re.I)
        return True

    def com_marcas(self, i):
        """O texto I com as marcas (<b>, <a;href=…>) à vista."""
        t, sp = self.t.pool.textos[i], self.spans.get(i)
        if not sp:
            return t
        u = t.encode("utf-16-le", "surrogatepass")
        cortes = []
        for nome_m, de, ate in sp:
            marca = self.t.pool.textos[nome_m]
            cortes += [(de, 1, -ate, f"<{marca}>"), (ate + 1, 0, -de, f"</{marca.split(';')[0]}>")]
        r, p = [], 0
        for pos, _, _, m in sorted(cortes, key=lambda x: x[:3]):
            r += [u[2 * p:2 * pos].decode("utf-16-le", "surrogatepass"), m]
            p = pos
        return "".join(r) + u[2 * p:].decode("utf-16-le", "surrogatepass")

    def gravar(self, trocas, para=None):
        """PARA: a língua dos textos novos. As outras do app passam a dizer o mesmo: qual delas o Android mostra depende das que o aparelho tem."""
        pool, novos_i, trocados = self.t.pool, {}, []
        # Os textos com marcas ficam no começo da lista e são trocados no lugar; os outros entram no fim.
        spans = dict(self.spans)
        for c, t in self.novos(trocas).items():
            pos, i, iguais = self.onde[c]
            if i in self.spans:
                pool.textos[i], spans[i] = self.sem_marcas(t, self.spans[i])
                n = i
            elif t in novos_i:
                n = novos_i[t]
            else:
                n = novos_i[t] = len(pool.textos)
                pool.textos.append(t)
            trocados += [(pos, n), *((p, n) for li, p in iguais if para and li != para)]
        for pos, i in trocados:
            struct.pack_into("<I", self.t.b, pos, i)
        pool.por_spans(spans)
        return self.t.gravar()

    def sem_marcas(self, t, antigos):
        """O texto sem as marcas à vista e os lugares novos delas, com os mesmos nomes."""
        nomes = {}
        for n, _, _ in antigos:
            nomes.setdefault(self.t.pool.textos[n], []).append(n)
        limpo, abertos, sp, n16 = [], [], [], 0
        for p in re.split(r"(</?[A-Za-z][^<>]*>)", t):
            if m := re.fullmatch(r"</([^<>;]*)[^<>]*>", p):
                k = next((k for k in reversed(range(len(abertos))) if abertos[k][0].split(";")[0] == m[1]), None)
                if k is not None:
                    marca, de = abertos.pop(k)
                    if n16 > de:
                        sp.append((nomes[marca][0], de, n16 - 1))
                    continue
            elif (m := re.fullmatch(r"<([^<>]*)>", p)) and m[1] in nomes:
                abertos.append((m[1], n16))
                continue
            limpo.append(p)
            n16 += len(p.encode("utf-16-le", "surrogatepass")) // 2
        return "".join(limpo), sorted(sp, key=lambda x: (x[1], -x[2]))


class XmlAndroid(Leitor):
    """Os textos escritos direto nas telas (res/layout, res/menu, res/xml), sem passar pelos recursos."""
    nome = "tela do app"
    ATRIBUTOS = {"text", "hint", "title", "titleCondensed", "summary", "contentDescription", "label", "dialogTitle", "dialogMessage", "summaryOn", "summaryOff", "queryHint", "subtitle", "emptyText",
                 "helperText", "placeholderText", "prefixText", "suffixText", "tooltipText", "textOn", "textOff", "positiveButtonText", "negativeButtonText", "shortcutShortLabel", "shortcutLongLabel"}

    # Num app encolhido os nomes somem, e só o número diz qual é o atributo.
    NUMEROS = {0x01010001: "label", 0x0101014F: "text", 0x01010150: "hint", 0x010101E1: "title", 0x010101E2: "titleCondensed", 0x010101E9: "summary", 0x01010273: "contentDescription",
               0x01010124: "textOn", 0x01010125: "textOff", 0x010101F2: "dialogTitle", 0x010101F3: "dialogMessage", 0x010101EF: "summaryOn", 0x010101F0: "summaryOff",
               0x010101F5: "positiveButtonText", 0x010101F6: "negativeButtonText"}

    def __init__(self, dados, nome=""):
        super().__init__()
        self.b, self.x, self.lugar = dados, apk.XmlBinario(dados), {}
        for no in self.x.raiz.todos():
            for a in no.atributos:
                qual = self.NUMEROS.get(a.resid, a.nome)
                if qual in self.ATRIBUTOS and a.texto is not None and a.tipo == apk.TEXTO and vale(a.texto):
                    c = self.chave(f"{no.nome}/{qual}")
                    self.itens[c], self.lugar[c] = a.texto, a

    def gravar(self, trocas):
        novos = self.novos(trocas)
        for c, t in novos.items():
            self.lugar[c].texto = t
        return self.x.gravar() if novos else self.b


class GameMaker(Leitor):
    """data.win e game.droid: os textos que o código do jogo usa pelo número. Os nomes de imagens, sons e variáveis são achados por endereço e ficam como estão."""
    nome = "textos do jogo (GameMaker)"

    def __init__(self, dados, nome=""):
        super().__init__()
        self.b = dados
        if dados[:4] != b"FORM":
            raise ValueError("não é um data.win")
        partes, o = {}, 8
        while o + 8 <= len(dados):
            n = struct.unpack_from("<I", dados, o + 4)[0]
            partes[dados[o:o + 4]] = (o + 8, n)
            self.ultimo = o
            o += 8 + n
        if b"STRG" not in partes:
            raise ValueError("sem os textos do jogo")
        self.ini, tam = partes[b"STRG"]
        total = struct.unpack_from("<I", dados, self.ini)[0]
        lista = struct.unpack_from(f"<{total}I", dados, self.ini + 4)
        # Quem é usado por endereço em outra parte do arquivo é um nome, e não uma fala.
        enderecos = {p + 4 for p in lista}
        nomes = set()
        for nome_p, (de, n) in partes.items():
            if nome_p in (b"STRG", b"TXTR", b"AUDO"):
                continue
            ini, fim = de + (-de % 4), de + n
            for v in memoryview(dados)[ini:ini + ((fim - ini) & ~3)].cast("I"):
                if v in enderecos:
                    nomes.add(v)
        self.lugar = {}
        for i, p in enumerate(lista):
            if p + 4 in nomes:
                continue
            n = struct.unpack_from("<I", dados, p)[0]
            t = dados[p + 4:p + 4 + n].decode("utf-8", "surrogateescape")
            if frase(t) and (" " in t.strip() or t[:1].isupper() or not t.isascii()):
                c = f"{i}"
                self.itens[c], self.lugar[c] = t, i
        if b"FONT" in partes:
            self.fontes = self.ler_fontes(*partes[b"FONT"])

    def ler_fontes(self, ini, tam):
        """O tamanho da ficha de uma fonte muda com a versão do GameMaker: a lista de letras é a que aponta para logo depois de si mesma."""
        r = {}
        n = struct.unpack_from("<I", self.b, ini)[0]
        for p in struct.unpack_from(f"<{n}I", self.b, ini + 4) if n < 5000 else ():
            for o in range(p + 40, p + 72, 4):
                k = struct.unpack_from("<I", self.b, o)[0]
                if 0 < k < 70000 and o + 4 + 4 * k <= ini + tam:
                    ps = struct.unpack_from(f"<{k}I", self.b, o + 4)
                    if 0 <= ps[0] - (o + 4 + 4 * k) < 16 and all(a < b for a, b in zip(ps, ps[1:])) and ps[-1] < ini + tam:
                        nome = struct.unpack_from("<I", self.b, p)[0]
                        nome = self.b[nome:nome + struct.unpack_from("<I", self.b, nome - 4)[0]].decode("utf-8", "replace") if 4 <= nome < len(self.b) else str(len(r))
                        r[nome] = {struct.unpack_from("<H", self.b, x)[0] for x in ps}
                        break
        return r

    def gravar(self, trocas):
        b = bytearray(self.b)
        b += b"\0" * (-len(b) % 4)
        for c, t in self.novos(trocas).items():
            d = t.encode("utf-8", "surrogateescape")
            struct.pack_into("<I", b, self.ini + 4 + 4 * self.lugar[c], len(b))
            b += struct.pack("<I", len(d)) + d + b"\0"
            b += b"\0" * (-len(b) % 4)
        # Os textos novos ficam no fim da última parte do arquivo.
        struct.pack_into("<I", b, self.ultimo + 4, len(b) - self.ultimo - 8)
        struct.pack_into("<I", b, 4, len(b) - 8)
        return bytes(b)


# ─── um pacote com textos dentro ────────────────────────────────────────────


class Zip(Leitor):
    """DOCX, EPUB, ODT e outros que são um zip: cada parte com o seu leitor."""
    nome = "documento"

    def __init__(self, caminho, nome=""):
        super().__init__()
        self.caminho, self.dentro = caminho, {}
        with zipfile.ZipFile(caminho) as z:
            for i in z.infolist():
                if i.file_size > GRANDE or not (leitor := de_dentro(i.filename)):
                    continue
                try:
                    x = leitor(z.read(i), i.filename)
                except (ValueError, struct.error, KeyError, IndexError):
                    continue
                if x.itens:
                    self.dentro[i.filename] = x
                    self.itens.update({f"{i.filename}!{c}": t for c, t in x.itens.items()})

    def gravar(self, trocas):
        por = {}
        for n, x in self.dentro.items():
            if novos := x.novos({c[len(n) + 1:]: t for c, t in trocas.items() if c.startswith(n + "!")}):
                por[n] = x.gravar(novos)
                self.avisos += [a for a in x.avisos if a not in self.avisos]
        saida = io.BytesIO()
        with zipfile.ZipFile(self.caminho) as z, zipfile.ZipFile(saida, "w") as w:
            for i in z.infolist():
                novo = zipfile.ZipInfo(i.filename, i.date_time)
                novo.compress_type, novo.external_attr = i.compress_type, i.external_attr
                w.writestr(novo, por.get(i.filename) or z.read(i))
        return saida.getvalue()


def de_dentro(nome):
    """O leitor das partes de um DOCX, XLSX, PPTX, ODT ou EPUB."""
    if re.fullmatch(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml|ppt/(?:slides|notesSlides)/\w+\.xml|xl/sharedStrings\.xml", nome):
        return XmlOffice
    if nome in ("content.xml", "styles.xml"):
        return XmlOdf
    if nome.lower().endswith((".xhtml", ".html", ".htm")):
        return Html
    if nome.lower().endswith(".ncx"):
        return XmlDeTextos
    return None


# ─── um arquivo por língua ──────────────────────────────────────────────────

_MARCA = re.compile(r"([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,4}){1,2}|[A-Za-z]{2,}(?:\s*\([A-Za-z ]+\))?)")
Conjunto = collections.namedtuple("Conjunto", "fonte pronta novo linguas")


def _marcas(nome, para):
    """[(língua, molde, nome na língua PARA)]: o caminho com * no lugar de cada pedaço que diz a língua."""
    achadas, p = {}, 0
    for parte in re.split(r"(/)", nome):
        ini, fim = p, p + len(parte)
        p = fim
        if parte == "/":
            continue
        if m := re.fullmatch(r"values(?:-([a-z]{2,3}(?:-r[A-Z]{2})?|b\+[\w+]+))?", parte):  # res/values e res/values-pt-rBR
            li = idioma.etiqueta(m[1]) if m[1] else ""
            if li is not None and fim < len(nome):
                achadas.setdefault(li, []).append((ini + 6, fim, "-" + re.sub(r"-(?=[A-Z])", "-r", para)))
            continue
        tronco = parte if fim < len(nome) and not parte.endswith(".lproj") else os.path.splitext(parte)[0]
        cortes = {(0, len(tronco))} | {c for m in re.finditer(r"[._ -]", tronco) for c in ((0, m.start()), (m.end(), len(tronco)))}
        for a, b in sorted(cortes, key=lambda c: c[0] - c[1]):
            if _MARCA.fullmatch(tronco[a:b]) and (li := idioma.etiqueta(tronco[a:b])) and not any(i <= ini + a and ini + b <= f for i, f, _ in achadas.get(li, ())):
                achadas.setdefault(li, []).append((ini + a, ini + b, _no_estilo(tronco[a:b], para)))
    for li, lugares in achadas.items():
        molde = outro = nome
        for a, b, novo in reversed(lugares):
            molde, outro = molde[:a] + "*" + molde[b:], outro[:a] + novo + outro[b:]
        yield li, molde, outro


def _no_estilo(marca, para):
    """PARA escrito como MARCA: pt-BR, pt_BR, pt, PT, Portuguese."""
    if len(marca) > 3 and not re.search(r"[-_]", marca):
        n = "Portuguese" if para.startswith("pt") else idioma.LINGUAS[para].ingles
        return n.lower() if marca.islower() else n.upper() if marca.isupper() else n
    n = para.replace("-", "_") if "_" in marca else para
    return n.upper() if marca.isupper() else n.lower() if marca.islower() and len(marca) > 3 else n


def conjuntos(nomes, para):
    """Quando o programa traz um arquivo por língua: ([Conjunto], os que ficam de fora). Traduz-se de uma só, e no lugar dela."""
    grupos, novos = {}, {}
    for n in nomes:
        for li, molde, outro in _marcas(n, para):
            grupos.setdefault(molde, {}).setdefault(li, n)
            novos[molde, n] = outro
    r, fora, todos = [], set(), set(nomes)
    for molde, por in grupos.items():
        base = next((li for li in ("", "en") if li in por), None)
        if len(por) < 2 or base is None and len(por) < 4:
            continue
        base = base if base is not None else next(iter(por))
        pronta = next((por[li] for li in idioma.servem(para) if li in por and li != base), None)
        novo = novos[molde, por[base]]
        r.append(Conjunto(por[base], pronta, novo if not pronta and novo not in todos else None, tuple(por)))
        fora.update(n for li, n in por.items() if li != base)
    return [c for c in r if c.fonte not in fora], fora


# ─── as letras que a fonte do jogo tem ──────────────────────────────────────


def letras_da_fonte(b):
    """Os números das letras de um .ttf, .otf ou .ttc, ou None se não deu para ler."""
    try:
        ini = struct.unpack_from(">I", b, 12)[0] if b[:4] == b"ttcf" else 0
        if b[ini:ini + 4] not in (b"\0\1\0\0", b"OTTO", b"true"):
            return None
        n = struct.unpack_from(">H", b, ini + 4)[0]
        cmap = next(struct.unpack_from(">I", b, ini + 12 + 16 * i + 8)[0] for i in range(n) if b[ini + 12 + 16 * i:ini + 16 + 16 * i] == b"cmap")
        r = set()
        for i in range(struct.unpack_from(">H", b, cmap + 2)[0]):
            plataforma, tipo, o = struct.unpack_from(">HHI", b, cmap + 4 + 8 * i)
            o += cmap
            formato = struct.unpack_from(">H", b, o)[0]
            if plataforma not in (0, 3) or plataforma == 3 and tipo not in (1, 10):
                continue
            if formato == 4:
                k = struct.unpack_from(">H", b, o + 6)[0] // 2
                fins, inis = struct.unpack_from(f">{k}H", b, o + 14), struct.unpack_from(f">{k}H", b, o + 16 + 2 * k)
                somas, saltos = struct.unpack_from(f">{k}H", b, o + 16 + 4 * k), struct.unpack_from(f">{k}H", b, o + 16 + 6 * k)
                for j, (a, z) in enumerate(zip(inis, fins)):
                    for c in range(a, min(z, 0xFFFE) + 1):
                        g = c if not saltos[j] else struct.unpack_from(">H", b, o + 16 + 6 * k + 2 * j + saltos[j] + 2 * (c - a))[0]
                        if (g + somas[j]) & 0xFFFF if g or not saltos[j] else 0:
                            r.add(c)
            elif formato == 12:
                for a, z, _ in struct.iter_unpack(">III", b[o + 16:o + 16 + 12 * struct.unpack_from(">I", b, o + 12)[0]]):
                    r.update(range(a, min(z, 0x10FFFF) + 1))
            elif formato == 6:
                a, k = struct.unpack_from(">HH", b, o + 6)
                r.update(c for c, g in zip(range(a, a + k), struct.unpack_from(f">{k}H", b, o + 10)) if g)
        return r or None
    except (struct.error, StopIteration, IndexError):
        return None


_ALFABETO = set(map(ord, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"))


def que_escrevem(fontes):
    """As de {nome: letras} que escrevem falas: uma só de números, ou de símbolos, não conta."""
    return {n: x for n, x in fontes.items() if len(x & _ALFABETO) > 40}


def letras_comuns(fontes):
    """As letras que pelo menos metade das FONTES tem, ou None se não há como saber."""
    uso = collections.Counter(c for x in fontes.values() for c in x)
    return {c for c, n in uso.items() if 2 * n >= len(fontes)} if fontes else None


_PARECIDAS = str.maketrans({"—": "-", "–": "-", "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "‘": "'", "’": "'", "…": "...", "\u00a0": " ", "ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "ł": "l",
                             "đ": "d", "ı": "i", "º": "o", "ª": "a", "Æ": "AE", "Œ": "OE", "Ø": "O", "Ł": "L", "Đ": "D"})


def caber(texto, letras):
    """TEXTO só com as LETRAS que a fonte tem: sem o acento, ou com a parecida. O segundo valor são as que não têm jeito."""
    r, faltam = [], set()
    for c in texto:
        if ord(c) in letras or c in "\n\r\t ":
            r.append(c)
            continue
        for t in (sem_acento(c), c.translate(_PARECIDAS), sem_acento(c.translate(_PARECIDAS))):
            if t and all(ord(x) in letras for x in t):
                r.append(t)
                break
        else:
            r.append(c)
            faltam.add(c)
    return "".join(r), faltam


# ─── Lua ────────────────────────────────────────────────────────────────────

_LUA = re.compile(r"--\[(=*)\[.*?(?:\]\1\]|\Z)|--[^\n]*|\[(?P<nivel>=*)\[(?P<longo>.*?)\](?P=nivel)\]|\"(?P<duplas>(?:[^\"\\\n]|\\.)*)\"|'(?P<simples>(?:[^'\\\n]|\\.)*)'|(?P<nome>[A-Za-z_]\w*)|"
                  r"0[xX][\da-fA-F.]+\w*|\d[\w.]*|\.\.\.?|\S", re.S)
_ESCAPES_LUA = re.compile(rb"\\(?:x([\da-fA-F]{2})|u\{([\da-fA-F]+)\}|(\d{1,3})|(z)\s*|(.))", re.S)
_PALAVRAS_LUA = set("and break do else elseif end false for function goto if in local nil not or repeat return then true until while".split())
NaLua = collections.namedtuple("NaLua", "ini fim texto uso quem campo caminho")


def _escapes_lua(t):
    def um(m):
        if m[1]:
            return bytes((int(m[1], 16),))
        if m[2]:
            return chr(int(m[2], 16)).encode("utf-8", "surrogatepass")
        if m[3]:
            return bytes((int(m[3]) & 255,))
        return b"" if m[4] else {b"n": b"\n", b"t": b"\t", b"r": b"\r", b"a": b"\a", b"b": b"\b", b"f": b"\f", b"v": b"\v"}.get(m[5], m[5])
    return _ESCAPES_LUA.sub(um, t.encode("utf-8", "surrogateescape")).decode("utf-8", "surrogateescape")


def lua(s):
    """Cada texto de um código em Lua: o lugar dele, a função que o recebe, o nome do campo em que entra e o caminho até ele nas tabelas.

    USO é "chave" no que dá nome a um campo e no que só é comparado."""
    ts, abertos = [m for m in _LUA.finditer(s) if not m[0].startswith("--")], []

    def v(i):
        return ts[i][0] if 0 <= i < len(ts) else ""

    def e_nome(i):
        return 0 <= i < len(ts) and ts[i]["nome"] and v(i) not in _PALAVRAS_LUA

    def dito(m):
        if m["longo"] is not None:
            return m["longo"].removeprefix("\r").removeprefix("\n")
        return next((_escapes_lua(m[k]) for k in ("duplas", "simples") if m[k] is not None), None)

    def quem(i):
        """O nome da função chamada logo antes de I: love.graphics.print."""
        r = []
        while e_nome(i) and (r.append(v(i)) or v(i - 1) in (".", ":")) and v(i - 1):
            r.append(v(i - 1))
            i -= 2
        return "".join(reversed(r)).lstrip(".:")

    def campo(i):
        if v(i - 1) == "=" and v(i - 2) not in ("=", "~", "<", ">"):
            return v(i - 2) if e_nome(i - 2) else (dito(ts[i - 3]) or v(i - 3)) if v(i - 2) == "]" else ""
        if abertos and abertos[-1][0] == "{" and v(i - 1) in ("{", ",", ";"):
            abertos[-1][3] += v(i - 1) != "{"
            return str(abertos[-1][3])
        return ""
    for i, m in enumerate(ts):
        t = dito(m)
        if t is None:
            if m[0] in ("(", "{", "["):
                abertos.append([m[0], quem(i - 1) if m[0] == "(" else "", campo(i) if m[0] == "{" else "", 1])
            elif m[0] in (")", "}", "]") and abertos:
                abertos.pop()
            continue
        uso = "chave" if v(i - 1) == "[" and v(i + 1) == "]" or v(i - 1) == "=" and v(i - 2) in ("=", "~") or v(i + 1) in ("=", "~") and v(i + 2) == "=" else ""
        c, topo = "" if uso else campo(i), abertos[-1] if abertos else ("", "", "", 0)
        yield NaLua(m.start(), m.end(), t, uso, quem(i - 1) if e_nome(i - 1) else topo[1] if topo[0] == "(" else "", c, ".".join(filter(None, (*(a[2] for a in abertos if a[0] == "{"), c))))


def esqueleto_lua(s):
    """O código sem os textos e os comentários."""
    return ["" if m["longo"] is not None or m["duplas"] is not None or m["simples"] is not None else m[0] for m in _LUA.finditer(s) if not m[0].startswith("--")]


def em_lua(t):
    return '"' + t.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n") + '"'


class Lua(Trechos):
    """Um .lua que só tem uma tabela de textos."""
    nome = "tabela em Lua"
    por_nome = True

    def __init__(self, dados, _=""):
        super().__init__(dados)
        if not re.match(r"\s*(?:return\b|(?:local\s+)?[A-Za-z_][\w.]*\s*=)\s*\{", re.sub(r"--\[(=*)\[.*?\]\1\]|--[^\n]*", "", self.s, flags=re.S)) or any(m["nome"] in ("function", "if", "for", "while", "require") for m in _LUA.finditer(self.s)):
            raise ValueError("tem código")
        for x in lua(self.s):
            if not x.uso and vale(x.texto):
                self.achou(x.caminho, x.ini, x.fim, x.texto, em_lua)


# ─── escolher o leitor ──────────────────────────────────────────────────────

GAMEMAKER = (".win", ".droid", ".unx", ".ios")
FONTE = re.compile(r"\.(?:ttf|otf|woff2?|ufont)$", re.I)  # .ufont é um .ttf com o nome que a Unreal dá
DOCUMENTOS = (".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".odt", ".ods", ".odp", ".odg", ".epub")
SOLTOS = {".json": Json, ".arb": Json, ".csv": Csv, ".tsv": Csv, ".po": Po, ".pot": Po, ".properties": Propriedades, ".lang": Propriedades, ".ini": Propriedades, ".strings": Apple, ".yml": Yaml,
          ".yaml": Yaml, ".resx": XmlDeTextos, ".xlf": XmlDeTextos, ".xliff": XmlDeTextos, ".ts": XmlDeTextos, ".xml": XmlDeTextos, ".srt": Legendas, ".vtt": Legendas, ".ass": Legendas,
          ".ssa": Legendas, ".sbv": Legendas, ".html": Html, ".htm": Html, ".xhtml": Html, ".txt": Corrido, ".md": Corrido, ".markdown": Corrido, ".rpy": Renpy, ".locres": Locres, ".lua": Lua}


def pelo_nome(nome):
    """Só pelo nome, vale a pena abrir este arquivo?"""
    baixo = nome.lower()
    return os.path.splitext(baixo)[1] in SOLTOS or GDEVELOP.search(baixo) or baixo.endswith(("resources.arsc", *GAMEMAKER))


def ler(nome, dados, sozinho=False):
    """O leitor do arquivo NOME com os textos já achados, ou None. SOZINHO: foi pedido por uma pessoa, e não achado no meio de um programa."""
    baixo = nome.lower()
    if len(dados) > GRANDE and not baixo.endswith(GAMEMAKER):
        return None
    ext = os.path.splitext(baixo)[1]
    if GDEVELOP.search(baixo) and b"gdjs." in dados[:4096]:
        leitor = GDevelop if baixo.endswith("data.js") else GDevelopCodigo
    elif RPG.search(nome) and ext == ".json":
        leitor = RpgMaker
    elif os.path.basename(baixo) == "resources.arsc":
        leitor = Recursos
    elif dados[:4] == b"\x03\0\x08\0" and ext == ".xml":
        leitor = XmlAndroid
    elif dados[:4] == b"FORM" and ext in GAMEMAKER:
        leitor = GameMaker
    else:
        leitor = SOLTOS.get(ext)
        # No meio de um programa, um .txt, um .xml ou um .ini costuma ser outra coisa.
        if not sozinho and (_DE_CODIGO.search(nome) or leitor in (Corrido, Propriedades, XmlDeTextos, Yaml, Lua) and not TRADUZIVEL.search(nome)):
            return None
        if ext == ".ts" and b"<TS" not in dados[:600]:
            return None
    if not leitor:
        return None
    try:
        x = leitor(dados, nome)
    except (ValueError, struct.error, IndexError, KeyError, TypeError, RecursionError, apk.ErroApk):
        return None
    if leitor is Corrido and not sozinho and sum(map(frase, x.itens.values())) * 10 < 7 * len(re.findall(r"^[^\S\n]*\S", x.s, re.M)):
        return None  # uma lista de regras ou de nomes, e não um texto
    return x if x.itens else None
