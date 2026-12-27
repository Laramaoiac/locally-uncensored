"""O núcleo do motor: ferramentas da bancada, etapas, decisões e relatório."""

import json
import lzma
import math
import os
import pickle
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import zipfile
import zlib

import apk
import formatos
import idioma
import jogos
import plano
import provas
from diario import Diario
from esforco import Esforco, Vigia, ram_livre_mb
from formatos import seguro

try:
    import cerebro
except ImportError:  # sem o cérebro o motor segue na ordem fixa
    cerebro = None

PROTOCOLO = 3
ENV_SH = "/opt/workbench/scripts/env.sh"
HERMES_DEC = os.environ.get("MOTOR_HERMES_DEC", "/opt/workbench/hermes-dec")
DUMPER7 = os.environ.get("MOTOR_DUMPER7", "/opt/bench/dumper7")
BANCADA = "Baixar bancada completa"
COMPLEMENTOS = "Baixar complementos"
QUEDAS = 3  # um comando que derrubou o motor tantas vezes é pulado

# Ferramenta: como achar, o botão que instala e para que serve.
FERRAMENTAS = {
    "apktool": ("apktool", None, "abrir e reempacotar APK"),
    "uber-apk-signer": ("uber-apk-signer", None, "assinar APK"),
    "zipalign": ("@zipalign", BANCADA, "alinhar APK"),
    "aapt2": ("@aapt2", BANCADA, "reempacotar APK (aapt2 ARM64)"),
    "jadx": ("jadx", BANCADA, "código Java/Kotlin"),
    "il2cppdumper": ("il2cppdumper", BANCADA, "dump de jogos Unity IL2CPP"),
    "cpp2il": ("cpp2il", BANCADA, "C# de jogos Unity IL2CPP"),
    "assetripper": ("assetripper", BANCADA, "projeto Unity com cenas e recursos"),
    "ilspycmd": ("ilspycmd", BANCADA, "C# de DLLs .NET e Unity Mono"),
    "undertalemodcli": ("undertalemodcli", BANCADA, "jogos GameMaker"),
    "hermes-dec": ("@hermes-dec", BANCADA, "React Native (Hermes)"),
    "r2": ("r2", BANCADA, "informações de binários"),
    "ghidra": ("analyzeHeadless", BANCADA, "código nativo em C (Ghidra)"),
    "ctfak": ("ctfak", COMPLEMENTOS, "jogos Clickteam Fusion"),
    "ctfak1": ("ctfak1", COMPLEMENTOS, "jogos Clickteam (versão antiga da ferramenta)"),
    "anaconda-decompile": ("anaconda-decompile", COMPLEMENTOS, "jogos Clickteam antigos"),
    "gdre-tools": ("gdre-tools", COMPLEMENTOS, "jogos Godot"),
    "blutter": ("blutter", COMPLEMENTOS, "apps Flutter"),
    "dumper7": ("@dumper7", COMPLEMENTOS, "SDK de jogos Unreal"),
    "ruffle-exporter": ("ruffle-exporter", COMPLEMENTOS, "quadros de SWF em PNG"),
    "ffdec": ("ffdec", COMPLEMENTOS, "ActionScript de SWF"),
    "unrpyc": ("unrpyc", COMPLEMENTOS, "scripts .rpyc do Ren'Py"),
    "pycdc": ("pycdc", COMPLEMENTOS, "código Python de .pyc"),
    "pycdas": ("pycdas", COMPLEMENTOS, "bytecode Python legível"),
    "ljd": ("ljd", COMPLEMENTOS, "código de LuaJIT compilado"),
    "unluac": ("unluac", COMPLEMENTOS, "código de Lua compilada"),
    "hlbc": ("hlbc", COMPLEMENTOS, "classes de jogos em Haxe (HashLink)"),
    "onscripter": ("onscripter", COMPLEMENTOS, "roda visual novels NScripter numa página"),
    "source2viewer": ("source2viewer", COMPLEMENTOS, "pacotes .vpk e recursos do Source 2"),
    "gbrecomp": ("gbrecomp", COMPLEMENTOS, "jogo de Game Boy em C"),
    "vineflower": ("vineflower", COMPLEMENTOS, "código Java, quando o jadx não dá conta"),
    "dirplayer": ("dirplayer", COMPLEMENTOS, "roda filmes do Director/Shockwave numa página"),
    "projectorrays": ("projectorrays", COMPLEMENTOS, "filmes do Director/Shockwave"),
    "msg-tool": ("msg-tool", COMPLEMENTOS, "pacotes e textos de visual novels"),
    "ps2_analyzer": ("ps2_analyzer", COMPLEMENTOS, "funções de um programa de PS2"),
    "ps2_recomp": ("ps2_recomp", COMPLEMENTOS, "programa de PS2 em C++"),
    "innoextract": ("innoextract", COMPLEMENTOS, "instaladores Inno Setup"),
    "unshield": ("unshield", COMPLEMENTOS, "instaladores InstallShield"),
    "wasm-decompile": ("wasm-decompile", COMPLEMENTOS, "WebAssembly legível"),
    "wasm2wat": ("wasm2wat", COMPLEMENTOS, "WebAssembly em texto"),
    "upx": ("upx", COMPLEMENTOS, "programas comprimidos com o UPX"),
    "notas": ("notas", COMPLEMENTOS, "o que já se sabe de cada motor e jogo"),
    "bundletool": ("bundletool", COMPLEMENTOS, "AAB em APK"),
    "juntar-apks": ("juntar-apks", COMPLEMENTOS, "XAPK e APKS num APK só"),
    "zig": ("zig", COMPLEMENTOS, "compilar C e C++ para Linux, Windows, macOS e WebAssembly"),
    "javac": ("javac", BANCADA, "compilar Java"),
    "npm": ("npm", BANCADA, "montar sites (Node.js)"),
    "gradle": ("gradle", None, "montar projetos Android sem o gradlew"),
    "ffmpeg": ("ffmpeg", COMPLEMENTOS, "converter vídeo, som e imagem"),
    "extrair": ("extrair", COMPLEMENTOS, "descompactar com segurança"),
    "wwd2html": ("wwd2html", COMPLEMENTOS, "níveis WAP32 (.WWD)"),
    "smk-extract": ("smk-extract", COMPLEMENTOS, "vídeos Smacker"),
    "repak": ("repak", COMPLEMENTOS, "pacotes .pak do Unreal"),
    "oodle-baixar": ("oodle-baixar", COMPLEMENTOS, "a biblioteca Oodle, da Epic"),
    "uexportar": ("uexportar", COMPLEMENTOS, "modelos, texturas e sons da Unreal 4 e 5"),
    "retoc": ("retoc", COMPLEMENTOS, "pacotes .utoc/.ucas da Unreal 5"),
    "kismet-analyzer": ("kismet-analyzer", COMPLEMENTOS, "a lógica dos blueprints da Unreal"),
    "marauder": ("marauder", COMPLEMENTOS, "o mapa das classes (.usmap) de um jogo da Unreal"),
    "uesave": ("uesave", COMPLEMENTOS, "jogos salvos da Unreal em texto, e de volta"),
    "unreal-motor": ("@unreal-motor", None, "motor da Unreal"),
    "umodel": ("umodel", COMPLEMENTOS, "modelos e texturas do Unreal (até o 4.27)"),
    "nxextractor": ("nxextractor", COMPLEMENTOS, "jogos de Switch, com as chaves do seu console"),
    "repkg": ("repkg", COMPLEMENTOS, "papéis de parede do Wallpaper Engine"),
    "vgmstream-cli": ("vgmstream-cli", COMPLEMENTOS, "sons nos formatos próprios de jogos"),
    "binwalk": ("binwalk", COMPLEMENTOS, "firmware, imagens de disco e arquivos escondidos"),
    "carutil": ("carutil", COMPLEMENTOS, "imagens dos apps da Apple"),
    "ipa-parser": ("ipa-parser", COMPLEMENTOS, "ficha e ícones de apps de iPhone"),
    "pbdump": ("pbdump", COMPLEMENTOS, "jogos Clickteam de iPhone"),
    "kaitai": ("kaitai", COMPLEMENTOS, "a estrutura de 185 formatos de arquivo"),
    "imhex": ("imhex", COMPLEMENTOS, "os campos do arquivo pelos padrões do ImHex"),
    "mediainfo": ("mediainfo", COMPLEMENTOS, "ficha técnica de vídeo e som"),
    "legendar": ("legendar", COMPLEMENTOS, "ouvir as falas e legendar em português"),
    "traduzir": ("traduzir", COMPLEMENTOS, "traduzir textos entre 101 línguas, sem internet"),
    "clonar": ("clonar", COMPLEMENTOS, "copiar sites, repositórios e bibliotecas pelo endereço"),
    "soffice": ("soffice", COMPLEMENTOS, "documentos, planilhas e apresentações (LibreOffice)"),
    "pandoc": ("pandoc", COMPLEMENTOS, "documentos em Markdown, LaTeX, EPUB e outros"),
    "mutool": ("mutool", COMPLEMENTOS, "PDF, XPS e livros digitais (MuPDF)"),
    "ddjvu": ("ddjvu", COMPLEMENTOS, "livros DjVu"),
    "gs": ("gs", COMPLEMENTOS, "PostScript e EPS (Ghostscript)"),
    "tesseract": ("tesseract", COMPLEMENTOS, "ler o texto de fotos e de páginas digitalizadas"),
    "rsvg-convert": ("rsvg-convert", COMPLEMENTOS, "desenhos SVG"),
    "magick": ("magick", COMPLEMENTOS, "fotos RAW e outras imagens (ImageMagick)"),
    "fonte": ("fonte", COMPLEMENTOS, "fontes de letra"),
    "unity-textos": ("unity-textos", COMPLEMENTOS, "ler e trocar os textos dos jogos Unity"),
    "letras": ("letras", COMPLEMENTOS, "completar a letra do jogo com o que outra língua usa"),
    "assimp": ("assimp", COMPLEMENTOS, "modelos 3D"),
    "mdb-export": ("mdb-export", COMPLEMENTOS, "bancos do Access"),
    "fluidsynth": ("fluidsynth", COMPLEMENTOS, "músicas MIDI"),
    "openmpt123": ("openmpt123", COMPLEMENTOS, "músicas de tracker (MOD, XM, S3M, IT)"),
}

# O que se pode pedir: um destino, e o arquivo final dele em pronto/.
DESTINOS = {
    "apk": ("APK para instalar", "um arquivo .apk assinado"),
    "clone": ("Clone do aplicativo", "instala ao lado do original, com nome e dados próprios"),
    "dumper7": ("APK com o Dumper-7", "o mesmo jogo, que grava o SDK dele ao abrir"),
    "codigo": ("Código-fonte", "um .zip com o código legível"),
    "recursos": ("Imagens, sons e textos", "um .zip com os recursos"),
    "projeto": ("Projeto editável", "um .zip que abre no editor do motor"),
    "aovivo": ("APK do site ao vivo", "abre o site de verdade, com login e tudo; sem internet, mostra a cópia"),
    "web": ("Página web", "um .zip que abre no navegador"),
    "linux": ("Programa para Linux", "um .zip para PC e para ARM64"),
    "windows": ("Programa para Windows", "um .exe de 64 bits"),
    "macos": ("Programa para macOS", "um .zip para Mac Apple e Intel"),
    "ios": ("Projeto para iPhone", "um .zip que abre no Xcode"),
    "wasm": ("WebAssembly", "um módulo .wasm"),
    "jar": ("Programa Java", "um arquivo .jar"),
    "mp4": ("Vídeo MP4", "um arquivo .mp4"), "webm": ("Vídeo WebM", "um arquivo .webm"),
    "mp3": ("Som MP3", "um arquivo .mp3"), "ogg": ("Som OGG", "um arquivo .ogg"), "wav": ("Som WAV", "um arquivo .wav"), "m4a": ("Som M4A", "um arquivo .m4a"),
    "flac": ("Som FLAC", "um .flac, sem perder qualidade"), "gif": ("GIF animado", "um arquivo .gif"), "webp": ("Imagem WebP", "um .webp, mais leve"),
    "png": ("Imagem PNG", "um arquivo .png"), "jpg": ("Imagem JPEG", "um arquivo .jpg"),
    "pdf": ("Documento PDF", "um arquivo .pdf"), "docx": ("Documento do Word", "um .docx que se edita"), "epub": ("Livro EPUB", "um arquivo .epub"),
    "txt": ("Texto puro", "um arquivo .txt"), "html": ("Página HTML", "um .html só, com as imagens dentro"), "md": ("Texto Markdown", "um arquivo .md"),
    "xlsx": ("Planilha do Excel", "um arquivo .xlsx"), "csv": ("Tabelas CSV", "um .csv para cada tabela"), "pptx": ("Apresentação do PowerPoint", "um arquivo .pptx"),
    "svg": ("Desenho SVG", "um arquivo .svg"), "sql": ("Banco em SQL", "os comandos que refazem o banco"), "json": ("Dados JSON", "um arquivo .json"),
    "glb": ("Modelo 3D GLB", "um .glb, que os motores de jogo abrem"), "obj": ("Modelo 3D OBJ", "o modelo e os materiais dele"),
    "stl": ("Modelo para impressora 3D", "um arquivo .stl"), "fbx": ("Modelo 3D FBX", "um arquivo .fbx"),
    "ttf": ("Fonte TrueType", "um .ttf, que tudo abre"), "woff2": ("Fonte para sites", "um arquivo .woff2"),
    "srt": ("Legenda SRT", "um arquivo .srt"), "vtt": ("Legenda para sites", "um arquivo .vtt"), "ass": ("Legenda ASS", "um .ass, com cores e posições"),
    "traduz": ("Traduzir para o {lingua}", "o mesmo arquivo, com os textos em {lingua}"),
    "legenda": ("Legendas em {lingua}", "as falas ouvidas aqui mesmo, traduzidas e no tempo certo, em .srt"),
    "limpa": ("Refazer do zero", "a ficha do original e um projeto novo que já abre, sem abrir o código dele"),
}


def pasta_do_aparelho():
    """Onde ficam as coisas que têm de sobreviver a uma reinstalação do Linux local."""
    base = "/workspace" if os.path.isdir("/workspace") and os.access("/workspace", os.W_OK) else os.path.expanduser("~")
    return os.path.join(base, ".trecompi")


def chave():
    """A chave que assina os APKs, criada uma vez neste aparelho."""
    return apk.Chave.do_aparelho(os.environ.get("MOTOR_CHAVE") or os.path.join(pasta_do_aparelho(), "chave-apk.json"))


def lingua_da_mesa():
    """A língua em que a mesa entrega: a do `motor lingua`, ou o português do Brasil."""
    c = os.environ.get("MOTOR_LINGUA")
    if not c:
        try:
            with open(os.path.join(pasta_do_aparelho(), "lingua"), encoding="utf-8") as f:
                c = f.read(80)
        except (OSError, UnicodeDecodeError):
            c = ""
    return idioma.achar(c) or idioma.PADRAO


def nome_destino(d, lingua=None):
    return DESTINOS[d][0].format(lingua=idioma.nome(lingua or lingua_da_mesa())) if d in DESTINOS else f"Módulo {d.split(':')[1]}"


def descricao_destino(d, lingua=None):
    return DESTINOS[d][1].format(lingua=idioma.nome(lingua or lingua_da_mesa()))


JA_COMPRIMIDO = apk.SEM_COMPRESSAO + (".webp", ".zip", ".apk", ".jar", ".gz", ".xz", ".7z", ".obb", ".unity3d", ".bundle", ".webm")


class Falha(Exception):
    pass


class Pulada(Exception):
    pass


# ─── utilidades ─────────────────────────────────────────────────────────────


def carregar_env():
    """Aplica o env.sh da bancada (PATH, JAVA_HOME, APKTOOL_JAR...)."""
    if os.environ.get("MOTOR_SEM_ENV") or not os.path.isfile(ENV_SH):
        return
    try:
        r = subprocess.run(["bash", "-c", f"set +u; . {ENV_SH} >/dev/null 2>&1; env -0"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return
    for item in r.stdout.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep and k:
            os.environ[k.decode(errors="replace")] = v.decode(errors="replace")


def achar(nome):
    espec = FERRAMENTAS.get(nome, (nome, None, ""))[0]
    if espec == "@hermes-dec":
        p = os.path.join(HERMES_DEC, "hbc-decompiler")
        return p if os.path.isfile(p) else None
    if espec == "@dumper7":
        p = os.path.join(DUMPER7, "android-arm64", "libDumper-7.so")
        return p if os.path.isfile(p) else None
    if espec == "@unreal-motor":
        # Só vale com o motor já instalado (portes/unreal_motor.py).
        casa = os.environ.get("MOTOR_UNREAL") or "/opt/unreal"
        return shutil.which("unreal-motor") if os.path.isfile(os.path.join(casa, ".trecompi-pronto")) else None
    if espec in ("@aapt2", "@zipalign"):
        return shutil.which(espec[1:]) or do_sdk(espec[1:])
    return shutil.which(espec)


def _modelo_aqui(*nomes):
    """Algum destes modelos já foi baixado? (portes/legendas/modelos.py)"""
    p = os.environ.get("LEGENDAR_MODELOS") or ("/workspace/.modelos" if os.path.isdir("/workspace") else os.path.expanduser("~/.cache/trecompi-modelos"))
    return any(os.path.isfile(os.path.join(p, m, "conferido.json")) for m in nomes)


def voz_aqui():
    """O que ouve as falas já está no aparelho?"""
    return _modelo_aqui("leve", "forte")


def tradutor_aqui():
    return _modelo_aqui("tradutor", "ingles", "linguas-leve")


def do_sdk(nome):
    """NOME nas build-tools mais novas do SDK."""
    bt = os.path.join(os.environ.get("ANDROID_HOME") or "/opt/android-sdk", "build-tools")
    try:
        versoes = sorted(os.listdir(bt), key=chave_versao, reverse=True)
    except OSError:
        return None
    return next((p for v in versoes if os.access(p := os.path.join(bt, v, nome), os.X_OK)), None)


def chave_versao(v):
    return [int(p) if p.isdigit() else -1 for p in v.replace("-", ".").split(".")]


def dica_ferramenta(nome):
    if nome == "unreal-motor":
        return "falta o motor da Unreal: no terminal, unreal-motor instalar ARQUIVO.zip (o do Linux, de unrealengine.com/linux)"
    botao = FERRAMENTAS.get(nome, (None, None, ""))[1]
    if botao:
        return f'falta {nome}: toque em "{botao}" no app'
    return f"falta {nome} no Linux local"


def python3():
    return "/opt/venv/bin/python3" if os.access("/opt/venv/bin/python3", os.X_OK) else sys.executable


def nome_arquivo(nome):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", nome).strip(". ")[:80] or "saida"


def tamanho_legivel(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}".replace(".", ",")
        n /= 1024
    return str(n)


UM_SO = {"arquivos": "arquivo", "textos": "texto", "imagens": "imagem", "sons": "som", "pacotes": "pacote", "recursos": "recurso", "quadros": "quadro", "scripts": "script",
         "passos": "passo", "entradas": "entrada", "APKs": "APK"}


def no_singular(texto):
    """"1 arquivos" vira "1 arquivo"."""
    return re.sub(rf"(?<![\d.,])1 ({'|'.join(UM_SO)})\b", lambda m: "1 " + UM_SO[m[1]], texto)


def pelo(nome):
    """"o binwalk" vira "pelo binwalk"."""
    return "pel" + nome if nome[:2] in ("o ", "a ") else "por " + nome


def duracao(s):
    if s < 60:
        return f"{s:.0f} s"
    if s < 3600:
        return f"{s / 60:.0f} min"
    return f"{s / 3600:.1f} h".replace(".", ",")


def contar_arquivos(pasta, sufixo=None, limite=10**9):
    n = 0
    for _, _, arqs in os.walk(pasta):
        for a in arqs:
            if sufixo is None or a.lower().endswith(sufixo):
                n += 1
                if n >= limite:
                    return n
    return n


def tem_arquivos(pasta, sufixo=None):
    return os.path.isdir(pasta) and contar_arquivos(pasta, sufixo, 1) > 0


def extrair_zip_seguro(arq, pasta, filtro=None, renomear=None):
    n = 0
    with zipfile.ZipFile(arq) as z:
        for info in z.infolist():
            if info.is_dir() or (filtro and not filtro(info.filename)):
                continue
            nome = renomear(info.filename) if renomear else info.filename
            if not nome:
                continue
            dest = seguro(pasta, nome)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            n += 1
    return n


def extrair_tar_seguro(arq, pasta):
    n = 0
    with tarfile.open(arq) as t:
        for m in t:
            if not m.isfile():
                continue
            dest = seguro(pasta, m.name)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with t.extractfile(m) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            n += 1
    return n


def logito(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def sigmoide(z):
    return 1 / (1 + math.exp(-max(-60.0, min(60.0, z))))


def marca(alvo):
    """O que muda quando alguém mexe no arquivo original."""
    try:
        s = os.stat(alvo)
        return [s.st_size, s.st_mtime_ns]
    except OSError:
        return None


def porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ler_cabeca(caminho, n=0x8010):
    with open(caminho, "rb") as f:
        return f.read(n)


def ler_texto(caminho, fim=400000):
    """O fim de um log."""
    try:
        with open(caminho, "rb") as f:
            f.seek(max(0, os.path.getsize(caminho) - fim))
            return f.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return ""


# Erros que uma etapa do próprio motor pode dar sem ser defeito dele.
ESPERADOS = (Falha, formatos.Erro, apk.ErroApk, jogos.NaoDa, OSError, ValueError, KeyError, IndexError, EOFError, struct.error,
             zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, zlib.error, pickle.UnpicklingError, urllib.error.URLError,
             RuntimeError, NotImplementedError, subprocess.SubprocessError, UnicodeError)


# ─── etapas e rotas ─────────────────────────────────────────────────────────


class Etapa:
    def __init__(self, n, ident, titulo, principal):
        self.n, self.id, self.titulo, self.principal = n, ident, titulo, principal
        self.estado, self.resumo, self.segundos, self.saida, self.log, self.rc = None, "", 0.0, None, None, None
        self.travou = self.aproveitada = False

    def json(self):
        return {"n": self.n, "id": self.id, "titulo": self.titulo, "estado": self.estado, "resumo": self.resumo,
                "segundos": round(self.segundos, 1), "saida": self.saida, "log": self.log, "principal": self.principal,
                "aproveitada": self.aproveitada}

    @classmethod
    def de(cls, d):
        e = cls(d["n"], d["id"], d["titulo"], d.get("principal", False))
        e.estado, e.resumo, e.segundos, e.saida, e.log = d["estado"], d["resumo"], d["segundos"], d.get("saida"), d.get("log")
        return e


class Rota:
    """Um jeito de fazer uma coisa. CAUSAS diz que defeitos ela contorna ({causa: quanto});
    OPINIAO é a chance de partida (0 = metade; 2 = provável; -2 = só se precisar). ULTIMO marca um
    resultado pior, que quase sempre dá certo: por mais que acerte, não passa na frente dos outros."""

    def __init__(self, ident, nome, fazer, opiniao=0.0, causas=None, serve=True, ultimo=False, menos=0):
        self.id, self.nome, self.fazer, self.opiniao = ident, nome, fazer, opiniao
        self.causas, self.serve, self.ultimo = causas or {}, serve, ultimo
        self.menos = menos  # níveis de esforço a menos

    def com_menos(self, esforco):
        """A mesma rota com um nível a menos do que ela já tinha."""
        def fazer():
            with esforco.menos():
                return self.fazer()
        ident, nome = (self.id, self.nome) if self.menos else (self.id + "-menos", self.nome + ", com menos esforço")
        return Rota(ident, nome, fazer, 0, {"memoria": 1, "tempo": 1}, menos=self.menos + 1)


class Nucleo:
    REVISAO = 0
    MOTORES = {}
    pedido = False  # o destino foi escolhido por quem usa, e não pelo motor
    sem_codigo = False  # o APK de origem só tem recursos
    vazio = False  # o trabalho foi feito inteiro, e o arquivo não tinha o que se pediu
    nome = None  # o dos arquivos prontos, se não for o do original
    falando = None  # a língua para que os textos já foram traduzidos

    def __init__(self, alvo, saida, completo=False, reempacotar=True, eventos=False, destino=None, memoria=None, esforco=None, diario=None):
        self.alvo, self.saida, self.completo, self.reemp, self.eventos = alvo, saida, completo, reempacotar, eventos
        self.destino = destino
        self.esforco, self.diario = Esforco(esforco), diario or Diario(saida)
        self.fios = self.esforco.fios
        self.tela = threading.RLock()  # o vigia de um comando também escreve
        self.em_rota = 0
        self.etapas, self.proximos, self.manuais, self.trancados = [], [], 0, []
        self.decisoes, self.rende, self.finais, self.alvos, self.nomes, self.refazer = [], {}, {}, {}, {}, None
        self.plano, self.origem = None, None
        self.marca = marca(alvo)
        self.filho = None
        self.ident = None
        self.pouca_ram = ram_livre_mb() < 2500
        self.inicio = time.time()
        self.cerebro = cerebro.Cerebro(memoria=memoria) if cerebro and not os.environ.get("MOTOR_SEM_CEREBRO") else None
        self.digital = None
        os.makedirs(os.path.join(saida, "logs"), exist_ok=True)

    # ── saída para a tela e para o app ──

    def evento(self, ev, **campos):
        if self.eventos:
            self.dizer("MOTOR " + json.dumps({"ev": ev, **campos}, ensure_ascii=False))

    def dizer(self, texto):
        with self.tela:
            sys.stdout.write(texto + "\n")
            sys.stdout.flush()

    def dir(self, rel):
        p = os.path.join(self.saida, rel)
        os.makedirs(p, exist_ok=True)
        return p

    def rel(self, p):
        return os.path.relpath(p, self.saida)

    def soltar(self, nome):
        """Uma pasta de trabalho nova; some no fim."""
        i, base = 1, os.path.join(self.saida, ".trabalho")
        while os.path.exists(os.path.join(base, f"{nome}-{i}")):
            i += 1
        p = os.path.join(base, f"{nome}-{i}")
        os.makedirs(p)
        return p

    def proximo(self, texto, manual=False):
        if texto not in [t for t, _ in self.proximos]:
            self.proximos.append((texto, manual))
            if manual:
                self.manuais += 1

    def manual(self, texto):
        self.proximo(texto, manual=True)

    def trancado(self, texto):
        """Um pacote do jogo que não abriu: vale também para quem só queria os sons dele."""
        self.trancados.append(texto)
        self.manual(texto)

    # ── o que foi pedido e o que saiu ──

    def quer(self, *destinos):
        return self.destino is None or self.destino in destinos

    def saiu(self, destino, caminho, alvo=None, nome=None):
        """CAMINHO já é o arquivo final de DESTINO: não precisa de zip. ALVO é o processador, se for um programa; NOME, o que ele é, se não for só o destino."""
        lista = self.finais.setdefault(destino, [])
        if caminho not in lista:
            lista.append(caminho)
        if alvo:
            self.alvos[caminho] = alvo
        if nome:
            self.nomes[caminho] = nome

    def rendeu(self, destino, *caminhos):
        """Estes caminhos (da saída) fazem parte do que se pede com DESTINO."""
        lista = self.rende.setdefault(destino, [])
        for c in caminhos:
            c = os.path.join(self.saida, c)
            if c not in lista:
                lista.append(c)

    # ── etapas ──

    def abrir(self, ident, titulo, principal):
        self.esforco.antes_da_etapa(self.avisar_calor)
        e = Etapa(len(self.etapas) + 1, ident, titulo, principal)
        e.log = f"logs/{e.n:02d}-{ident}.log"
        if os.path.exists(os.path.join(self.saida, e.log)):  # de uma recompilação anterior
            os.remove(os.path.join(self.saida, e.log))
        self.etapas.append(e)
        self.evento("etapa", n=e.n, id=ident, titulo=titulo)
        self.dizer(f"\n[{e.n}] {titulo}")
        return e

    def fechar(self, e, estado, resumo, t0=None, saida=None):
        e.estado, e.resumo = estado, resumo = estado, no_singular(resumo)
        if t0 is not None:
            e.segundos = time.time() - t0
        if saida:
            e.saida = self.rel(saida) if os.path.isabs(saida) else saida
        if e.log and not os.path.exists(os.path.join(self.saida, e.log)):
            e.log = None
        self.evento("etapa_fim", n=e.n, id=e.id, estado=estado, resumo=resumo, segundos=round(e.segundos, 1), saida=e.saida)
        if t0 is not None:
            self.dizer(f"    {estado}: {resumo} ({duracao(e.segundos)})")
        return estado in ("ok", "aviso")

    def faltando(self, precisa):
        return [p for p in precisa if not achar(p)]

    def externa(self, ident, titulo, argv, *, precisa=(), saida=None, sucesso=None, cwd=None, principal=True,
                dica_falha=None, resumo_ok=None, aceita_rc=False, ambiente=None, rede=None):
        """Roda um comando da bancada; o log vai para logs/NN-ident.log. REDE diz o que ele baixa da internet."""
        e = self.abrir(ident, titulo, principal)
        t0 = time.time()
        falta = self.faltando(precisa)
        if falta:
            return self.fechar(e, "pulada", "; ".join(dica_ferramenta(f) for f in falta), t0)
        if rede and formatos.sem_rede():
            self.manual(f"Daqui em diante precisa de internet: {rede}.")
            return self.fechar(e, "pulada", f"{rede}, e este trabalho é sem internet", t0)
        if saida:
            os.makedirs(saida, exist_ok=True)
        e.rc = rc = self.executar(e, argv, cwd or saida or self.saida, ambiente, bool(rede))
        ok = bool(sucesso() if sucesso else rc == 0)
        self.diario.veredito(ok)
        if ok:
            resumo = resumo_ok() if resumo_ok else "pronto"
            if rc != 0 and not aceita_rc:
                return self.fechar(e, "aviso", f"{resumo}; o comando saiu com {rc} (veja o log)", t0, saida)
            return self.fechar(e, "ok", resumo, t0, saida)
        causa = self.causa(e)
        resumo = f"não deu: {causa} (saída {rc}); veja {e.log}" if causa else f"falhou (saída {rc}); veja {e.log}"
        dica = dica_falha() if callable(dica_falha) else dica_falha
        if dica:
            resumo += ". " + dica
        self.fechar(e, "falhou", resumo, t0, saida)
        if self.em_rota or not self.nao_coube(e):  # quem escolheu a rota escolhe a próxima
            return False
        self.decidir("repetir", f"{'Travou' if e.travou else 'Não coube na memória'}: tento de novo com menos esforço.")
        with self.esforco.menos():
            ok = self.externa(ident + "-menos", titulo, argv, precisa=precisa, saida=saida, sucesso=sucesso, cwd=cwd, principal=principal,
                              dica_falha=dica_falha, resumo_ok=resumo_ok, aceita_rc=aceita_rc, ambiente=ambiente, rede=rede)
        self.resolvida([e], ok)
        return ok

    def nao_coube(self, e, menos=0):
        """A etapa morreu de um jeito que gastar menos pode resolver, e ainda há de onde tirar?"""
        if int(self.esforco.id[1]) <= menos or e.rc is None:
            return False
        d = self.diagnosticar(e)
        return e.travou or e.rc in (137, -9) or bool(d and d[0][0] == "memoria" and d[0][1] >= 0.45)

    def resolvida(self, falhas, ok):
        """As FALHAS foram contornadas pela última etapa: viram aviso."""
        for e in falhas if ok else ():
            if e.estado in ("falhou", "pulada"):
                e.principal = False
                if e.estado == "falhou":
                    self.fechar(e, "aviso", f"{e.resumo.split('; veja')[0]}; resolvido na etapa {self.etapas[-1].n}", saida=e.saida)

    def interna(self, ident, titulo, func, *, saida=None, principal=False, precisa=(), com_log=False):
        """Uma etapa feita pelo próprio motor; func() (ou func(log)) devolve o resumo."""
        e = self.abrir(ident, titulo, principal)
        t0 = time.time()
        falta = self.faltando(precisa)
        if falta:
            return self.fechar(e, "pulada", "; ".join(dica_ferramenta(f) for f in falta), t0)
        try:
            resumo = func(os.path.join(self.saida, e.log)) if com_log else func()
            return self.fechar(e, "ok", resumo or "pronto", t0, saida)
        except (Pulada, jogos.SemModelo) as x:
            return self.fechar(e, "pulada", str(x), t0)
        except ESPERADOS as x:
            texto = str(x) or x.__class__.__name__
            with open(os.path.join(self.saida, e.log), "a") as f:
                f.write(f"{x.__class__.__name__}: {texto}\n")
            return self.fechar(e, "falhou", texto, t0, saida)

    def avisar_calor(self, texto):
        self.decidir("calor", texto)

    def uma_vez(self, e, chave, func):
        """O código de saída de FUNC; se ela já tinha terminado quando o trabalho foi interrompido, não roda de novo."""
        rc = self.diario.repetir(chave)
        if rc is None:
            quedas = self.diario.quedas
            if quedas:
                self.decidir("retomada", "Da outra vez o trabalho caiu neste ponto" + (f" {quedas} vezes: pulo esta parte." if quedas >= QUEDAS else
                                                                                       ": agora com menos esforço."))
            self.diario.comecar(chave)
            if quedas < QUEDAS:
                with self.esforco.menos(quedas):
                    rc = func()
            else:
                rc = 137
                with open(os.path.join(self.saida, e.log), "a") as f:
                    f.write(f"não rodei de novo: o trabalho caiu {quedas} vezes neste ponto\n")
            self.diario.terminar(rc)
        else:
            e.aproveitada = True
            self.dizer("    já estava feito")
        return rc

    def executar(self, e, argv, cwd, ambiente=None, rede=False):
        """Roda ARGV na pasta CWD; o que for função em ARGV e AMBIENTE é calculado na hora, com o esforço da vez."""
        def valor(a):
            return str(a() if callable(a) else a)
        argv, ambiente = [achar(argv[0]) or argv[0], *argv[1:]], ambiente or {}
        os.makedirs(cwd, exist_ok=True)
        return self.uma_vez(e, self.diario.chave([valor(a) for a in argv], cwd, {k: valor(v) for k, v in ambiente.items()}), lambda: self.comando(
            e, [valor(a) for a in argv], cwd, {k: valor(v) for k, v in ambiente.items()}, rede))

    def comando(self, e, argv, cwd, ambiente, rede):
        with open(os.path.join(self.saida, e.log), "ab") as f:
            f.write(("$ " + " ".join(argv) + "\n").encode())
            f.flush()
            try:
                p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     cwd=cwd, start_new_session=True, env={**os.environ, **ambiente})
            except OSError as x:
                f.write(f"não deu para rodar: {x}\n".encode())
                return 127
            self.filho = p
            vigia = Vigia(p, self.esforco, self.avisar_calor, rede)
            vigia.start()
            ultimo = 0.0
            try:
                for linha in p.stdout:
                    f.write(linha)
                    vigia.linha = agora = time.monotonic()
                    texto = linha.decode(errors="replace").rstrip()
                    # Para a tela, no máximo umas linhas por segundo; o log tem tudo.
                    if texto and agora - ultimo > 0.25:
                        ultimo = agora
                        self.dizer("    | " + texto[:300])
                rc = p.wait()
            finally:
                vigia.fim.set()
                vigia.join()
                self.filho = None
            if vigia.motivo:
                f.write(f"parado pelo motor: {vigia.motivo}\n".encode())
                e.travou, rc = vigia.travou, 124
        return rc

    def disse(self, palavra):
        """As linhas "PALAVRA: …" que o comando da última etapa escreveu, como frases."""
        return [t[0].upper() + t[1:] + "." * (t[-1] not in ".!?") for t in re.findall(rf"^{palavra}: (.+)$", ler_texto(os.path.join(self.saida, self.etapas[-1].log or "")), re.M)]

    def matar_filho(self):
        p = self.filho
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass

    # ── o cérebro ──

    def contexto(self):
        """O que os neurônios sabem da situação."""
        i = self.ident or {}
        x = {f"tipo:{i.get('tipo')}": 1.0}
        if i.get("motor_jogo"):
            x[f"motor:{i['motor_jogo']}"] = 1.0
        if self.pouca_ram:
            x["pouca-ram"] = 1.0
        if os.path.isfile(self.alvo) and os.path.getsize(self.alvo) > 300 << 20:
            x["arquivo-grande"] = 1.0
        return x

    def diagnosticar(self, e):
        """[(causa, chance)] de uma etapa que falhou, pelo log dela."""
        if not self.cerebro or e.estado == "pulada":
            return []
        texto = ler_texto(os.path.join(self.saida, e.log)) if e.log else e.resumo or ""
        return self.cerebro.diagnosticar(texto, e.id, e.rc if e.rc is not None else 1)

    def causa(self, e):
        d = self.diagnosticar(e)
        return cerebro.CAUSAS[d[0][0]] if d and d[0][1] >= 0.45 else ""

    def decidir(self, pergunta, texto, **campos):
        n = len(self.etapas)  # a decisão vem depois desta etapa
        self.decisoes.append({"n": n, "pergunta": pergunta, "texto": texto, **campos})
        self.evento("cerebro", n=n, pergunta=pergunta, texto=texto, **campos)
        self.dizer(f"    [cérebro] {texto}")

    def resolver(self, pergunta, rotas):
        """Tenta as ROTAS, na ordem que o cérebro achar melhor, até uma dar certo. Devolve o id dela, ou None."""
        restam = [r for r in rotas if r.serve]
        x, inicio, diag, vez = self.contexto(), len(self.etapas), [], 0
        lembrada = self.cerebro.lembrar(self.digital, pergunta) if self.cerebro and self.digital else None
        while restam and vez < self.esforco.nivel.caminhos:
            notas = []
            for i, r in enumerate(restam):
                p = self.cerebro.chance(f"{pergunta}:{r.id}", x, r.opiniao) if self.cerebro else None
                z = logito(p) if p is not None else r.opiniao
                cura = sum(q * r.causas.get(c, 0) for c, q in diag) if vez else 0  # o que o médico achou no log
                if r.id == lembrada:
                    z += 4
                elif r.ultimo and cura < 0.5:
                    z -= 100
                notas.append((z + 6 * cura, -i, r))
            z, _, r = max(notas, key=lambda t: t[:2])
            restam.remove(r)
            chance = sigmoide(z + 100 if z < -50 else z)
            if vez:
                c = diag[0] if diag and diag[0][1] >= 0.35 else None
                porque = f"O log diz: {cerebro.CAUSAS[c[0]]} ({c[1] * 100:.0f}%). " if c else ""
                self.decidir(pergunta, f"{porque}Tento de outro jeito: {r.nome}.", escolha=r.id, chance=round(chance, 2),
                             causa=c[0] if c else None)
            elif r.id == lembrada and r is not rotas[0]:
                self.decidir(pergunta, f"Este arquivo já passou por aqui e deu certo com {r.nome}: começo por aí.", escolha=r.id,
                             chance=round(chance, 2))
            elif r is not next(k for k in rotas if k.serve):
                self.decidir(pergunta, f"Pela experiência aqui, começo {pelo(r.nome)}.", escolha=r.id, chance=round(chance, 2))
            antes = len(self.etapas)
            self.em_rota += 1
            try:
                ok = bool(r.fazer())
            finally:
                self.em_rota -= 1
            novas = self.etapas[antes:]
            pulou = not ok and novas and all(e.estado in ("pulada", "ok") for e in novas) and novas[-1].estado == "pulada"
            if self.cerebro and not pulou and novas:
                self.cerebro.aprender(pergunta, r.id, x, ok, r.opiniao)
            if ok:
                self.resolvida(self.etapas[inicio:antes], True)
                if self.cerebro and self.digital and (vez or lembrada):
                    self.cerebro.guardar(self.digital, pergunta, r.id)
                return r.id
            if not pulou:
                vez += 1
                falhas = [e for e in novas if e.estado == "falhou"]
                diag = self.diagnosticar(falhas[-1]) if falhas else []
                if falhas and self.nao_coube(falhas[-1], r.menos) and not any(k.causas.get("memoria", 0) > 0.3 for k in restam):
                    restam.append(r.com_menos(self.esforco))
        return None

    def comparar(self, pergunta, base, propostas, provar, nomes=None):
        """Mede BASE e as PROPOSTAS (ver provas.comparar) e devolve a melhor variante, ou None.

        Uma variante que já ganhou três vezes nesta situação é usada direto: não se mede de novo.
        """
        x = self.contexto()
        todas = {"base": dict(base), **{k: {**base, **v} for k, v in propostas.items()}}
        if self.cerebro:
            for k, v in todas.items():
                n = self.cerebro.neuronios.get(f"{pergunta}=:{k}")
                if n and n.certo >= 3 and n.chance(x) >= 0.8:
                    try:
                        provar(v)
                        self.decidir(pergunta, f"Já medi isso antes: uso {(nomes or {}).get(k, k)}.", escolha=k)
                        return v
                    except ESPERADOS:
                        break
        melhor, medidas = provas.comparar(base, propostas, provar)
        if melhor is None:
            return None
        ganhou = next(p for p in medidas if p.get("escolhida"))
        if self.cerebro:
            for p in medidas:
                if p["nome"] in todas:
                    self.cerebro.aprender(pergunta + "=", p["nome"], x, p["variante"] == melhor)
        self.decidir(pergunta, "Medi {}: fico com {}.".format(
            ", ".join(f"{(nomes or {}).get(p['nome'], p['nome'])} {p['detalhe'] if p['ok'] else 'não passou'}" for p in medidas),
            (nomes or {}).get(ganhou["nome"], ganhou["nome"])), escolha=ganhou["nome"], medidas=medidas)
        return melhor

    # ── arquivo final e relatório ──

    def entregar(self):
        """O arquivo final do que foi pedido, em pronto/, conferido. No modo tudo, todos os que saíram."""
        d = self.destino
        prontos = [{"tipo": t, "caminho": self.rel(p), "bytes": os.path.getsize(p)}
                   for t, ps in self.finais.items() if d in (None, t) for p in ps if os.path.isfile(p)]
        if d and not prontos and self.rende.get(d):
            dest = os.path.join(self.dir("pronto"), f"{self.nome_base()}-{d}.zip")

            def compactar():
                n, so_uma = 0, len(self.rende[d]) == 1 and os.path.isdir(self.rende[d][0])
                with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6, strict_timestamps=False) as z:
                    for p in self.rende[d]:
                        # Uma pasta só entra direto; várias, com o caminho na saída (ou o nome, se for do usuário).
                        base = p if so_uma else self.saida if p.startswith(self.saida + os.sep) else os.path.dirname(p)
                        for c in [p] if os.path.isfile(p) else sorted(os.path.join(r, a) for r, _, fs in os.walk(p) if ".git" not in r.split(os.sep) for a in fs):
                            nome = os.path.relpath(c, base)
                            # Um atalho pode apontar para fora do que foi pedido; os da pasta de trabalho fui eu que fiz.
                            if os.path.isfile(c) and (not os.path.islink(c) or c.startswith(os.path.join(self.saida, ".trabalho", ""))) and nome not in z.NameToInfo:
                                z.write(c, nome, zipfile.ZIP_STORED if c.lower().endswith(JA_COMPRIMIDO) else None)
                                n += 1
                if not n:
                    os.remove(dest)
                    raise Falha("nada saiu para esse destino")
                return f"{n} arquivos em pronto/{os.path.basename(dest)} ({tamanho_legivel(os.path.getsize(dest))})"
            if self.interna("pronto", f"Juntar num arquivo só: {nome_destino(d, self.lingua)}", compactar, saida="pronto"):
                prontos = [{"tipo": d, "caminho": self.rel(dest), "bytes": os.path.getsize(dest)}]
        return self.conferir(prontos)

    def conferir(self, prontos):
        """Confere cada arquivo pronto por fora de quem o fez; o que não passa não é entregue."""
        bons = []

        def olhar():
            ruins = []
            for p in prontos:
                c = os.path.join(self.saida, p["caminho"])
                try:
                    p["nome"] = self.nomes.get(c) or nome_destino(p["tipo"], self.lingua)
                    p["conferido"] = provas.conferir(c, self.alvos.get(c), self.sem_codigo)
                    p["sha256"] = provas.sha256(c)
                    bons.append(p)
                except provas.ERROS as x:
                    ruins.append(f"{os.path.basename(c)}: {x}")
            if marca(self.alvo) != self.marca:
                raise Falha("o arquivo original mudou durante o trabalho: rode de novo")
            if ruins:
                raise Falha("não passou na conferência: " + "; ".join(ruins))
            return "; ".join(f"{os.path.basename(p['caminho'])}: {', '.join(p['conferido'])}" for p in bons)
        if prontos:
            self.interna("conferir", "Conferir o arquivo pronto", olhar)
        return bons

    def titulo(self):
        return self.nome or os.path.splitext(os.path.basename(self.alvo.rstrip("/")))[0]

    def nome_base(self, titulo=None):
        """O nome dos arquivos prontos, sem a extensão: o de TITULO ou o do original, e a língua para que foi traduzido."""
        return (re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", titulo or self.titulo())[:80] or "saida") + (f".{self.falando}" if self.falando else "")

    def relatorio(self, cancelado=False):
        for e in self.etapas:
            if e.estado is None:
                e.estado, e.resumo = "cancelada", "interrompida"
        prontos = [] if cancelado else self.entregar()
        if not cancelado:
            self.origem = provas.impressao(self.alvo)
        principais = [e for e in self.etapas if e.principal]
        oks = [e for e in principais if e.estado in ("ok", "aviso")]
        if cancelado:
            resultado = "cancelado"
        elif self.destino:
            servem = [p for p in prontos if p["tipo"] == self.destino]
            inteiro = (servem or self.vazio) and not self.manuais and not any(e.estado == "falhou" for e in self.etapas)
            resultado = ("automatico" if inteiro else "semiautomatico" if servem or oks else
                         "manual" if self.manuais else "falhou")
        elif not oks:
            resultado = "manual" if self.ident and self.ident["tipo"] != "desconhecido" else "falhou"
        elif (any(e.estado == "falhou" for e in self.etapas) or any(e.estado == "pulada" for e in principais)
              or self.manuais):
            resultado = "semiautomatico"
        else:
            resultado = "automatico"
        if resultado in ("manual", "falhou") or (self.destino and not prontos and not cancelado and not self.vazio):
            self.interna("plano", "Escrever o plano para o que falta", lambda: plano.escrever(self), saida="plano")
        nome_resultado = {"automatico": "automático: tudo rodou sozinho",
                          "semiautomatico": "semiautomático: parte rodou, veja os próximos passos",
                          "manual": "manual: o motor identificou, o trabalho é com você",
                          "falhou": "nada rodou", "cancelado": "cancelado"}[resultado]
        ident = self.ident or {"tipo": "?", "nome": "?", "motor_jogo": None, "evidencias": []}
        fim = time.time()
        dados = {"revisao": self.REVISAO, "protocolo": PROTOCOLO, "arquivo": self.alvo, "sha256": self.origem,
                 "tamanho": os.path.getsize(self.alvo) if os.path.isfile(self.alvo) else None,
                 "tipo": ident["tipo"], "nome": ident["nome"], "motor_jogo": ident["motor_jogo"],
                 "motor_nome": ident.get("motor_nome") or self.MOTORES.get(ident["motor_jogo"]), "evidencias": ident["evidencias"],
                 "completo": self.completo, "destino": self.destino, "lingua": self.lingua, "etapas": [e.json() for e in self.etapas],
                 "decisoes": self.decisoes, "pronto": prontos, "vazio": self.vazio, "refazer": self.refazer,
                 "esforco": self.esforco.json(), "aproveitados": self.diario.reusados,
                 "paridade": "pendente" if prontos else None, "plano": self.plano,
                 "proximos": [{"texto": t, "manual": m} for t, m in self.proximos], "resultado": resultado,
                 "inicio": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.inicio)),
                 "segundos": round(fim - self.inicio, 1)}
        with open(os.path.join(self.saida, "relatorio.json"), "w") as f:
            json.dump(dados, f, ensure_ascii=False, indent=1)
        L = [f"Motor da bancada do Trecompi (revisão {self.REVISAO}), "
             f"{time.strftime('%d/%m/%Y %H:%M', time.localtime(self.inicio))}",
             "", f"Arquivo: {self.alvo}" + (f" ({tamanho_legivel(dados['tamanho'])})" if dados["tamanho"] else ""),
             f"Tipo: {ident['nome']}" + (f" · {dados['motor_nome']}" if dados["motor_nome"] else "")]
        if self.destino:
            L.append(f"Pedido: {nome_destino(self.destino, self.lingua)}" + (f", em {idioma.nome(self.lingua)}" if self.lingua and "{lingua}" not in "".join(DESTINOS.get(self.destino, "")) else ""))
        if ident["evidencias"]:
            L.append("Como identifiquei: " + "; ".join(ident["evidencias"]))
        L += [f"Resultado: {nome_resultado}", f"Tempo: {duracao(fim - self.inicio)}"
              + (" (modo completo)" if self.completo else ""), f"Esforço: {self.esforco.nivel.nome} ({self.esforco.id}), {len(self.esforco.nucleos())} núcleos"]
        if self.diario.reusados:
            L.append(f"Continuado: {no_singular(f'{self.diario.reusados} passos')} da rodada interrompida valeram")
        if prontos:
            L += ["", "Pronto:"]
            for p in prontos:
                L.append(f"  {p['caminho']} ({tamanho_legivel(p['bytes'])})")
                L.append(f"      conferido: {', '.join(p['conferido'])}")
                L.append(f"      SHA-256 {p['sha256']}")
            L.append("  A conferência é do arquivo. Se ele se comporta igual ao original, só testando no aparelho.")
        L += ["", "Etapas:"]
        for e in self.etapas:
            onde = f"  -> {e.saida}" if e.saida and e.estado in ("ok", "aviso") else ""
            L.append(f"  {e.n:2d}. {e.estado:<7} {e.titulo} ({'já feito' if e.aproveitada else duracao(e.segundos)}){onde}")
            if e.resumo and e.resumo != "pronto":
                L.append(f"      {e.resumo}")
        if self.decisoes:
            L += ["", "O que o cérebro decidiu:"] + [f"  - {d['texto']}" for d in self.decisoes]
        if self.proximos:
            L += ["", "Próximos passos:"]
            L += [f"  - {'[manual] ' if m else ''}{t}" for t, m in self.proximos]
        L += ["", "Os logs de cada etapa estão em logs/. O terminal da Mesa abre nesta pasta."]
        with open(os.path.join(self.saida, "RELATORIO.txt"), "w") as f:
            f.write("\n".join(L) + "\n")
        if not cancelado:
            shutil.rmtree(os.path.join(self.saida, ".trabalho"), ignore_errors=True)
        self.diario.acabar(cancelado)
        if self.cerebro and not cancelado:
            self.cerebro.trabalhos += 1
            self.cerebro.salvar()
        self.dizer("\n" + "\n".join(L))
        self.evento("fim", resultado=resultado, relatorio=os.path.join(self.saida, "RELATORIO.txt"), pronto=prontos,
                    segundos=dados["segundos"])
        return 0
