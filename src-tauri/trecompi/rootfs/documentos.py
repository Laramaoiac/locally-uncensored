"""Documentos, planilhas, livros, fontes, modelos 3D, bancos de dados, músicas e legendas: quem é, e em que vira."""

import base64
import concurrent.futures
import csv
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import urllib.parse
import zipfile

from formatos import seguro, u16, u32
from nucleo import Falha, Rota, achar, contar_arquivos, dica_ferramenta, extrair_zip_seguro, nome_arquivo, tamanho_legivel

# ─── reconhecer ─────────────────────────────────────────────────────────────

# Pela marca, numa posição fixa: (posição, marca, nome, mídia). A mídia é a linha de OPCOES, no destinos.py.
MARCAS = (
    (0, b"%PDF", "Documento PDF", "pdf"), (0, b"AT&TFORM", "Documento DjVu", "paginas"), (0, b"%!PS", "Documento PostScript", "paginas"),
    (0, b"\xc5\xd0\xd3\xc6", "Desenho EPS", "paginas"), (0, b"{\\rtf", "Documento RTF", "documento"), (0, b"\xffWPC", "Documento WordPerfect", "documento"),
    (60, b"BOOKMOBI", "Livro do Kindle (MOBI)", "livro"), (60, b"TEXtREAd", "Livro do Palm", "livro"),
    (0, b"wOFF", "Fonte WOFF", "fonte"), (0, b"wOF2", "Fonte WOFF2", "fonte"), (0, b"ttcf", "Coleção de fontes TrueType", "fonte"),
    (0, b"\0\1\0\0\0", "Fonte TrueType", "fonte"), (0, b"true\0", "Fonte TrueType", "fonte"), (0, b"OTTO", "Fonte OpenType", "fonte"),
    (0, b"glTF", "Modelo 3D (GLB)", "modelo3d"), (0, b"Kaydara FBX Binary", "Modelo 3D (FBX)", "modelo3d"), (0, b"ply\n", "Modelo 3D (PLY)", "modelo3d"),
    (0, b"ply\r", "Modelo 3D (PLY)", "modelo3d"), (0, b"xof 0", "Modelo 3D do DirectX (.x)", "modelo3d"), (0, b"PMX ", "Modelo 3D do MikuMikuDance", "modelo3d"),
    (0, b"IDP2", "Modelo 3D do Quake II (MD2)", "modelo3d"), (0, b"IDP3", "Modelo 3D do Quake III (MD3)", "modelo3d"), (0, b"IDPO", "Modelo 3D do Quake (MDL)", "modelo3d"),
    (0, b"MS3D000000", "Modelo 3D do MilkShape", "modelo3d"), (0, b"HIERARCHY", "Movimento 3D (BVH)", "modelo3d"),
    (4, b"Standard Jet DB", "Banco do Access (.mdb)", "banco"), (4, b"Standard ACE DB", "Banco do Access (.accdb)", "banco"),
    (0, b"SQLite format 3", "Banco de dados SQLite", "banco"),
    (0, b"MThd", "Música MIDI", "musica"), (0, b"Extended Module: ", "Música de tracker (XM)", "musica"), (0, b"IMPM", "Música de tracker (IT)", "musica"),
    (44, b"SCRM", "Música de tracker (S3M)", "musica"), *((1080, m, "Música de tracker (MOD)", "musica") for m in (b"M.K.", b"M!K!", b"FLT4", b"4CHN", b"6CHN", b"8CHN")),
    (0, b"\0\0\0\x0cjP  ", "Imagem JPEG 2000", "imagem"), (0, b"\xff\x4f\xff\x51", "Imagem JPEG 2000", "imagem"), (0, b"\0\0\0\x0cJXL ", "Imagem JPEG XL", "imagem"),
    (0, b"#?RADIANCE", "Imagem HDR", "imagem"), (0, b"#?RGBE", "Imagem HDR", "imagem"), (0, b"\x76\x2f\x31\x01", "Imagem EXR", "imagem"),
    (0, b"\x01\xda\x00", "Imagem SGI", "imagem"), (0, b"\x01\xda\x01", "Imagem SGI", "imagem"), (0, b"/* XPM */", "Imagem XPM", "imagem"), (0, b"qoif", "Imagem QOI", "imagem"),
    (0, b"gimp xcf", "Imagem do GIMP", "imagem"), (4, b"ftypcrx ", "Foto RAW da Canon (CR3)", "imagem"), (0, b"FUJIFILMCCD-RAW", "Foto RAW da Fujifilm", "imagem"),
    (0, b"IIU\0", "Foto RAW da Panasonic", "imagem"), (0, b"IIRO", "Foto RAW da Olympus", "imagem"),
    *((0, b"P" + n + s, "Imagem PNM", "imagem") for n in (b"1", b"2", b"3", b"4", b"5", b"6", b"7") for s in (b"\n", b" ", b"\r")),
    (0, b"\x0b\x77", "Som AC-3", "som"), (0, b".snd\0\0", "Som AU", "som"), (0, b"caff", "Som CAF", "som"), (0, b"MAC ", "Som APE", "som"), (0, b"wvpk", "Som WavPack", "som"),
    (0, b"TTA1", "Som TTA", "som"), (0, b"\x7f\xfe\x80\x01", "Som DTS", "som"), (0, b"MPCK", "Som Musepack", "som"))
# Pelo que começa um XML ou outro texto.
TEXTOS = ((b"<FictionBook", "Livro FictionBook", "livro"), (b"<COLLADA", "Modelo 3D (COLLADA)", "modelo3d"), (b"<svg", "Desenho SVG", "desenho"),
          (b"<X3D", "Modelo 3D (X3D)", "modelo3d"), (b"ISO-10303-21", "Modelo 3D de construção (IFC)", "modelo3d"), (b"http://www.w3.org/ns/ttml", "Legenda TTML", "legendas"),
          (b"opendocument.spreadsheet", "Planilha OpenDocument", "planilha"), (b"opendocument.presentation", "Apresentação OpenDocument", "slides"),
          (b"opendocument.graphics", "Desenho OpenDocument", "desenho"), (b"opendocument.text", "Documento OpenDocument", "documento"))
# Pela extensão, quando o conteúdo não tem marca própria: mídia: {extensões: nome}.
EXTENSOES = {
    "documento": {"md markdown": "Texto Markdown", "rst": "Texto reStructuredText", "tex latex": "Documento LaTeX", "org": "Texto Org", "ipynb": "Caderno do Jupyter",
                  "textile": "Texto Textile", "typ": "Documento Typst", "opml": "Tópicos OPML", "txt": "Texto puro", "lwp": "Documento do Lotus", "abw": "Documento do AbiWord"},
    "planilha": {"csv": "Tabela CSV", "tsv tab": "Tabela TSV", "dbf": "Tabela dBase", "wk1 wk3 wk4 123": "Planilha do Lotus 1-2-3", "wb1 wb2 wq1": "Planilha do Quattro Pro",
                 "slk": "Planilha SYLK", "dif": "Planilha DIF"},
    "desenho": {"wmf": "Desenho WMF", "emf": "Desenho EMF", "cdr": "Desenho do CorelDRAW", "fh fh7 fh8 fh9 fh10 fh11": "Desenho do FreeHand", "pmd pm6 p65": "Página do PageMaker",
                "qxd qxp": "Página do QuarkXPress", "zmf": "Desenho do Zoner"},
    "modelo3d": {"obj": "Modelo 3D (OBJ)", "stl": "Modelo 3D (STL)", "gltf": "Modelo 3D (glTF)", "3ds": "Modelo 3D (3DS)", "ase ask": "Modelo 3D (ASE)", "lwo": "Modelo 3D (LightWave)",
                 "off": "Modelo 3D (OFF)", "ac": "Modelo 3D (AC3D)", "blend": "Modelo 3D do Blender", "fbx": "Modelo 3D (FBX)", "md5mesh": "Modelo 3D do Doom 3", "smd": "Modelo 3D do Half-Life",
                 "wrl": "Modelo 3D (VRML)", "dxf": "Desenho do AutoCAD (DXF)", "cob scn": "Modelo 3D (TrueSpace)", "iqm": "Modelo 3D (IQM)", "nff": "Modelo 3D (NFF)", "raw": "Modelo 3D (RAW)"},
    "legendas": {"srt": "Legenda SRT", "vtt": "Legenda WebVTT", "ass ssa": "Legenda ASS", "lrc": "Letra com tempo (LRC)", "sub": "Legenda MicroDVD", "smi sami": "Legenda SAMI",
                 "sbv": "Legenda do YouTube", "ttml dfxp": "Legenda TTML"},
    "livro": {"azw azw3 prc": "Livro do Kindle"}, "quadrinhos": {"cbr": "Quadrinhos (CBR)", "cb7": "Quadrinhos (CB7)"},
    "imagem": {"cr2": "Foto RAW da Canon", "nef nrw": "Foto RAW da Nikon", "arw srf sr2": "Foto RAW da Sony", "dng": "Foto RAW (DNG)", "pef": "Foto RAW da Pentax", "orf": "Foto RAW da Olympus",
               "raf": "Foto RAW da Fujifilm", "rw2": "Foto RAW da Panasonic", "xbm": "Imagem XBM", "ras sun": "Imagem Sun", "pct pict": "Imagem PICT", "kra": "Imagem do Krita", "wbmp": "Imagem WBMP"},
}
POR_EXTENSAO = {e: (nome, midia) for midia, linha in EXTENSOES.items() for exts, nome in linha.items() for e in exts.split()}
RAW = {"cr2", "cr3", "nef", "nrw", "arw", "srf", "sr2", "dng", "pef", "orf", "raf", "rw2"}
# Os que são texto: com um byte zero no começo, a extensão mente.
SO_TEXTO = {e for e, (_, m) in POR_EXTENSAO.items() if m in ("documento", "legendas") or e in ("csv", "tsv", "tab", "slk", "dif", "obj", "gltf", "ase", "ask", "off", "ac", "md5mesh", "smd",
                                                                                              "wrl", "nff", "raw", "xbm")} - {"lwp"}
# Texto que não vira outra coisa, mas tem nome.
CODIGOS = {e: nome for exts, nome in {
    "js mjs cjs jsx": "Código JavaScript", "ts tsx": "Código TypeScript", "cs": "Código C#", "vb": "Código Visual Basic", "kt kts": "Código Kotlin", "swift": "Código Swift",
    "m mm": "Código Objective-C", "go": "Código Go", "rs": "Código Rust", "rb": "Código Ruby", "php": "Código PHP", "pl pm": "Código Perl", "lua": "Código Lua", "dart": "Código Dart",
    "gd": "Código do Godot (GDScript)", "gml": "Código do GameMaker", "hx": "Código Haxe", "as": "Código ActionScript", "pas dpr": "Código Pascal", "scala": "Código Scala",
    "asm s": "Código Assembly", "smali": "Código Smali", "sh bash zsh": "Roteiro de terminal", "bat cmd": "Roteiro do Windows (BAT)", "ps1": "Roteiro do PowerShell",
    "vert frag glsl hlsl shader cg fx": "Programa da placa de vídeo (shader)", "css scss sass less": "Estilo de página (CSS)", "sql": "Comandos de banco (SQL)",
    "json jsonc json5": "Dados JSON", "yaml yml": "Dados YAML", "toml": "Dados TOML", "xml plist manifest": "Dados XML", "ini cfg conf": "Configuração", "reg": "Registro do Windows",
    "properties": "Textos de programa (Java)", "po pot": "Textos de programa (gettext)", "strings": "Textos de programa (Apple)", "resx": "Textos de programa (.NET)",
    "xlf xliff": "Textos para traduzir (XLIFF)", "arb": "Textos de programa (Flutter)", "rpy": "Código do Ren'Py", "log": "Registro de programa", "ics": "Agenda (iCalendar)", "vcf": "Contatos (vCard)",
    "eml": "E-mail", "torrent": "Torrent", "cue": "Índice de um CD", "diff patch": "Diferença entre arquivos"}.items() for e in exts.split()}
NO_ZIP = (("word/document.xml", "Documento do Word", "documento"), ("xl/workbook.xml", "Planilha do Excel", "planilha"), ("xl/workbook.bin", "Planilha do Excel", "planilha"),
          ("ppt/presentation.xml", "Apresentação do PowerPoint", "slides"), ("visio/document.xml", "Desenho do Visio", "desenho"), ("3D/3dmodel.model", "Modelo 3D (3MF)", "modelo3d"),
          ("FixedDocSeq.fdseq", "Documento XPS", "paginas"), ("FixedDocumentSequence.fdseq", "Documento XPS", "paginas"))
MIMES = {"epub+zip": ("Livro EPUB", "livro"), "opendocument.text": ("Documento OpenDocument", "documento"), "opendocument.spreadsheet": ("Planilha OpenDocument", "planilha"),
         "opendocument.presentation": ("Apresentação OpenDocument", "slides"), "opendocument.graphics": ("Desenho OpenDocument", "desenho")}
IWORK = {".pages": ("Documento do Pages", "documento"), ".numbers": ("Planilha do Numbers", "planilha"), ".key": ("Apresentação do Keynote", "slides")}
OLE = (("WordDocument", "Documento do Word (.doc)", "documento"), ("Workbook", "Planilha do Excel (.xls)", "planilha"), ("Book", "Planilha do Excel (.xls)", "planilha"),
       ("PowerPoint Document", "Apresentação do PowerPoint (.ppt)", "slides"), ("VisioDocument", "Desenho do Visio (.vsd)", "desenho"),
       ("Quill", "Publicação do Publisher (.pub)", "desenho"), ("MatOST", "Documento do Works", "documento"))
IMAGENS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
DE_DENTRO = (*IMAGENS, ".svg", ".tif", ".tiff", ".wmf", ".emf", ".jp2", ".mp3", ".m4a", ".wav", ".ogg", ".mp4", ".avi", ".mov", ".wmv", ".ttf", ".otf", ".woff", ".woff2")


def nomes_ole(caminho, limite=2000):
    """Os nomes dentro de um arquivo composto da Microsoft (.doc, .xls, .ppt, .msi, .msg)."""
    nomes = []
    with open(caminho, "rb") as f:
        cab = f.read(512)
        tam = 1 << min(u16(cab, 30), 16)

        def setor(n):
            f.seek((n + 1) * tam)
            return f.read(tam)
        n = u32(cab, 48)
        while n < 0xFFFFFFFA and len(nomes) < limite:
            b = setor(n)
            nomes += [b[o:o + max(0, min(u16(b, o + 64), 64) - 2)].decode("utf-16-le", "replace") for o in range(0, len(b) - 127, 128) if b[o + 66]]
            fat, resto = divmod(n, tam // 4)
            tabela = setor(u32(cab, 76 + 4 * fat)) if fat < 109 else b""
            if len(tabela) < tam or not b:
                break
            n = u32(tabela, resto * 4)
    return nomes


def do_ole(caminho, ext):
    """(nome, mídia) de um arquivo composto; mídia None se ele não vira outro formato daqui."""
    nomes = nomes_ole(caminho)
    for n, nome, midia in OLE:
        if n in nomes:
            return nome, midia
    if "EncryptedPackage" in nomes:
        return "Documento do Office com senha", None
    if any(n.startswith("__properties_version") for n in nomes):
        return "E-mail do Outlook (.msg)", None
    return ("Instalador do Windows (MSI)" if ext in (".msi", ".msp", ".msm") or any(ord(c) >= 0x3800 for n in nomes for c in n) else "Arquivo composto da Microsoft"), "pacote"


def do_zip(nomes, ler, ext):
    """(nome, mídia) de um documento que por dentro é um zip, ou None."""
    conjunto = {n.lower() for n in nomes}
    for n, nome, midia in NO_ZIP:
        if n.lower() in conjunto:
            return nome, midia
    if "mimetype" in conjunto:
        m = ler("mimetype", 200).decode("latin-1")
        achou = next((v for k, v in MIMES.items() if m.strip().endswith((k, k + "-template"))), None)
        if achou:
            return achou
    if ext in IWORK and any(n.startswith("Index") for n in nomes):
        return IWORK[ext]
    if ext == ".cbz" and any(n.lower().endswith(IMAGENS) for n in nomes):
        return "Quadrinhos (CBZ)", "quadrinhos"
    return None


EM_BASE64 = re.compile(rb"\s*[A-Za-z0-9+/_\r\n-]{64,}=*\s*")  # um arquivo inteiro escrito com letras: o que interessa está dentro


def do_texto(cab, ext):
    """(nome, mídia) de um arquivo sem marca numa posição fixa, ou None."""
    if EM_BASE64.fullmatch(cab):
        return None
    e, binario = ext[1:], b"\0" in cab[:4096] and cab[:2] not in (b"\xff\xfe", b"\xfe\xff")
    if not binario and cab.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] in (b"<", b"I"):
        for marca, nome, midia in TEXTOS:
            if marca in cab[:4096]:
                return nome, midia
    if e not in POR_EXTENSAO or binario and e in SO_TEXTO:
        return None
    if e == "obj" and not re.search(rb"(?m)^\s*(v|vn|vt|f|o|g|mtllib)\s", cab):
        return None
    if e == "sub" and not re.match(rb"(\xef\xbb\xbf)?(\{\d+\}\{\d*\}|\[INFORMATION\]|\d\d:\d\d:\d\d)", cab):
        return None
    return POR_EXTENSAO[e]


# ─── converter ──────────────────────────────────────────────────────────────

ABERTAS = {"documento", "planilha", "slides", "desenho", "livro", "quadrinhos", "pdf", "paginas", "fonte", "modelo3d", "banco", "legendas", "musica"}
# Em que formato se troca o texto de cada tipo que não dá para editar como está.
ABERTO = {"documento": "docx", "planilha": "xlsx", "slides": "pptx", "livro": "epub", "pdf": "docx", "paginas": "docx", "legendas": "srt"}
# O que o Pandoc lê: extensão → nome que ele dá.
PANDOC = {"md": "markdown", "markdown": "markdown", "rst": "rst", "tex": "latex", "latex": "latex", "org": "org", "ipynb": "ipynb", "textile": "textile", "typ": "typst", "opml": "opml",
          "fb2": "fb2", "epub": "epub", "docx": "docx", "odt": "odt", "rtf": "rtf", "html": "html", "xhtml": "html"}
MARCACAO = {"md", "markdown", "rst", "tex", "latex", "org", "ipynb", "textile", "typ", "opml", "fb2", "epub"}  # o LibreOffice não lê
CSV = "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,false,-1"  # vírgula, aspas, UTF-8, todas as folhas
ASSIMP = {"glb": "glb2", "obj": "obj", "stl": "stlb", "fbx": "fbx"}
SONS = "/usr/share/sounds/sf2/TimGM6mb.sf2"
MIDIA = {  # destino: (tipo, opções do ffmpeg, só trocar o recipiente)
    "mp4": ("video", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:a", "aac",
                      "-b:a", "160k", "-movflags", "+faststart"], ["-c", "copy", "-movflags", "+faststart"]),
    "webm": ("video", ["-c:v", "libvpx-vp9", "-crf", "33", "-b:v", "0", "-row-mt", "1", "-cpu-used", "4", "-c:a", "libopus"], ["-c", "copy"]),
    "mp3": ("som", ["-vn", "-c:a", "libmp3lame", "-q:a", "2"], ["-vn", "-c:a", "copy"]), "ogg": ("som", ["-vn", "-c:a", "libvorbis", "-q:a", "5"], ["-vn", "-c:a", "copy"]),
    "wav": ("som", ["-vn", "-c:a", "pcm_s16le"], None), "m4a": ("som", ["-vn", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"], ["-vn", "-c:a", "copy"]),
    "flac": ("som", ["-vn", "-c:a", "flac"], None),
    "gif": ("video", ["-vf", "fps=12,scale='min(480,iw)':-2:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", "-loop", "0"], None), "png": ("imagem", ["-frames:v", "1"], None),
    "jpg": ("imagem", ["-frames:v", "1", "-q:v", "2", "-pix_fmt", "yuvj420p"], None), "webp": ("imagem", ["-frames:v", "1", "-c:v", "libwebp", "-quality", "90"], None),
}
# Os codecs que cada recipiente leva e o Android toca: com eles dentro, basta trocar o recipiente.
CABEM = {"mp4": "h264 hevc av1 vp9 aac mp3 opus flac".split(), "webm": "vp8 vp9 av1 opus vorbis".split(), "mp3": ["mp3"], "ogg": "vorbis opus flac".split(),
         "m4a": "aac alac".split()}
FFMPEG_LEGENDA = {"srt": "srt", "vtt": "webvtt", "ass": "ass"}


def ler_texto_de(caminho):
    """O texto de um arquivo, na codificação em que ele estiver."""
    with open(caminho, "rb") as f:
        b = f.read()
    for c in ("utf-16",) if b[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return b.decode(c)
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1")


def separador(texto):
    """O que separa as colunas de uma tabela em texto."""
    linhas = [x for x in texto.splitlines()[:50] if x.strip()]
    return max(";\t|,", key=lambda s: (min((x.count(s) for x in linhas), default=0) > 0, sum(x.count(s) for x in linhas)))


def titulos(xhtml):
    """O MuPDF dá um título pelo tamanho da letra. O tamanho em que está quase todo o texto vira parágrafo, e os maiores, títulos."""
    conta = {t: 0 for t in ("h1", "h2", "h3", "p")}
    for t, dentro in re.findall(r"<(h[123]|p)\b[^>]*>(.*?)</\1>", xhtml, re.S):
        conta[t] += len(re.sub(r"<[^>]+>", "", dentro))
    corpo = list(conta).index(max(conta, key=conta.get))
    troca = {t: t if i < corpo else "p" for i, t in enumerate(conta)}
    return re.sub(r"<(/?)(h[123]|p)\b", lambda m: "<" + m[1] + troca[m[2]], xhtml)


class Oficina:
    """Os programas da peça `documentos`; tudo o que eles dizem vai para o log da etapa."""

    def __init__(self, motor, log):
        self.log, self.pasta, self.nome, self.fios = log, motor.soltar("documento"), motor.titulo(), motor.fios()

    def novo(self, nome):
        return os.path.join(self.pasta, nome)

    def rodar(self, *argv, sai=None):
        programa = achar(argv[0])
        if not programa:
            raise Falha(dica_ferramenta(argv[0]))
        with open(self.log, "ab") as g:
            g.write(("$ " + " ".join(argv) + "\n").encode())
            g.flush()
            # Com vários núcleos numa página só, o Tesseract fica muito mais lento: aqui é uma página por núcleo.
            r = subprocess.run([programa, *argv[1:]], cwd=self.pasta, stdout=g, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=3600,
                               env={**os.environ, "OMP_THREAD_LIMIT": "1"} if argv[0] == "tesseract" else None)
        if r.returncode or sai and not (os.path.isfile(sai) and os.path.getsize(sai)):
            raise Falha(f"o {argv[0]} não conseguiu (saída {r.returncode})")
        return sai

    def office(self, arq, para, entrada=None):
        """Tudo o que sai do LibreOffice quando ele abre ARQ e grava como PARA."""
        saida = self.novo("office")
        shutil.rmtree(saida, ignore_errors=True)
        self.rodar("soffice", "-env:UserInstallation=file://" + urllib.parse.quote(self.novo("perfil")), "--headless", "--norestore",
                   *([f"--infilter={entrada}"] if entrada else []), "--convert-to", para, "--outdir", saida, arq)
        feitos = [os.path.join(saida, n) for n in sorted(os.listdir(saida))] if os.path.isdir(saida) else []
        if not feitos:  # ele sai com 0 mesmo quando não abre
            raise Falha("o LibreOffice não conseguiu abrir este arquivo")
        return feitos

    def pandoc(self, arq, para, de=None, *mais):
        dest, titulo = self.novo(f"{nome_arquivo(self.nome)}.{para}"), self.novo("titulo.json")
        with open(titulo, "w", encoding="utf-8") as f:  # vale só se o documento não tiver o dele
            json.dump({"epub": {"title": self.nome}, "html": {"pagetitle": self.nome}}.get(para, {}), f)
        inteiro = [] if de == "rst" and para in ("txt", "md") else ["--standalone"]  # com ele, o subtítulo de um .rst some do texto
        self.rodar("pandoc", *inteiro, "--metadata-file", titulo, "--resource-path", os.path.dirname(arq), *(["-f", de] if de else []),
                   *{"txt": ["-t", "plain", "--wrap=none"], "html": ["--embed-resources"], "md": ["-t", "gfm", "--wrap=none", "--extract-media=imagens"]}.get(para, []),
                   *mais, "-o", dest, arq, sai=dest)
        return [dest, self.novo("imagens")] if para == "md" and os.path.isdir(self.novo("imagens")) else dest

    def paginas(self, pdf, pontos=150):
        self.rodar("mutool", "draw", "-q", "-r", str(pontos), "-o", self.novo("pagina-%03d.png"), pdf)
        return sorted(self.novo(n) for n in os.listdir(self.pasta) if n.startswith("pagina-"))

    def em_pdf(self, arq, ext):
        """DjVu, PostScript e XPS viram PDF; o PDF já é."""
        dest = self.novo("paginas.pdf")
        if ext == "pdf":
            return arq
        if ext in ("djvu", "djv"):
            return self.rodar("ddjvu", "-format=pdf", arq, dest, sai=dest)
        if ext in ("ps", "eps", "ai"):
            return self.rodar("gs", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-q", "-sDEVICE=pdfwrite", *(["-dEPSCrop"] if ext == "eps" else []), "-o", dest, arq, sai=dest)
        return self.rodar("mutool", "convert", "-O", "compress", "-o", dest, arq, sai=dest)

    def com_texto(self, pdf, fotos=True):
        """O texto das páginas em XHTML, com os títulos e, com FOTOS, as imagens."""
        dest = self.rodar("mutool", "convert", "-F", "xhtml", "-O", "preserve-images", "-o", self.novo("paginas.xhtml"), pdf, sai=self.novo("paginas.xhtml"))
        t = ler_texto_de(dest)
        if len(re.sub(r"<style>.*?</style>|<[^>]+>|\s", "", t, flags=re.S)) < 20:
            raise Falha("as páginas são fotos, sem texto dentro")
        os.makedirs(self.novo("fotos"), exist_ok=True)

        def guardar(m):
            nome = f"fotos/{len(os.listdir(self.novo('fotos'))) + 1:03d}.{'jpg' if m[1] == 'jpeg' else m[1]}"
            with open(self.novo(nome), "wb") as f:
                f.write(base64.b64decode(m[2]))
            return f'src="{nome}"'
        t = re.sub(r'src="data:image/(\w+);base64,([^"]+)"', guardar, t) if fotos else t
        with open(dest, "w", encoding="utf-8") as f:
            f.write(re.sub(r'<div id="page\d+">|</div>' + ("" if fotos else r"|<img\b[^>]*>"), "", titulos(t)))
        return dest

    def escrito(self, paginas, para):
        """O que o Tesseract lê nas imagens, no formato PARA."""
        def ler(n):
            um = self.novo(f"lido-{n}")
            self.rodar("tesseract", paginas[n], um, "-l", "por+eng")
            return ler_texto_de(um + ".txt").replace("\f", "\n").strip()
        with concurrent.futures.ThreadPoolExecutor(self.fios) as ex:
            tudo = "\n\n".join(t for t in ex.map(ler, range(len(paginas))) if t)
        if not tudo:
            raise Falha("não há texto para ler nestas imagens")
        dest = self.novo("lido.txt" if para == "txt" else "lido.html")
        with open(dest, "w", encoding="utf-8") as f:
            if para == "txt":
                f.write(tudo + "\n")
                return dest
            f.writelines(f"<p>{html.escape(' '.join(x.split()))}</p>\n" for x in re.split(r"\n\s*\n", tudo))
        return self.pandoc(dest, para, "html")


class Documentos:
    """As receitas de tudo o que não é programa, jogo nem pacote."""

    def converter_aberto(self, alvo, ident, d):
        """Entrega ALVO no formato D, na língua pedida se for um texto."""
        novo = alvo
        if self.lingua and ident["midia"] in ABERTO:
            novo, ident = self.documento_traduzido(alvo, ident)
        feito = self.um_so([novo], d) if novo != alvo and novo.lower().endswith("." + d) else self.levar(novo, ident, d)
        if feito:
            self.saiu(d, feito)

    def levar(self, alvo, ident, d, pronto=True):
        """Leva ALVO ao formato D, pelo caminho que der certo. PRONTO: o que sair já é o arquivo final, e não o de uma etapa do meio."""
        caminhos = self.caminhos(alvo, ident["midia"], os.path.splitext(alvo)[1].lower()[1:], d)
        if not caminhos:
            return self.manual(f"{ident['nome']} não vira {d.upper()}.")

        def rota(k, nome, func, *precisa):
            def f(log):
                feitos = func(Oficina(self, log))
                feitos = [feitos] if isinstance(feitos, str) else feitos
                r[:] = [self.um_so(feitos, d) if pronto else feitos[0]]
                return tamanho_legivel(os.path.getsize(r[0]))
            return Rota(k, nome, lambda: self.interna(k, f"Converter para {d.upper()} ({nome})", f, saida="pronto" if pronto else None, principal=True, precisa=precisa, com_log=True), 0,
                        {"entrada": 1, "versao": 1, "interno": 1}, ultimo=k == "ocr")  # lido da foto, o texto perde as imagens e os títulos
        r = []
        return r[0] if self.resolver(f"{ident['midia']}-{d}", [rota(*c) for c in caminhos]) else None

    def tirar_imagens(self, alvo, ident):
        """As imagens, os sons, os vídeos e as fontes de dentro de um documento."""
        pasta, ext = self.dir("imagens"), os.path.splitext(alvo)[1].lower()[1:]

        def f(log):
            o = Oficina(self, log)
            if ident["midia"] == "quadrinhos":
                extrair_zip_seguro(self.em_cbz(o, alvo), pasta, lambda n: n.lower().endswith(IMAGENS))
            elif ext in MARCACAO - {"epub"}:
                o.pandoc(alvo, "txt", PANDOC[ext], "--extract-media=" + pasta)
            elif ident["midia"] == "pdf" or ident["midia"] == "livro" and not zipfile.is_zipfile(alvo):
                o.rodar("mutool", "extract", alvo)
                for n in os.listdir(o.pasta):
                    shutil.move(o.novo(n), os.path.join(pasta, n))
            else:
                pacote = alvo if zipfile.is_zipfile(alvo) else o.office(alvo, "pptx" if ident["midia"] == "slides" else "docx")[0]
                extrair_zip_seguro(pacote, pasta, lambda n: n.lower().endswith(DE_DENTRO))
            n = contar_arquivos(pasta)
            if not n:
                raise Falha("não há imagens, sons nem fontes dentro deste documento")
            return f"{n} arquivos em imagens/"
        if self.interna("imagens", "Tirar o que há dentro do documento", f, saida="imagens", principal=True, com_log=True, precisa=["mutool"] if ext == "pdf" else []):
            self.rendeu("recursos", "imagens")

    def um_so(self, feitos, d):
        """Um arquivo fica com o nome do original; vários, e as pastas deles, vão juntos num zip."""
        base = os.path.join(self.dir("pronto"), self.nome_base())
        if len(feitos) == 1:
            dest = f"{base}.{d}"
            shutil.move(feitos[0], dest)
            return dest
        dest = f"{base}-{d}.zip"
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            for f in feitos:
                for c in [f] if os.path.isfile(f) else sorted(os.path.join(r, a) for r, _, fs in os.walk(f) for a in fs):
                    z.write(c, os.path.relpath(c, os.path.dirname(f)))
        return dest

    def caminhos(self, alvo, midia, ext, d):
        """[(id, nome, função(Oficina) → arquivo ou arquivos, programas...)], o melhor primeiro."""
        office, pandoc = "o LibreOffice", "o Pandoc"
        if midia == "documento" or midia == "livro" and ext in ("epub", "fb2"):
            if d == "pdf" and ext in MARCACAO:
                folha = ("pandoc-pdf", "o Pandoc e o LibreOffice", lambda o: o.office(o.pandoc(alvo, "odt", PANDOC[ext]), "pdf"), "pandoc", "soffice")
                return [("mupdf", "o MuPDF", lambda o: o.rodar("mutool", "convert", "-O", "compress", "-W", "420", "-H", "595", "-S", "11", "-o", o.novo("a.pdf"), alvo, sai=o.novo("a.pdf")), "mutool"),
                        folha] if midia == "livro" else [folha]
            pelo_pandoc = ("pandoc", pandoc, lambda o: o.pandoc(alvo, d, PANDOC[ext]), "pandoc")
            if ext in MARCACAO:
                return [pelo_pandoc]
            if d in ("pdf", "docx"):
                return [("office", office, lambda o: o.office(alvo, d), "soffice")] + ([pelo_pandoc] if d == "docx" and ext in PANDOC else [])
            pelo_word = ("office-pandoc", "o LibreOffice e o Pandoc", lambda o: o.pandoc(o.office(alvo, "docx")[0], d, "docx"), "soffice", "pandoc")
            return [pelo_pandoc, pelo_word] if ext in PANDOC else [pelo_word]
        if midia == "quadrinhos":
            return [("mupdf", "o MuPDF", lambda o: o.rodar("mutool", "convert", "-O", "compress", "-o", o.novo("a.pdf"), self.em_cbz(o, alvo), sai=o.novo("a.pdf")), "mutool", *([] if ext == "cbz" else ["extrair"]))]
        if midia == "livro":
            if d == "pdf":
                return [("mupdf", "o MuPDF", lambda o: o.rodar("mutool", "convert", "-O", "compress", "-o", o.novo("a.pdf"), alvo, sai=o.novo("a.pdf")), "mutool")]
            return [("mupdf-pandoc", "o MuPDF e o Pandoc", lambda o: o.pandoc(o.com_texto(alvo, d != "txt"), d, "html"), "mutool", "pandoc")]
        if midia in ("pdf", "paginas"):
            programa = {"djvu": "ddjvu", "djv": "ddjvu", "ps": "gs", "eps": "gs", "ai": "gs"}.get(ext, "mutool")
            if d == "pdf":
                return [(programa, "o " + {"ddjvu": "DjVuLibre", "gs": "Ghostscript"}.get(programa, "MuPDF"), lambda o: o.em_pdf(alvo, ext), programa)]
            if d == "png":
                return [("mupdf", "o MuPDF", lambda o: o.paginas(o.em_pdf(alvo, ext)), "mutool", programa)]
            texto = ("mupdf-pandoc", "o MuPDF e o Pandoc", lambda o: o.pandoc(o.com_texto(o.em_pdf(alvo, ext), d != "txt"), d, "html"), "mutool", "pandoc", programa)
            foto = ("ocr", "o Tesseract, que lê as páginas como fotos", lambda o: o.escrito(o.paginas(o.em_pdf(alvo, ext), 250), d), "tesseract", "mutool", programa)
            return [texto, foto]
        if midia == "planilha":
            entrada = self.de_tabela(alvo) if ext in ("csv", "tsv", "tab") else None
            return [("office", office, lambda o: o.office(alvo, CSV if d == "csv" else d, entrada), "soffice")]
        if midia in ("slides", "desenho"):
            pelo_office = ("office", office, lambda o: o.paginas(o.office(alvo, "pdf")[0]) if d == "png" else o.office(alvo, d), "soffice", *(["mutool"] if d == "png" else []))
            rsvg = ("rsvg", "o librsvg", lambda o: o.rodar("rsvg-convert", "-f", d, "-o", o.novo("a." + d), alvo, sai=o.novo("a." + d)), "rsvg-convert")
            return [rsvg, pelo_office] if ext in ("svg", "svgz") and d in ("png", "pdf") else [pelo_office]
        if midia == "fonte":
            return [("fonte", "o fontTools", lambda o: o.rodar("fonte", alvo, o.novo("a." + d), sai=o.novo("a." + d)), "fonte")]
        if midia == "modelo3d":
            return [("assimp", "o Assimp", lambda o: self.modelo(o, alvo, d), "assimp")]
        if midia == "banco":
            access = ext in ("mdb", "accdb") or self.ident["nome"].startswith("Banco do Access")
            return [("mdbtools", "o MDB Tools", lambda o: self.do_access(o, alvo, d), "mdb-export")] if access else [("sqlite", "o próprio motor", lambda o: self.do_sqlite(o, alvo, d))]
        if midia == "legendas":
            return [("legenda", "o ffmpeg", lambda o: self.trocar_legenda(o, alvo, ext, d), "ffmpeg")]
        if midia == "musica":
            return [("musica", "o FluidSynth" if self.ident["nome"] == "Música MIDI" else "o OpenMPT", lambda o: self.tocar(o, alvo, d),
                     "fluidsynth" if self.ident["nome"] == "Música MIDI" else "openmpt123", "ffmpeg")]
        if midia == "imagem" and d == "pdf":
            return [("mupdf", "o MuPDF", lambda o: o.rodar("mutool", "convert", "-O", "compress", "-o", o.novo("a.pdf"), self.em_png(o, alvo), sai=o.novo("a.pdf")), "mutool", "ffmpeg")]
        if midia == "imagem" and d in ("txt", "docx"):
            return [("ocr", "o Tesseract, que lê o que está escrito", lambda o: o.escrito([self.em_png(o, alvo)], d), "tesseract", "ffmpeg")]
        return []

    # ── cada mídia, no que ela tem de seu ──

    @staticmethod
    def em_png(o, alvo):
        dest = o.novo("imagem.png")
        try:
            return o.rodar("ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", alvo, "-frames:v", "1", dest, sai=dest)
        except Falha:
            if not achar("magick"):
                raise
            return o.rodar("magick", alvo + "[0]", "-auto-orient", dest, sai=dest)

    @staticmethod
    def em_cbz(o, alvo):
        """As páginas de um quadrinho em .rar ou .7z, na ordem, num .cbz."""
        if zipfile.is_zipfile(alvo):
            return alvo
        o.rodar("extrair", alvo, o.novo("quadrinhos"))
        dest = o.novo("quadrinhos.cbz")
        with zipfile.ZipFile(dest, "w") as z:
            for i, c in enumerate(sorted(os.path.join(r, a) for r, _, fs in os.walk(o.novo("quadrinhos")) for a in fs if a.lower().endswith(IMAGENS))):
                z.write(c, f"{i:04d}{os.path.splitext(c)[1].lower()}")
        return dest

    @staticmethod
    def de_tabela(alvo):
        """Como o LibreOffice tem de ler este CSV: o separador e a codificação dele."""
        with open(alvo, "rb") as f:
            b = f.read(1 << 16)
        try:
            b[:len(b) - 4 if len(b) == 1 << 16 else None].decode("utf-8")
            codigo = 76
        except UnicodeDecodeError:
            codigo = 65535 if b[:2] in (b"\xff\xfe", b"\xfe\xff") else 1
        return f"Text - txt - csv (StarCalc):{ord(separador(b.decode('utf-16' if codigo == 65535 else 'latin-1', 'replace')))},34,{codigo},1"

    @staticmethod
    def modelo(o, alvo, d):
        saida = o.novo("modelo")
        os.makedirs(saida)
        o.rodar("assimp", "export", alvo, os.path.join(saida, f"{nome_arquivo(o.nome)}.{d}"), "-f" + ASSIMP[d], sai=os.path.join(saida, f"{nome_arquivo(o.nome)}.{d}"))
        return [os.path.join(saida, n) for n in sorted(os.listdir(saida))]  # o OBJ leva o .mtl junto

    @staticmethod
    def do_sqlite(o, alvo, d):
        con = sqlite3.connect(f"file:{urllib.parse.quote(alvo)}?mode=ro&immutable=1", uri=True)
        con.text_factory = lambda b: b.decode("utf-8", "replace")
        try:
            if d == "sql":
                with open(o.novo("a.sql"), "w", encoding="utf-8") as f:
                    f.writelines(x + "\n" for x in con.iterdump())
                return o.novo("a.sql")
            nomes = [n for n, in con.execute("select name from sqlite_master where type = 'table' and name not like 'sqlite_%' order by name")]
            if not nomes:
                raise Falha("o banco não tem nenhuma tabela")
            tudo, feitos = {}, []
            for n in nomes:
                c = con.execute('select * from "{}"'.format(n.replace('"', '""')))
                colunas = [x[0] for x in c.description]
                linhas = ([x.hex() if isinstance(x, bytes) else x for x in linha] for linha in c)
                if d == "json":
                    tudo[n] = [dict(zip(colunas, linha, strict=True)) for linha in linhas]
                    continue
                feitos.append(seguro(o.pasta, nome_arquivo(n) + ".csv"))
                with open(feitos[-1], "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(colunas)
                    w.writerows(linhas)
            if d == "json":
                with open(o.novo("a.json"), "w", encoding="utf-8") as f:
                    json.dump(tudo, f, ensure_ascii=False, indent=1)
                return o.novo("a.json")
            return feitos
        except sqlite3.Error as e:
            raise Falha(f"o banco não abriu: {e}") from e
        finally:
            con.close()

    @staticmethod
    def do_access(o, alvo, d):
        def saida(*argv):
            r = subprocess.run([achar(argv[0]), *argv[1:]], capture_output=True, stdin=subprocess.DEVNULL, timeout=1800)
            if r.returncode:
                raise Falha(f"o {argv[0]} não conseguiu: {r.stderr.decode(errors='replace').strip()[:160]}")
            return r.stdout
        nomes = saida("mdb-tables", "-1", alvo).decode("utf-8", "replace").split("\n")
        nomes = [n for n in nomes if n.strip()]
        if not nomes:
            raise Falha("o banco não tem nenhuma tabela")
        if d == "sql":
            with open(o.novo("a.sql"), "wb") as f:
                f.write(saida("mdb-schema", alvo, "sqlite"))
                for n in nomes:
                    f.write(saida("mdb-export", "-I", "sqlite", alvo, n))
            return o.novo("a.sql")
        tabelas, feitos = {n: saida("mdb-export", alvo, n) for n in nomes}, []
        if d == "json":
            with open(o.novo("a.json"), "w", encoding="utf-8") as f:
                json.dump({n: list(csv.DictReader(b.decode("utf-8", "replace").splitlines())) for n, b in tabelas.items()}, f, ensure_ascii=False, indent=1)
            return o.novo("a.json")
        for n, b in tabelas.items():
            feitos.append(seguro(o.pasta, nome_arquivo(n) + ".csv"))
            with open(feitos[-1], "wb") as f:
                f.write(b)
        return feitos

    @staticmethod
    def trocar_legenda(o, alvo, ext, d):
        de, para = o.novo("de." + ext), o.novo("a." + (d if d != "txt" else "srt"))
        with open(de, "w", encoding="utf-8") as f:
            f.write(ler_texto_de(alvo))
        o.rodar("ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", de, "-c:s", FFMPEG_LEGENDA.get(d, "srt"), para, sai=para)
        if d != "txt":
            return para
        falas = [re.sub(r"<[^>]+>|\{\\[^}]*\}", "", " ".join(b.split("\n")[2:])).strip() for b in ler_texto_de(para).strip().split("\n\n")]
        with open(o.novo("a.txt"), "w", encoding="utf-8") as f:
            f.writelines(x + "\n" for x in falas if x)
        return o.novo("a.txt")

    def tocar(self, o, alvo, d):
        wav, dest = o.novo("tocada.wav"), o.novo("a." + d)
        if self.ident["nome"] == "Música MIDI":
            o.rodar("fluidsynth", "-ni", "-F", wav, "-r", "44100", os.environ.get("MOTOR_SONS") or SONS, alvo, sai=wav)
        else:  # ele grava ao lado do original
            shutil.copy(alvo, o.novo("tocada"))
            o.rodar("openmpt123", "--render", "--output-type", "wav", "--force", o.novo("tocada"), sai=wav)
        return wav if d == "wav" else o.rodar("ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", wav, *MIDIA[d][1], dest, sai=dest)
