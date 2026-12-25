"""Amostras e casos dos arquivos do dia a dia: documentos, planilhas, livros, páginas digitalizadas, fontes, 3D, bancos, músicas.

As amostras são feitas aqui à mão, para não sair do mesmo programa que depois as converte; só a
página "digitalizada" precisa do MuPDF, que a fotografa. O que saiu é lido por fora do motor.
"""

import json
import math
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import zipfile
import zlib

XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFICIO = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
LINHAS = ("Contrato de venda", "O comprador pagará em três vezes,", "sem juros, até dezembro.", "A entrega é no próximo mês.")
LETRA = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _pacote(tipos, principal, partes):
    """Um documento do Office: um zip com a lista do que há dentro."""
    ligacoes = "".join(f'<Override PartName="/{n}" ContentType="{t}"/>' for n, t in tipos.items())
    return {"[Content_Types].xml": f'{XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                                   f'<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>{ligacoes}</Types>',
            "_rels/.rels": f'{XML}<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="{OFICIO}/officeDocument" Target="{principal}"/></Relationships>', **partes}


def docx(foto):
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    d = "http://schemas.openxmlformats.org/drawingml/2006/"
    desenho = (f'<w:drawing><wp:inline xmlns:wp="{d}wordprocessingDrawing"><wp:extent cx="952500" cy="952500"/><wp:docPr id="1" name="foto"/>'
               f'<a:graphic xmlns:a="{d}main"><a:graphicData uri="{d}picture"><pic:pic xmlns:pic="{d}picture"><pic:nvPicPr><pic:cNvPr id="1" name="foto"/>'
               '<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rId2"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm>'
               '<a:off x="0" y="0"/><a:ext cx="952500" cy="952500"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData>'
               '</a:graphic></wp:inline></w:drawing>')
    corpo = '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Relatório</w:t></w:r></w:p>' + "".join(
        f"<w:p><w:r><w:t>{x}</w:t></w:r></w:p>" for x in LINHAS) + f"<w:p><w:r>{desenho}</w:r></w:p>"
    word = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    return _pacote({"word/document.xml": word + "document.main+xml", "word/styles.xml": word + "styles+xml"}, "word/document.xml", {
        "word/document.xml": f'{XML}<w:document xmlns:w="{w}" xmlns:r="{OFICIO}"><w:body>{corpo}</w:body></w:document>',
        "word/styles.xml": f'{XML}<w:styles xmlns:w="{w}"><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
                           '<w:rPr><w:b/><w:sz w:val="36"/></w:rPr></w:style></w:styles>',
        "word/_rels/document.xml.rels": f'{XML}<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="{OFICIO}/styles" Target="styles.xml"/>'
                                        f'<Relationship Id="rId2" Type="{OFICIO}/image" Target="media/foto.png"/></Relationships>',
        "word/media/foto.png": foto})


def xlsx(folhas):
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    tipo = "application/vnd.openxmlformats-officedocument.spreadsheetml."

    def folha(linhas):
        def celula(v, c):
            return f'<c r="{c}"><v>{v}</v></c>' if isinstance(v, (int, float)) else f'<c r="{c}" t="inlineStr"><is><t>{v}</t></is></c>'
        return f'{XML}<worksheet xmlns="{s}"><sheetData>' + "".join(
            f'<row r="{i}">' + "".join(celula(v, f"{chr(65 + k)}{i}") for k, v in enumerate(linha)) + "</row>" for i, linha in enumerate(linhas, 1)) + "</sheetData></worksheet>"
    nomes = list(folhas)
    return _pacote({"xl/workbook.xml": tipo + "sheet.main+xml", **{f"xl/worksheets/sheet{i}.xml": tipo + "worksheet+xml" for i in range(1, len(nomes) + 1)}}, "xl/workbook.xml", {
        "xl/workbook.xml": f'{XML}<workbook xmlns="{s}" xmlns:r="{OFICIO}"><sheets>' + "".join(
            f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(nomes, 1)) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'{XML}<Relationships xmlns="{RELS}">' + "".join(
            f'<Relationship Id="rId{i}" Type="{OFICIO}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(nomes) + 1)) + "</Relationships>",
        **{f"xl/worksheets/sheet{i}.xml": folha(folhas[n]) for i, n in enumerate(nomes, 1)}})


def fodp(paginas):
    """Uma apresentação do LibreOffice num XML só."""
    o = "urn:oasis:names:tc:opendocument:xmlns:"
    nomes = {"office": "office", "draw": "drawing", "text": "text", "style": "style", "presentation": "presentation"}
    x = " ".join(f'xmlns:{k}="{o}{v}:1.0"' for k, v in nomes.items())
    x += f' xmlns:fo="{o}xsl-fo-compatible:1.0" xmlns:svg="{o}svg-compatible:1.0" office:version="1.3" office:mimetype="application/vnd.oasis.opendocument.presentation"'
    return (f'{XML}<office:document {x}><office:automatic-styles><style:page-layout style:name="L"><style:page-layout-properties fo:page-width="28cm" fo:page-height="21cm"/>'
            '</style:page-layout></office:automatic-styles><office:master-styles><style:master-page style:name="M" style:page-layout-name="L"/></office:master-styles>'
            "<office:body><office:presentation>" + "".join(
                f'<draw:page draw:name="p{i}" draw:master-page-name="M"><draw:frame svg:x="2cm" svg:y="2cm" svg:width="24cm" svg:height="4cm"><draw:text-box><text:p>{t}</text:p>'
                "</draw:text-box></draw:frame></draw:page>" for i, t in enumerate(paginas, 1)) + "</office:presentation></office:body></office:document>")


def epub(foto):
    return {"mimetype": "application/epub+zip",
            "META-INF/container.xml": f'{XML}<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                                      '<rootfile full-path="livro.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
            "livro.opf": f'{XML}<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                         '<dc:identifier id="id">urn:trecompi:livro</dc:identifier><dc:title>O caminho</dc:title><dc:language>pt-BR</dc:language>'
                         '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata><manifest><item id="n" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                         '<item id="a" href="um.xhtml" media-type="application/xhtml+xml"/><item id="b" href="dois.xhtml" media-type="application/xhtml+xml"/>'
                         '<item id="f" href="foto.png" media-type="image/png"/></manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>',
            "nav.xhtml": f'{XML}<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Índice</title></head><body><nav epub:type="toc"><ol>'
                         '<li><a href="um.xhtml">A saída</a></li><li><a href="dois.xhtml">A chegada</a></li></ol></nav></body></html>',
            "um.xhtml": f'{XML}<html xmlns="http://www.w3.org/1999/xhtml"><head><title>A saída</title></head><body><h1>A saída</h1><p>Era manhã de verão.</p><img src="foto.png" alt="a foto"/></body></html>',
            "dois.xhtml": f'{XML}<html xmlns="http://www.w3.org/1999/xhtml"><head><title>A chegada</title></head><body><h1>A chegada</h1><p>Já era noite, e fazia frio.</p></body></html>',
            "foto.png": foto}


def pdf(paginas, tamanho=22):
    """Um PDF com as linhas de cada página, na Helvetica que todo leitor tem."""
    objs = ["<</Type/Catalog/Pages 2 0 R>>", "", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    filhos = []
    for linhas in paginas:
        t = f"BT /F {tamanho} Tf {tamanho * 1.5} TL 60 760 Td ".encode() + b"".join(
            b"(" + re.sub(rb"([()\\])", rb"\\\1", x.encode("cp1252")) + b") Tj T* " for x in linhas) + b"ET"
        t = zlib.compress(t)
        objs.append(b"<</Length %d/Filter/FlateDecode>>stream\n" % len(t) + t + b"\nendstream")
        objs.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F 3 0 R>>>>/Contents {len(objs)} 0 R>>")
        filhos.append(f"{len(objs)} 0 R")
    objs[1] = f"<</Type/Pages/Count {len(filhos)}/Kids[{' '.join(filhos)}]>>"
    b, onde = b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n", []
    for i, x in enumerate(objs, 1):
        onde.append(len(b))
        b += b"%d 0 obj\n" % i + (x.encode() if isinstance(x, str) else x) + b"\nendobj\n"
    return b + b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % p for p in onde) + (
        b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, len(b)))


def midi(notas=(60, 64, 67, 72)):
    trilha = b"\0\xff\x51\x03\x07\xa1\x20\0\xc0\0" + b"".join(b"\0\x90%c\x64\x60\x80%c\0" % (n, n) for n in notas) + b"\0\xff\x2f\0"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, 96) + b"MTrk" + struct.pack(">I", len(trilha)) + trilha


def mod():
    """Uma música de rastreador (.mod): um som de 64 pontos e um compasso com quatro notas."""
    som = bytes(int(100 * math.sin(i / 32 * math.pi)) & 255 for i in range(64))
    b = b"batida".ljust(20, b"\0") + b"onda".ljust(22, b"\0") + struct.pack(">HBBHH", 32, 0, 64, 0, 32) + (b"\0" * 22 + struct.pack(">HBBHH", 0, 0, 0, 0, 1)) * 30
    linhas = bytearray(1024)
    for linha, periodo in ((0, 428), (16, 340), (32, 285), (48, 214)):
        linhas[linha * 16:linha * 16 + 4] = struct.pack(">HBB", periodo, 0x10, 0)
    return b + bytes([1, 127]) + bytes(128) + b"M.K." + bytes(linhas) + som


def cubo():
    v = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    faces = ((1, 2, 4, 3), (5, 7, 8, 6), (1, 5, 6, 2), (3, 4, 8, 7), (1, 3, 7, 5), (2, 6, 8, 4))
    obj = "o cubo\n" + "".join("v %d %d %d\n" % p for p in v) + "".join("f %d %d %d %d\n" % f for f in faces)
    stl = "solid cubo\n"
    for a, b, c, d in faces:
        for t in ((a, b, c), (a, c, d)):
            stl += "facet normal 0 0 0\nouter loop\n" + "".join("vertex %d %d %d\n" % v[i - 1] for i in t) + "endloop\nendfacet\n"
    return obj, stl + "endsolid cubo\n"


def criar(pasta, bola):
    """Grava as amostras em PASTA/escritorio; BOLA é um PNG."""
    pasta = os.path.join(pasta, "escritorio")
    os.makedirs(pasta, exist_ok=True)

    def grava(n, d):
        with open(os.path.join(pasta, n), "wb") as f:
            f.write(d.encode() if isinstance(d, str) else d)

    def zipa(n, itens):
        with zipfile.ZipFile(os.path.join(pasta, n), "w") as z:
            for k, v in itens.items():
                z.writestr(k, v, zipfile.ZIP_STORED if k == "mimetype" else zipfile.ZIP_DEFLATED)
    zipa("contrato.docx", docx(bola))
    zipa("tabela.xlsx", xlsx({"Preços": [("Item", "Preço"), ("Maçã, verde", 3.5)], "Clientes": [("Nome",), ("João",)]}))
    grava("contas.csv", "Item;Preço\nMaçã, verde;3,50\n".encode("cp1252"))
    grava("carta.rtf", r"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Arial;}}\f0\fs24 Ol\'e1, Jo\'e3o.\par O p\'e3o est\'e1 pronto.\par}")
    grava("aula.fodp", fodp(["Fotossíntese", "A luz do sol"]))
    grava("leia-me.md", "# Relatório\n\nAção, coração e **pão**.\n\n- um\n- dois\n")
    zipa("livro.epub", epub(bola))
    grava("pagina.pdf", pdf([LINHAS, ("Segunda página", "Fim.")]))
    zipa("gibi.cbz", {f"{i:02d}.png": bola for i in (1, 2, 3)})
    grava("fala.srt", "1\n00:00:01,000 --> 00:00:02,500\nOlá, João!\n\n2\n00:00:03,000 --> 00:00:04,000\nAté amanhã.\n")
    grava("escala.mid", midi())
    grava("batida.mod", mod())
    grava("desenho.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#245"/><circle cx="60" cy="50" r="30" fill="#d33"/></svg>')
    obj, stl = cubo()
    grava("cubo.obj", obj)
    grava("cubo.stl", stl)
    grava("nintendinho.nes", b"NES\x1a\x02\x01" + bytes(10) + os.urandom(3 << 13))
    dest = os.path.join(pasta, "agenda.sqlite")
    if os.path.exists(dest):
        os.remove(dest)
    con = sqlite3.connect(dest)
    con.executescript("create table pessoas (nome text, idade integer); insert into pessoas values ('João', 41), ('Conceição', 37); create table vazia (x);")
    con.close()
    if os.path.isfile(LETRA):
        shutil.copy(LETRA, os.path.join(pasta, "letra.ttf"))
    if shutil.which("mutool"):  # a mesma página, mas como foto
        foto = os.path.join(pasta, "texto.png")
        subprocess.run(["mutool", "draw", "-q", "-r", "150", "-o", foto, os.path.join(pasta, "pagina.pdf"), "1"], check=True, stderr=subprocess.DEVNULL)
        subprocess.run(["mutool", "convert", "-o", os.path.join(pasta, "digitalizado.pdf"), foto], check=True, stderr=subprocess.DEVNULL)


def ler(c):
    """O texto de um arquivo pronto, sem as marcas."""
    e = c.rsplit(".", 1)[-1]
    if e == "pdf":
        t = subprocess.run(["mutool", "draw", "-q", "-F", "txt", c], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=60).stdout.decode()
    elif zipfile.is_zipfile(c):
        with zipfile.ZipFile(c) as z:
            t = " ".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith((".xml", ".xhtml", ".html", ".txt", ".csv", ".md")))
    else:
        with open(c, encoding="utf-8") as f:
            t = f.read()
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))


def diz(tipo, *textos, dentro=()):
    """O pronto do TIPO tem os TEXTOS e, se for um pacote, um arquivo com cada nome de DENTRO."""
    def f(saida, p, r):
        t = ler(p[tipo])
        for x in textos:
            if x not in t:
                raise ValueError(f"{os.path.basename(p[tipo])} não diz {x!r}: {t[:300]!r}")
        nomes = zipfile.ZipFile(p[tipo]).namelist() if dentro else ()
        for x in dentro:
            if not any(n.endswith(x) for n in nomes):
                raise ValueError(f"falta {x} em {os.path.basename(p[tipo])}: {nomes[:20]}")
    return f


def pontos(tipo, quantos):
    """O modelo 3D tem QUANTOS pontos diferentes, contados no próprio arquivo."""
    def f(saida, p, r):
        with zipfile.ZipFile(p[tipo]) if zipfile.is_zipfile(p[tipo]) else open(p[tipo], "rb") as g:
            b = g.read(next(n for n in g.namelist() if n.endswith("." + tipo))) if isinstance(g, zipfile.ZipFile) else g.read()
        if tipo == "glb":
            n = struct.unpack_from("<I", b, 12)[0]
            j = json.loads(b[20:20 + n])
            a = j["accessors"][j["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
            v = j["bufferViews"][a["bufferView"]]
            i = 20 + n + 8 + v.get("byteOffset", 0) + a.get("byteOffset", 0)
            achei = {struct.unpack_from("<3f", b, i + k * v.get("byteStride", 12)) for k in range(a["count"])}
        else:
            achei = {tuple(map(float, x)) for x in re.findall(r"^v\s+(\S+)\s+(\S+)\s+(\S+)", b.decode(), re.M)}
        if len(achei) != quantos:
            raise ValueError(f"o modelo ficou com {len(achei)} pontos: {sorted(achei)[:10]}")
    return f


def dura(tipo, minimo, maximo):
    """O som pronto dura entre MINIMO e MAXIMO segundos e não é silêncio."""
    def f(saida, p, r):
        t = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-i", p[tipo], "-af", "volumedetect", "-f", "null", "-"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           timeout=60).stderr.decode()
        h, m, s = map(float, re.search(r"Duration: (\d+):(\d+):([\d.]+)", t).groups())
        pico = float(re.search(r"max_volume: (-?[\d.]+)", t)[1])
        if not minimo <= h * 3600 + m * 60 + s <= maximo or pico < -40:
            raise ValueError(f"dura {h * 3600 + m * 60 + s:.1f} s, com pico de {pico} dB")
    return f


def reconheceu(nome):
    def f(saida, p, r):
        if r["nome"] != nome:
            raise ValueError(f"disse que é {r['nome']}")
    return f


FOTO = ("Contrato de venda", "sem juros", "dezembro")
CASOS = [("escritorio/" + c[0], *c[1:]) for c in (
    ("contrato.docx", "pdf", "automatico", diz("pdf", *LINHAS, "Relatório"), "soffice mutool"),
    ("contrato.docx", "epub", "automatico", diz("epub", *LINHAS, dentro=[".png"]), "pandoc"),
    ("contrato.docx", "md", "automatico", diz("md", "# Relatório", *LINHAS, dentro=[".png"]), "pandoc"),
    ("contrato.docx", "recursos", "automatico", None, ""),
    ("carta.rtf", "docx", "automatico", diz("docx", "Olá, João.", "O pão está pronto."), "soffice"),
    ("leia-me.md", "pdf", "automatico", diz("pdf", "Ação, coração e pão."), "soffice pandoc mutool"),
    ("tabela.xlsx", "csv", "automatico", diz("csv", '"Maçã, verde",3.5', "João"), "soffice"),
    ("contas.csv", "xlsx", "automatico", diz("xlsx", "Maçã, verde", "Preço"), "soffice"),
    ("aula.fodp", "pptx", "automatico", diz("pptx", "Fotossíntese", "A luz do sol"), "soffice"),
    ("aula.fodp", "png", "automatico", None, "soffice mutool"),
    ("livro.epub", "pdf", "automatico", diz("pdf", "Era manhã de verão.", "Já era noite, e fazia frio."), "mutool"),
    ("livro.epub", "docx", "automatico", diz("docx", "Era manhã de verão.", "Já era noite, e fazia frio.", dentro=[".png"]), "pandoc"),
    ("pagina.pdf", "docx", "automatico", diz("docx", *LINHAS, "Segunda página"), "mutool pandoc"),
    ("pagina.pdf", "png", "automatico", None, "mutool"),
    ("digitalizado.pdf", "txt", "automatico", diz("txt", *FOTO), "mutool pandoc tesseract"),
    ("texto.png", "docx", "automatico", diz("docx", *FOTO), "ffmpeg tesseract"),
    ("texto.png", "pdf", "automatico", None, "ffmpeg mutool"),
    ("gibi.cbz", "pdf", "automatico", None, "mutool"),
    ("letra.ttf", "woff2", "automatico", None, "fonte"),
    ("letra.ttf", "png", "automatico", None, "fonte"),
    ("cubo.obj", "glb", "automatico", pontos("glb", 8), "assimp"),
    ("cubo.stl", "obj", "automatico", pontos("obj", 8), "assimp"),
    ("agenda.sqlite", "csv", "automatico", diz("csv", "João,41", "Conceição,37"), ""),
    ("agenda.sqlite", "sql", "automatico", diz("sql", "'João',41"), "duas-barras"),
    ("fala.srt", "vtt", "automatico", diz("vtt", "WEBVTT", "Olá, João!"), "ffmpeg"),
    ("fala.srt", "txt", "automatico", diz("txt", "Olá, João! Até amanhã."), "ffmpeg"),
    ("escala.mid", "mp3", "automatico", dura("mp3", 1.5, 12), "fluidsynth ffmpeg"),
    ("batida.mod", "ogg", "automatico", dura("ogg", 5, 12), "openmpt123 ffmpeg"),
    ("desenho.svg", "png", "automatico", None, "rsvg-convert"),
    ("nintendinho.nes", None, "manual", reconheceu("Cartucho de Nintendinho (NES)"), ""),
)]
