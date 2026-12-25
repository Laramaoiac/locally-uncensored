"""fonte ENTRADA SAIDA.{ttf,otf,woff,woff2,png}: troca o formato de uma fonte de letra ou desenha uma amostra dela.

Abre TTF, OTF, TTC, WOFF e WOFF2 (de uma coleção, a primeira). Um OpenType com curvas do PostScript vira TrueType
quando se pede .ttf. A amostra mostra as letras que a fonte tem, com os acentos do português.
"""

import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "py"))

from fontTools.pens.cu2quPen import Cu2QuPen  # noqa: E402
from fontTools.pens.ttGlyphPen import TTGlyphPen  # noqa: E402
from fontTools.ttLib import TTFont, TTLibError, newTable  # noqa: E402

LINHAS = ("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz", "áàâãäéêíóôõúüçñ ÁÂÃÉÊÍÓÔÕÚÇ", "0123456789  .,;:!?  ()[]{}  @#$%&*+-=/", "O jogo começa às 7h; não perca a ação.")


def em_truetype(f):
    """As curvas de terceiro grau do PostScript viram as de segundo grau do TrueType."""
    ordem, desenhos, erro = f.getGlyphOrder(), f.getGlyphSet(), f["head"].unitsPerEm / 1000
    f["loca"], f["glyf"] = newTable("loca"), newTable("glyf")
    f["glyf"].glyphOrder, f["glyf"].glyphs = ordem, {}
    for n in ordem:
        caneta = TTGlyphPen(desenhos)
        desenhos[n].draw(Cu2QuPen(caneta, erro, reverse_direction=True))
        f["glyf"][n] = g = caneta.glyph()
        f["hmtx"][n] = f["hmtx"][n][0], getattr(g, "xMin", 0)
    m = f["maxp"]
    m.tableVersion, m.maxZones = 0x00010000, 1
    for campo in ("maxTwilightPoints", "maxStorage", "maxFunctionDefs", "maxInstructionDefs", "maxStackElements", "maxSizeOfInstructions", "maxPoints", "maxContours",
                  "maxCompositePoints", "maxCompositeContours", "maxComponentElements", "maxComponentDepth"):
        setattr(m, campo, 0)
    p = f["post"]
    p.formatType, p.extraNames, p.mapping, p.glyphOrder = 2.0, [], {}, ordem
    for t in ("CFF ", "CFF2", "VORG"):
        if t in f:
            del f[t]
    f.sfntVersion = "\0\1\0\0"


def amostra(f, saida):
    from PIL import Image, ImageDraw, ImageFont
    f.flavor = None
    b = io.BytesIO()
    f.save(b)
    tem = set(f.getBestCmap() or ())
    linhas = [x for x in ("".join(c if ord(c) in tem or c == " " else "" for c in linha).strip() for linha in LINHAS) if x]
    if sum(map(len, linhas)) < 20:  # de símbolos ou de outro alfabeto: o que houver
        achadas = [chr(c) for c in sorted(tem) if c > 32][:160]
        linhas = ["".join(achadas[i:i + 20]) for i in range(0, len(achadas), 20)] or ["?"]
    letra = ImageFont.truetype(io.BytesIO(b.getvalue()), 56)
    nome = f["name"].getDebugName(4) or f["name"].getDebugName(1) or os.path.basename(saida)
    medidas = [letra.getbbox(x) for x in linhas]
    larga = max(int(m[2]) for m in medidas) + 80
    img = Image.new("RGB", (larga, 120 + 84 * len(linhas)), "white")
    d = ImageDraw.Draw(img)
    d.text((40, 24), nome, font=ImageFont.load_default(28), fill="#666666")
    for i, x in enumerate(linhas):
        d.text((40, 90 + 84 * i), x, font=letra, fill="black")
    img.save(saida)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.split("\n")[0])
    entrada, saida = sys.argv[1:]
    ext = os.path.splitext(saida)[1].lower()
    try:
        f = TTFont(entrada, fontNumber=0)
    except TTLibError as e:
        sys.exit(f"não abri a fonte: {e}")
    if ext == ".png":
        return amostra(f, saida)
    if ext not in (".ttf", ".otf", ".woff", ".woff2"):
        sys.exit(f"não faço {ext or 'um arquivo sem extensão'}: peça .ttf, .otf, .woff, .woff2 ou .png")
    if ext == ".ttf" and "glyf" not in f:
        em_truetype(f)
    f.flavor = {".woff": "woff", ".woff2": "woff2"}.get(ext)
    f.save(saida)
    print(f"{len(f.getGlyphOrder())} letras em {saida}")
    return None


main()
