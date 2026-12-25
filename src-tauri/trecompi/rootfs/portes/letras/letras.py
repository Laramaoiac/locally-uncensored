"""letras PEDIDO.json: completa as fontes de letra de um programa com o que um texto novo usa e elas não têm.

O pedido é {"usa": as letras do texto novo, "antes": as do texto de antes, "fontes": [[entrada, saída], ...]}. Uma fonte em que
o texto de antes não caberia (só de números, só de símbolos) fica como está. Com a entrada vazia, a saída é uma fonte nova.

As acentuadas saem da própria fonte: a letra dela, com o acento por cima. O que não dá para montar assim vem de uma fonte
livre, no tamanho e no peso desta. Se a fonte não tem o alfabeto do texto, a livre vira a base, porque é ela que sabe juntar as
letras dele, e as de antes entram nela.
Só sai arquivo das que precisavam. De cada fonte, uma linha diz o que foi feito.
"""

import concurrent.futures
import json
import os
import sys
import unicodedata

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "py"))

from fontTools import subset  # noqa: E402
from fontTools.misc.transform import Transform  # noqa: E402
from fontTools.pens.boundsPen import BoundsPen  # noqa: E402
from fontTools.pens.cu2quPen import Cu2QuPen  # noqa: E402
from fontTools.pens.recordingPen import DecomposingRecordingPen  # noqa: E402
from fontTools.pens.transformPen import TransformPen  # noqa: E402
from fontTools.pens.t2CharStringPen import T2CharStringPen  # noqa: E402
from fontTools.pens.ttGlyphPen import TTGlyphPen  # noqa: E402
from fontTools.ttLib import TTFont, TTLibError  # noqa: E402

PASTAS = (os.path.join(AQUI, "fontes"), "/usr/share/fonts/truetype/noto", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/droid", "/system/fonts")
SEM_PINGO = {"i": "ı", "j": "ȷ"}
AO_LADO = set("ďťľĽ")  # o caron destas é um apóstrofo à direita


class Fonte:
    """Uma fonte aberta, com o desenho e as medidas de cada letra."""

    def __init__(self, caminho):
        self.f = TTFont(caminho, fontNumber=0, lazy=True)
        self.caminho, self.nome = caminho, os.path.basename(caminho)
        self.cmap = self.f.getBestCmap() or {}
        self.desenhos = self.f.getGlyphSet()
        self.em = self.f["head"].unitsPerEm

    def caixa(self, c):
        """(xMin, yMin, xMax, yMax) da letra C, ou None se ela não tem desenho."""
        p = BoundsPen(self.desenhos)
        self.desenhos[self.cmap[ord(c)]].draw(p)
        return p.bounds

    def tracos(self, c):
        """Os contornos da letra C, cada um com a caixa dele."""
        p = DecomposingRecordingPen(self.desenhos)
        self.desenhos[self.cmap[ord(c)]].draw(p)
        r, um = [], []
        for passo in p.value:
            um.append(passo)
            if passo[0] in ("closePath", "endPath"):
                b = BoundsPen(None)
                toca(um, b)
                r.append((um, b.bounds))
                um = []
        return r

    def largura(self, c):
        return self.desenhos[self.cmap[ord(c)]].width

    def altura(self, letras):
        for c in letras:
            if ord(c) in self.cmap and (b := self.caixa(c)):
                return b[3]
        return self.em / 2

    @property
    def grossa(self):
        n = " ".join(filter(None, (self.f["name"].getDebugName(i) for i in (2, 4)))).lower() if "name" in self.f else ""
        return "OS/2" in self.f and self.f["OS/2"].usWeightClass >= 600 or bool(self.f["head"].macStyle & 1) or any(p in n for p in ("bold", "black", "heavy"))


def toca(passos, caneta):
    for nome, a in passos:
        getattr(caneta, nome)(*a)


class Montagem:
    """A fonte que está sendo completada."""

    def __init__(self, base, reservas, medida=None):
        self.b, self.reservas, self.novas = base, reservas, {}
        self.medida = medida or base
        self.x, self.X = self.medida.altura("xzoaeu"), self.medida.altura("HXEOA")
        f = base.f
        self.topo = max(f["hhea"].ascent, f["OS/2"].usWinAscent if "OS/2" in f else 0)

    def da_reserva(self, c):
        return next((r for r in self.reservas if ord(c) in r.cmap and r.caixa(c)), None)

    def escala(self, r, c):
        """Quanto mudar o tamanho de uma letra de R para ela combinar com as daqui."""
        if not {ord("x"), ord("H")} & self.medida.cmap.keys() or not {ord("x"), ord("H")} & r.cmap.keys():
            return self.b.em / r.em
        return self.X / r.altura("HXEOA") if c.isupper() or c.isdigit() else self.x / r.altura("xzoaeu")

    def montar(self, c):
        """[(contorno, transformação)] e a largura de C, só com peças que combinam; None se C não se monta de partes."""
        d = unicodedata.normalize("NFD", c)
        b, marcas = d[0], d[1:]
        if c in "¿¡":
            o = "?!"["¿¡".index(c)]
            if ord(o) not in self.b.cmap or not (k := self.b.caixa(o)):
                return None
            desce = min(0, self.b.caixa("p")[1]) if ord("p") in self.b.cmap else 0
            return [(p, Transform(-1, 0, 0, -1, k[0] + k[2], k[1] + k[3] + desce * .8)) for p, _ in self.b.tracos(o)], self.b.largura(o)
        if c == "…" and ord(".") in self.b.cmap:
            w = self.b.largura(".")
            return [(p, Transform(1, 0, 0, 1, w * i, 0)) for i in range(3) for p, _ in self.b.tracos(".")], w * 3
        if not marcas or ord(b) not in self.b.cmap or not (caixa := self.b.caixa(b)):
            return None
        partes, largura = self.b.tracos(b), self.b.largura(b)
        acima = [m for m in marcas if unicodedata.combining(m) in (230, 232)]
        if b in SEM_PINGO and acima:  # o pingo sai para o acento entrar
            corpo = [p for p in partes if p[1] and p[1][1] < self.x * .8]
            partes = corpo or partes
            caixa = [f(p[1][i] for p in partes) for i, f in ((0, min), (1, min), (2, max), (3, max))]
        r = [(p, Transform()) for p, _ in partes]
        alto, meio = caixa[3], (caixa[0] + caixa[2]) / 2
        for m in marcas:
            de = self.da_reserva(m)
            if not de:
                return None
            e = self.x / de.altura("xzoaeu")
            k = de.caixa(m)
            alt, larg = (k[3] - k[1]) * e, (k[2] - k[0]) * e
            if c in AO_LADO:
                if ord("'") not in self.b.cmap or not (k := self.b.caixa("'")):
                    return None
                x = caixa[2] + self.b.em * .02 - k[0]
                r += [(p, Transform(1, 0, 0, 1, x, caixa[3] - k[3])) for p, _ in self.b.tracos("'")]
                largura = max(largura, x + k[2] + self.b.em * .02)
                continue
            classe, sy = unicodedata.combining(m), e
            if classe in (230, 232):
                vao = self.x * .1
                y = alto + vao
                if y + alt > self.topo:  # o jogo corta o que passa do alto da linha
                    vao = max(self.x * .03, min(vao, self.topo - alto - alt))
                    y = alto + vao
                    sy = e * max(.6, min(1, (self.topo - y) / alt)) if alt else e
                alto, x = y + (k[3] - k[1]) * sy, meio - larg / 2
            elif m == "\u0328":  # o ogonek sai da ponta direita
                y, x = min(0, caixa[1]) - alt * .9, caixa[2] - larg * 1.05
            elif m == "\u031b":  # o chifre do vietnamita
                y, x = caixa[3] - alt * .7, caixa[2] - larg * .55
                largura += larg * .3
            elif classe == 202:  # a cedilha encosta na letra
                y, x = min(0, caixa[1]) - alt + self.x * .03, meio - larg / 2
            else:
                y, x = min(0, caixa[1]) - self.x * .12 - alt, meio - larg / 2
            r += [(p, Transform(e, 0, 0, sy, x - k[0] * e, y - k[1] * sy)) for p, _ in de.tracos(m)]
        return r, largura

    def copiar(self, c):
        """C como a reserva a desenha, no tamanho daqui."""
        r = self.da_reserva(c)
        if not r:
            return None
        e = self.escala(r, c)
        return [(p, Transform(e, 0, 0, e, 0, 0)) for p, _ in r.tracos(c)], r.largura(c) * e

    def por(self, c, desenho):
        partes, largura = desenho
        largura = round(largura)
        if "glyf" in self.b.f:
            caneta = TTGlyphPen(None)
            for passos, t in partes:
                toca(passos, TransformPen(Cu2QuPen(caneta, self.b.em / 1000), t))
            g = caneta.glyph()
        else:
            topo = self.b.f["CFF "].cff.topDictIndex[0]
            privado = topo.Private if hasattr(topo, "Private") else topo.FDArray[0].Private
            caneta = T2CharStringPen(largura - privado.nominalWidthX, None)
            for passos, t in partes:
                toca(passos, TransformPen(caneta, t))
            g = caneta.getCharString(privado, topo.GlobalSubrs)
        self.novas[c] = g, largura

    def gravar(self, saida):
        f = self.b.f
        ordem = list(f.getGlyphOrder())
        for c, (g, largura) in self.novas.items():
            n = f"uni{ord(c):04X}.mesa"
            ordem.append(n)
            if "glyf" in f:
                f["glyf"].glyphs[n] = g
                g.recalcBounds(f["glyf"])
                esquerda = getattr(g, "xMin", 0)
                if "gvar" in f:
                    f["gvar"].variations[n] = []
            else:
                topo = f["CFF "].cff.topDictIndex[0]
                letras = topo.CharStrings
                letras.charStrings[n] = len(letras.charStringsIndex)
                letras.charStringsIndex.append(g)
                if n not in topo.charset:
                    topo.charset.append(n)
                if hasattr(topo, "FDSelect"):
                    topo.FDSelect.append(0)
                esquerda = int((g.calcBounds(None) or (0,))[0])
            f["hmtx"].metrics[n] = largura, esquerda
            if "vmtx" in f:
                f["vmtx"].metrics[n] = self.b.em, 0
            for t in f["cmap"].tables:
                if t.isUnicode() and (t.format == 12 or t.format in (4, 6) and ord(c) < 0x10000):
                    t.cmap[ord(c)] = n
        f.setGlyphOrder(ordem)
        if "glyf" in f:
            f["glyf"].glyphOrder = ordem
        if f["post"].formatType == 2:
            f["post"].extraNames, f["post"].mapping = [], {}
        for t in ("DSIG", "hdmx", "VDMX", "LTSH", "HVAR", "VVAR", "VORG"):
            if t in f:
                del f[t]
        f.flavor = {".woff": "woff", ".woff2": "woff2"}.get(os.path.splitext(saida)[1].lower())
        f.save(saida)


def reservas(grossa):
    """As fontes livres que há aqui, as do mesmo peso na frente."""
    achadas = []
    for p in PASTAS:
        for n in sorted(os.listdir(p)) if os.path.isdir(p) else ():
            if n.endswith((".ttf", ".otf", ".ttc")) and not any(x in n for x in ("Mono", "Italic", "Oblique", "Condensed", "ExtraLight", "Emoji", "Serif")):
                achadas.append((("Bold" in n) != grossa, not n.startswith(("NotoSans-", "DejaVuSans")), len(achadas), os.path.join(p, n)))
    return [c for *_, c in sorted(achadas)]


class Reservas:
    """Abre cada fonte livre só quando uma letra precisa dela."""

    def __init__(self, grossa):
        self.caminhos, self.abertas = reservas(grossa), {}

    def __iter__(self):
        for c in self.caminhos:
            if c not in self.abertas:
                try:
                    self.abertas[c] = Fonte(c)
                except (TTLibError, OSError, KeyError):
                    self.abertas[c] = None
            if self.abertas[c]:
                yield self.abertas[c]


def com_as_formas(letras):
    """LETRAS e, do árabe, as formas de começo, meio e fim: quem não sabe juntar as letras escreve com elas."""
    if not any("\u0600" <= c <= "\u06ff" for c in letras):
        return letras
    formas = {chr(c) for c in (*range(0xFB50, 0xFDFE), *range(0xFE70, 0xFEFD))}
    return letras | {c for c in formas if unicodedata.category(c) == "Lo" and len(x := unicodedata.normalize("NFKD", c)) < 4 and set(x) <= letras | {" "}}


def recortar(fonte, letras, jogo, saida):
    """FONTE só com LETRAS e com tudo de que elas precisam para se juntar, com o nome da fonte do JOGO."""
    o = subset.Options()
    o.layout_features, o.notdef_outline, o.glyph_names, o.hinting, o.drop_tables = ["*"], True, False, False, [*o._drop_tables_default, "FFTM"]
    f = TTFont(fonte.caminho, fontNumber=0)
    s = subset.Subsetter(o)
    s.populate(text="".join(letras) + "\u200c\u200d\u25cc")
    s.subset(f)
    if jogo and "name" in jogo.f:  # há quem procure a fonte pelo nome dela
        for i in (1, 2, 3, 4, 6, 16, 17):
            f["name"].removeNames(nameID=i)
        f["name"].names += [n for n in jogo.f["name"].names if n.nameID in (1, 2, 3, 4, 6, 16, 17)]
    f.save(saida)
    return Fonte(saida)


def nova(saida, usa, antes):
    """Grava em SAIDA uma fonte livre só com o que estes textos usam."""
    precisa = com_as_formas({c for c in unicodedata.normalize("NFC", usa + antes) if c.isprintable()} | {chr(c) for c in range(32, 127)})
    livres = Reservas(False)
    melhor = max(livres, key=lambda x: sum(ord(c) in x.cmap for c in precisa))
    base = recortar(melhor, precisa, None, saida + ".base")
    base.f = TTFont(base.caminho, fontNumber=0)
    m, faltam = Montagem(base, list(livres), melhor), ""
    for c in sorted(precisa - {chr(x) for x in base.cmap}):
        if d := m.copiar(c):
            m.por(c, d)
        elif not c.isspace():
            faltam += c
    m.gravar(saida)
    os.remove(saida + ".base")
    return {"montadas": "", "de_fora": "".join(c for c in usa if c not in faltam), "base": melhor.nome, "faltam": "".join(c for c in faltam if c in usa)}


def completar(entrada, saida, usa, antes):
    """Grava em SAIDA a fonte ENTRADA com as letras de USA."""
    if not os.path.getsize(entrada):
        return nova(saida, usa, antes)
    jogo = Fonte(entrada)
    if not jogo.cmap or not {"glyf", "CFF "} & set(jogo.f.keys()):
        return {"igual": "é de símbolos, ou de um tipo que não dá para completar"}
    antes = {c for c in antes if c.isalpha()}
    if sum(ord(c) in jogo.cmap for c in antes) < .8 * len(antes):
        return {"igual": "não escreve este texto"}
    precisa = com_as_formas({c for c in unicodedata.normalize("NFC", usa) if c.isprintable()})
    faltam = {c for c in precisa if ord(c) not in jogo.cmap and not c.isspace()}
    if not faltam:
        return {"igual": "já tem todas as letras"}
    livres, r = Reservas(jogo.grossa), {"montadas": "", "de_fora": "", "base": None, "faltam": ""}
    # As que nem tirando o acento são do alfabeto latino, ou as que se juntam às vizinhas: é outra escrita.
    alheias = {c for c in faltam if c.isalpha() and unicodedata.normalize("NFD", c)[0] > "\u024f" or unicodedata.category(c) in ("Mn", "Mc") and c > "\u036f"}
    base, medida, recorte = jogo, None, saida + ".base"
    if len(alheias) > 8 and (melhor := max(livres, key=lambda x: sum(ord(c) in x.cmap for c in alheias), default=None)):
        if sum(ord(c) in melhor.cmap for c in alheias) * 2 > len(alheias):
            base, medida, r["base"] = recortar(melhor, faltam, jogo, recorte), melhor, melhor.nome
            precisa |= {chr(c) for c in jogo.cmap if c < 0x2100 or len(jogo.cmap) < 3000}
            livres = [jogo, *livres]
    base.f = TTFont(base.caminho, fontNumber=0)
    m = Montagem(base, livres, medida)
    for c in sorted(precisa):
        if ord(c) in base.cmap:
            continue
        if c.isspace():
            m.por(c, ([], (jogo.largura(" ") if ord(" ") in jogo.cmap else jogo.em / 4) * base.em / jogo.em))
            continue
        d = m.montar(c) if base is jogo else None
        onde = "montadas" if d else "de_fora"
        d = d or m.copiar(c)
        if d:
            m.por(c, d)
            if ord(c) not in jogo.cmap:
                r[onde] += c
        elif ord(c) not in jogo.cmap:
            r["faltam"] += c
    if not m.novas and base is jogo:
        return {"igual": "nenhuma fonte daqui tem as letras que faltam", **r}
    m.gravar(saida)
    if os.path.exists(recorte):
        os.remove(recorte)
    return r


def uma(x):
    """Completa uma e diz o que fez."""
    nome = os.path.basename(x[0])
    try:
        r = completar(*x)
    except (TTLibError, OSError, KeyError, AssertionError, ValueError, IndexError, AttributeError, TypeError, ZeroDivisionError) as e:
        return f"aviso: {nome}: não deu para completar a letra ({type(e).__name__}: {e})"
    if "igual" in r:
        return f"{nome}: {r['igual']}"

    def umas(t):
        return f"{len(t)} letras ({' '.join(t[:16])}{' …' if len(t) > 16 else ''})"
    feito = [f"{umas(r['montadas'])} montadas com as dela"] if r["montadas"] else []
    feito += [f"{umas(r['de_fora'])} vindas de uma fonte livre"] if r["de_fora"] else []
    feito += [f"o alfabeto novo veio de {r['base']}"] if r["base"] else []
    return f"{nome}: " + ", ".join(feito) + (f"\naviso: {nome} continua sem {' '.join(r['faltam'][:12])}" if r["faltam"] else "")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.split("\n")[0])
    with open(sys.argv[1], encoding="utf-8") as f:
        p = json.load(f)
    lista = [(e, s, p["usa"], p["antes"]) for e, s in p["fontes"]]
    if len(lista) < 2:
        feitas = map(uma, lista)
    else:
        feitas = concurrent.futures.ProcessPoolExecutor(min(len(lista), len(os.sched_getaffinity(0)))).map(uma, lista)
    for r in feitas:
        print(r, flush=True)


if __name__ == "__main__":
    main()
