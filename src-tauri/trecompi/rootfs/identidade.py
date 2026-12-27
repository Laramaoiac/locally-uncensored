"""Reconhece o que é um arquivo ou uma pasta, pelo conteúdo."""

import html
import os
import plistlib
import re
import struct
import tarfile
import time
import zipfile

import documentos
import formatos
import windows
from formatos import HERMES_MAGIC, u16, u32, versao_pyc
from nucleo import ler_cabeca

ABIS = ("arm64-v8a", "armeabi-v7a", "x86_64", "x86")
MOTORES = {
    "unity_il2cpp": "Unity (IL2CPP)",
    "unity_mono": "Unity (Mono)",
    "unity": "Unity",
    "flutter": "Flutter",
    "hermes": "React Native (Hermes)",
    "react_native": "React Native (JavaScript)",
    "unreal": "Unreal Engine",
    "godot": "Godot",
    "gamemaker": "GameMaker",
    "clickteam": "Clickteam Fusion",
    "renpy": "Ren'Py",
    "cordova": "Cordova",
    "capacitor": "Capacitor",
    "xamarin": ".NET MAUI / Xamarin",
    "kivy": "Python (Kivy)",
    "love": "LÖVE (Lua)",
    "cocos": "Cocos2d-x",
    "nativo": "Java/Kotlin",
}
# Formatos que se conhecem por uma marca numa posição fixa: (posição, marca, tipo, nome).
MARCAS = (
    (0, b"-==--==--==--==-", "unreal_pak", "Pacote da Unreal 5 (.utoc)"),
    (0, b"GVAS", "save_unreal", "Jogo salvo da Unreal"),
    (0, b"\xc1\x83\x2a\x9e", "unreal_pkg", "Arquivo do Unreal"),
    (0, b"PFS0", "switch", "Jogo de Switch (NSP)"), (0x100, b"HEAD", "switch", "Cartucho de Switch (XCI)"),
    (4, b"PKGV", "repkg", "Papel de parede do Wallpaper Engine"),
    (0, b"BOMStore", "car", "Imagens de app da Apple (Assets.car)"),
    (0, b"hsqs", "disco", "Sistema de arquivos SquashFS"), (0, b"sqsh", "disco", "Sistema de arquivos SquashFS"),
    (0, b"\x45\x3d\xcd\x28", "disco", "Sistema de arquivos CramFS"), (0, b"-rom1fs-", "disco", "Sistema de arquivos ROMFS"),
    (0, b"UBI#", "disco", "Memória de aparelho (UBI)"), (0, b"\x85\x19\x01\xe0", "disco", "Memória de aparelho (JFFS2)"),
    (0, b"\x27\x05\x19\x56", "disco", "Firmware U-Boot"), (0, b"HDR0", "disco", "Firmware TRX"),
    (0, b"ANDROID!", "disco", "Partição de boot do Android"), (0, b"CrAU", "disco", "Atualização do Android (payload.bin)"),
    (0, b"\x3a\xff\x26\xed", "disco", "Partição do Android (sparse)"), (0x438, b"\x53\xef", "disco", "Partição ext4"),
    (0, b"QFI\xfb", "disco", "Disco de máquina virtual (QCOW2)"), (0, b"KDMV", "disco", "Disco de máquina virtual (VMDK)"))
# Sons de jogo que só o vgmstream abre, pela marca do começo e pela extensão.
SONS_JOGO = ((b"FSB4", "FMOD"), (b"FSB5", "FMOD"), (b"BKHD", "Wwise"), (b"HCA\0", "CRI HCA"), (b"\xc8\xc3\xc1\0", "CRI HCA"), (b"AFS2", "CRI AWB"),
             (b"RSTM", "Nintendo"), (b"CSTM", "Nintendo"), (b"FSTM", "Nintendo"), (b"RWAV", "Nintendo"), (b"WBND", "XACT"), (b"VAGp", "PlayStation"),
             (b"KOVS", "Koei Tecmo"))
SONS_JOGO_EXT = (".wem", ".bnk", ".fsb", ".bank", ".adx", ".hca", ".awb", ".acb", ".brstm", ".bcstm", ".bfstm", ".bfwav", ".bwav", ".xwb", ".xma", ".at3", ".at9",
                 ".vag", ".lopus", ".xvag", ".sab", ".wsp", ".strm", ".idsp", ".hps", ".genh", ".txth")
INNO = re.compile(rb"rDlPtS|Inno Setup Setup Data")  # a tabela do instalador, num recurso do programa
C_EXT = (".c", ".cpp", ".cc", ".cxx", ".c++")
H_EXT = (".h", ".hpp", ".hh", ".hxx", ".h++", ".inl", ".inc", ".ipp", ".tpp")
# Num projeto, o que não é o programa: configuração do editor, testes, documentação e o que já foi montado.
FORA_FONTE = re.compile(r"(^|/)(\.[^/]+|node_modules|__pycache__|__MACOSX|venv|site-packages|tests?|docs?|javadoc|build|cmake-build-[^/]*|target|dist)/", re.I)
MIDIAS = {"imagem": (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tga", ".dds", ".tif", ".tiff", ".psd", ".pcx", ".ico", ".heic", ".avif"),
          "som": (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aac", ".wma", ".aif", ".aiff", ".opus", ".amr"),
          "video": (".mp4", ".avi", ".mkv", ".webm", ".mov", ".wmv", ".flv", ".mpg", ".mpeg", ".m4v", ".3gp", ".ogv", ".bik", ".smk")}
FONTES = {"fonte_c": ("Código C/C++", C_EXT), "fonte_java": ("Código Java", (".java",)), "fonte_py": ("Código Python", (".py", ".pyw"))}
# O que há num pacote ou numa pasta, só pelos nomes, na ordem em que o motor procura: (nomes, chave, o que é).
PALPITES = tuple((re.compile(e, re.I), k, n) for e, k, n in (
    (r"^([^/]+/){0,2}[^/]+\.uproject$", "fonte_unreal", "projeto da Unreal"),
    (r"(^|/)il2cpp_data/Metadata/global-metadata\.dat$", "unity_il2cpp", "jogo Unity (IL2CPP)"),
    (r"_Data/Managed/Assembly-CSharp\.dll$", "unity_mono", "jogo Unity (Mono)"),
    (r"(^|/)(data\.win|game\.(unx|droid|ios))$", "gamemaker", "jogo GameMaker"),
    (r"(^|/)renpy/(__init__\.pyc?|common/.+)$", "renpy", "jogo Ren'Py"),
    (r"(^|/)RPG_RT\.ldb$", "easyrpg", "jogo RPG Maker 2000/2003"),
    (r"(^|/)js/(rpg_core|rmmz_core)\.js$", "rpgmaker", "jogo RPG Maker MV/MZ"),
    (r"(^|/)(app\.asar|package\.nw)$", "web", "jogo ou app HTML5 (Electron ou NW.js)"),
    (r"\.rgss(ad|2a|3a)$|(^|/)Data/Scripts\.(rxdata|rvdata2?)$", "rgss", "jogo RPG Maker XP/VX/VX Ace"), (r"(^|/)runtimegame\.js$", "gdevelop", "jogo GDevelop"),
    (r"(^|/)hlboot\.dat$|\.hl$", "hashlink", "jogo em Haxe (HashLink)"), (r"(^|/)(nscript\.dat|arc\.nsa)$", "onscripter", "visual novel NScripter"), (r"\.(dcr|dxr|cxt|cct)$", "director", "jogo do Director/Shockwave"),
    (r"\.xp3$", "novela", "visual novel (Kirikiri)"),
    (r"\.pck$", "godot", "jogo Godot"), (r"\.love$|(^|/)main\.lua$", "love", "jogo LÖVE"),
    (r"\.rpa$", "rpa", "arquivos do Ren'Py"), (r"\.(apk|xapk|apks|apkm)$", "apk", "APK"), (r"\.(ccn|ccj)$", "clickteam", "jogo Clickteam"),
    (r"(^|/)Content/Paks/.+\.pak$", "unreal_pak", "jogo Unreal"), (r"\.swf$", "swf", "Flash"), (r"\.aab$", "aab", "AAB"), (r"\.ipa$", "ipa", "IPA"), (r"\.wwd$", "wwd", "níveis WAP32"),
    (r"\.gpak$", "gpak", "recursos de jogo (.gpak)")))


def projeto_de(nomes, ler=lambda n: b""):
    """O projeto de código-fonte que há nestes arquivos (caminhos relativos), ou None."""
    uteis = [n for n in nomes if not FORA_FONTE.search(n)]

    def topo(*fins):
        return min((n for n in uteis if n.rsplit("/", 1)[-1] in fins), key=lambda n: n.count("/"), default=None)
    r = {"motor_jogo": None}
    unreal = min((n for n in uteis if n.lower().endswith(".uproject") and n.count("/") < 3), key=lambda n: n.count("/"), default=None)
    if unreal:
        return {**r, "tipo": "fonte_unreal", "nome": "Projeto da Unreal", "evidencias": [unreal]}
    gradle = topo("settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts")
    if gradle and any(n.endswith("src/main/AndroidManifest.xml") for n in uteis):
        return {**r, "tipo": "fonte_android", "nome": "Projeto Android (Gradle)", "evidencias": [gradle]}
    pacote = topo("package.json")
    if pacote and b'"build"' in ler(pacote):
        return {**r, "tipo": "fonte_node", "nome": "Site para montar com o npm", "evidencias": [f"{pacote} com npm run build"]}
    conta = {t: [n for n in uteis if n.lower().endswith(ext)] for t, (_, ext) in FONTES.items()}
    tipo = max(conta, key=lambda t: len(conta[t]))
    if not conta[tipo]:
        return None
    return {**r, "tipo": tipo, "nome": FONTES[tipo][0], "evidencias": [f"{len(conta[tipo])} arquivos, como {min(conta[tipo], key=lambda n: (n.count('/'), n))}"]}


def palpite(nomes, ler=lambda n: b""):
    """(chave, o que é) do que há num pacote ou numa pasta, só pelos nomes dos arquivos; ou None."""
    for e, chave, nome in PALPITES:
        if any(e.search(n) for n in nomes):
            return chave, nome
    projeto = projeto_de(nomes, ler)
    pagina = min((n for n in nomes if n.lower().rsplit("/", 1)[-1] == "index.html"), key=lambda n: (bool(FORA_FONTE.search(n)), n.count("/")), default=None)
    if pagina and not (projeto and (FORA_FONTE.search(pagina) or projeto["tipo"] == "fonte_node")):
        return "web", "página ou jogo HTML5"
    if projeto:
        return projeto["tipo"], projeto["nome"]
    conta = {k: sum(n.lower().endswith(ext) for n in nomes) for k, ext in MIDIAS.items()}
    k = max(conta, key=conta.get)
    return (k, f"{conta[k]} arquivos de {k}") if conta[k] else None


def prioridade_abi(nome):
    for i, a in enumerate(ABIS):
        if f"/{a}/" in nome:
            return i
    return len(ABIS)


def motor_do_apk(nomes, ler):
    """O motor de jogo/app de um APK pela lista de entradas (de todas as partes)."""
    conjunto = set(nomes)

    def lib(nome):
        return [n for n in nomes if n.startswith("lib/") and n.endswith("/" + nome)]

    def com(prefixo):
        return [n for n in nomes if n.startswith(prefixo)]

    il2cpp = lib("libil2cpp.so")
    meta = [n for n in nomes if n.endswith("Metadata/global-metadata.dat")]
    if il2cpp or meta:
        return "unity_il2cpp", (il2cpp + meta)[:3]
    managed = [n for n in com("assets/bin/Data/Managed/") if n.endswith(".dll")]
    if managed:
        return "unity_mono", [n for n in managed if "Assembly-CSharp" in n][:2] or managed[:2]
    if lib("libunity.so"):
        return "unity", lib("libunity.so")[:1]
    if lib("libflutter.so") or lib("libapp.so"):
        return "flutter", (lib("libapp.so") + lib("libflutter.so"))[:2]
    if "assets/index.android.bundle" in conjunto:
        cab = ler("assets/index.android.bundle", 8)
        if cab == HERMES_MAGIC:
            return "hermes", ["assets/index.android.bundle (bytecode Hermes)"]
        return "react_native", ["assets/index.android.bundle (JavaScript)"]
    ue = lib("libUE4.so") + lib("libUnreal.so")
    if ue:
        return "unreal", ue[:1]
    godot = lib("libgodot_android.so") + [n for n in com("assets/") if n.endswith(".pck")]
    if godot:
        return "godot", godot[:2]
    if "assets/game.droid" in conjunto:
        return "gamemaker", ["assets/game.droid"]
    ccn = [n for n in nomes if n.endswith("application.ccn")]
    if ccn:
        return "clickteam", ccn[:1]
    renpy = com("assets/x-game/") + com("assets/x-renpy/")
    if renpy:
        return "renpy", renpy[:2]
    if "assets/www/index.html" in conjunto and ("assets/www/cordova.js" in conjunto or com("assets/www/cordova")):
        return "cordova", ["assets/www/cordova.js"]
    if "assets/capacitor.config.json" in conjunto or "assets/public/index.html" in conjunto:
        return "capacitor", [n for n in ("assets/capacitor.config.json", "assets/public/index.html") if n in conjunto]
    xam = com("assemblies/") + lib("libmonodroid.so") + lib("libxamarin-app.so") + \
        [n for n in nomes if "/libassemblies." in n]
    if xam:
        return "xamarin", xam[:2]
    kivy = [n for n in ("assets/private.tar", "assets/private.mp3") if n in conjunto] + lib("libpybundle.so")
    if kivy:
        return "kivy", kivy[:1]
    if "assets/game.love" in conjunto or lib("liblove.so"):
        return "love", ["assets/game.love"] if "assets/game.love" in conjunto else lib("liblove.so")[:1]
    cocos = lib("libcocos2dcpp.so") + lib("libcocos2djs.so") + lib("libcocos2dlua.so") + lib("libcocos.so")
    if cocos:
        return "cocos", cocos[:1]
    return "nativo", [n for n in nomes if n.startswith("classes") and n.endswith(".dex")][:2]


def ler_entrada(z, nome, n):
    try:
        with z.open(nome) as f:
            return f.read(n)
    except (KeyError, OSError, zipfile.BadZipFile, RuntimeError):
        return b""


COMUNS = (  # posição, marca, nome, que mídia é (o ffmpeg converte)
    (0, b"\x89PNG\r\n\x1a\n", "Imagem PNG", "imagem"), (0, b"\xff\xd8\xff", "Imagem JPEG", "imagem"), (0, b"GIF8", "Imagem GIF", "imagem"),
    (8, b"WEBP", "Imagem WebP", "imagem"), (0, b"DDS ", "Textura DDS", "imagem"), (0, b"II*\0", "Imagem TIFF", "imagem"), (0, b"MM\0*", "Imagem TIFF", "imagem"),
    (0, b"8BPS", "Imagem PSD", "imagem"), (0, b"\0\0\1\0", "Ícone do Windows", "imagem"), (4, b"ftypheic", "Imagem HEIC", "imagem"),
    (4, b"ftypavif", "Imagem AVIF", "imagem"), (4, b"ftypmif1", "Imagem HEIC", "imagem"), (0, b"BM", "Imagem BMP", "imagem"),
    (0, b"ID3", "Som MP3", "som"), (8, b"WAVE", "Som WAV", "som"), (0, b"fLaC", "Som FLAC", "som"), (4, b"ftypM4A", "Som M4A", "som"),
    (8, b"AIFF", "Som AIFF", "som"), (0, b"#!AMR", "Som AMR", "som"), (0, b"OggS", "Som OGG", "som"),
    (4, b"ftyp", "Vídeo MP4", "video"), (8, b"AVI ", "Vídeo AVI", "video"), (0, b"\x1a\x45\xdf\xa3", "Vídeo Matroska/WebM", "video"),
    (0, b"FLV\1", "Vídeo FLV", "video"), (0, b"\x30\x26\xb2\x75\x8e\x66\xcf\x11", "Vídeo WMV", "video"), (0, b"\0\0\1\xba", "Vídeo MPEG", "video"),
    (0, b"\0\0\1\xb3", "Vídeo MPEG", "video"), (4, b"moov", "Vídeo MOV", "video"), (4, b"mdat", "Vídeo MOV", "video"),
    *documentos.MARCAS)
# Mídia que só a extensão distingue: (nome, mídia).
POR_NOME = {".mka": ("Som Matroska", "som"), ".wma": ("Som WMA", "som"), ".mp3": ("Som MP3", "som"), ".aac": ("Som AAC", "som"), ".opus": ("Som Opus", "som"),
            ".mpg": ("Vídeo MPEG", "video"), ".mpeg": ("Vídeo MPEG", "video"), ".3gp": ("Vídeo 3GP", "video"), ".tga": ("Imagem TGA", "imagem"), ".pcx": ("Imagem PCX", "imagem")}
LOGO_GB, LOGO_GBA = b"\xce\xed\x66\x66\xcc\x0d\x00\x0b", b"\x24\xff\xae\x51\x69\x9a\xa2\x21"
CARTUCHOS = (  # posição, marca, o que é
    (0, b"NES\x1a", "Cartucho de Nintendinho (NES)"), (0, b"FDS\x1a", "Disquete de Famicom"), (0x104, LOGO_GB, "Cartucho de Game Boy"), (4, LOGO_GBA, "Cartucho de Game Boy Advance"),
    (0xC0, LOGO_GBA, "Cartucho de Nintendo DS"), (0x100, b"NCSD", "Cartucho de Nintendo 3DS"), (0x100, b"SEGA 32X", "Cartucho de Mega Drive 32X"),
    (0x100, b"SEGA MEGA DRIVE", "Cartucho de Mega Drive"), (0x100, b"SEGA GENESIS", "Cartucho de Mega Drive"), *((p, b"TMR SEGA", "Cartucho de Master System") for p in (0x7FF0, 0x3FF0, 0x1FF0)),
    (1, b"ATARI7800", "Cartucho de Atari 7800"), (0, b"LYNX\0", "Cartucho de Atari Lynx"), (0, b"COPYRIGHT BY SNK", "Cartucho de Neo Geo Pocket"),
    (0x1C, b"\xc2\x33\x9f\x3d", "Disco de GameCube"), (0x18, b"\x5d\x1c\x9e\xa3", "Disco de Wii"), (0, b"WBFS", "Disco de Wii (WBFS)"), (0, b"RVZ\1", "Disco de GameCube ou Wii (RVZ)"),
    (0, b"SEGA SEGAKATANA", "Disco de Dreamcast"), (0x10, b"SEGA SEGASATURN", "Disco de Saturn"), (0, b"SEGA SEGASATURN", "Disco de Saturn"), (0x10, b"SEGADISCSYSTEM", "Disco de Sega CD"),
    (0, b"SEGADISCSYSTEM", "Disco de Sega CD"), (0, b"CISO", "Disco de PSP (CSO)"), (0, b"MComprHD", "Disco de videogame (CHD)"), (0, b"PS-X EXE", "Programa de PlayStation"))
CARTUCHOS_EXT = {".sfc": "Super Nintendo", ".smc": "Super Nintendo", ".sms": "Master System", ".gg": "Game Gear", ".pce": "PC Engine", ".a26": "Atari 2600", ".ws": "WonderSwan",
                 ".wsc": "WonderSwan Color", ".vb": "Virtual Boy", ".col": "ColecoVision", ".gb": "Game Boy", ".gbc": "Game Boy Color", ".gba": "Game Boy Advance", ".smd": "Mega Drive"}
PACOTES = (  # posição, marca, nome: o 7-Zip abre
    (0, b"7z\xbc\xaf\x27\x1c", "7z"), (0, b"Rar!\x1a\x07", "RAR"), (0, b"\x1f\x8b", "gzip"), (0, b"\xfd7zXZ\x00", "xz"), (0, b"BZh", "bzip2"), (0, b"\x28\xb5\x2f\xfd", "zstd"),
    (257, b"ustar", "tar"), (0, b"MSCF", "cab"), (0x8001, b"CD001", "ISO"), (0, b"\x04\x22\x4d\x18", "lz4"), (0, b"0707", "cpio"), (0, b"\xc7\x71", "cpio"),
    (0, b"!<arch>\ndebian-binary", "pacote do Debian"), (0, b"\xed\xab\xee\xdb", "pacote RPM"), (0, b"xar!", "pacote do macOS"), (0, b"ITSF", "ajuda do Windows, CHM"),
    (2, b"-lh", "LHA"), (0, b"\x60\xea", "ARJ"), (0, b"\x1f\x9d", "Unix Z"), (0, b"LZIP", "lzip"), (0, b"MSWIM\0\0\0", "imagem do Windows, WIM"),
    (0, b"vhdxfile", "disco virtual VHDX"), (0, b"conectix", "disco virtual VHD"), (0x40, b"\x7f\x10\xda\xbe", "disco virtual VDI"), (3, b"NTFS    ", "partição NTFS"),
    (0x36, b"FAT1", "partição FAT"), (0x52, b"FAT32", "partição FAT32"), (3, b"EXFAT   ", "partição exFAT"), (0x400, b"H+\0\4", "partição do macOS"))
PECAS_JUNTAS = {"libil2cpp.so", "libapp.so", "libUE4.so", "libUnreal.so"}


# Um endereço da internet, escrito por quem usa ou guardado num atalho (.url do Windows, .webloc do Mac, .desktop do Linux).
BIBLIOTECA = r"(?:npm|pip|pypi|crate|cargo|gem|nuget|composer|pub|maven):(?!//)[\w@./:+-]+"
ENDERECO = re.compile(r"\s*(https?://[^\s<>\"]+|" + BIBLIOTECA + r")\s*", re.I)
NO_ATALHO = re.compile(r"^\s*URL(?:\[\$e\])?\s*=\s*(\S+)|<key>URL</key>\s*<string>([^<]+)", re.M | re.I)
LUGARES = tuple((re.compile(e, re.I), k, n) for e, k, n in (  # o que há lá, só pelo jeito do endereço; quem confirma é o clonar
    (r"^" + BIBLIOTECA + r"|^https?://(www\.)?(npmjs\.com/package|pypi\.org/project|crates\.io/crates|rubygems\.org/gems|nuget\.org/packages|packagist\.org/packages|"
     r"pub\.dev/packages|mvnrepository\.com/artifact|central\.sonatype\.com/artifact)/", "biblioteca", "Biblioteca de programação"),
    (r"^https?://(www\.)?(github\.com|gitlab\.com|bitbucket\.org|codeberg\.org|gitee\.com)/[^/?#]+/[^/?#]+/?([?#].*)?$|\.git$", "repositorio", "Repositório de código"),
    (r"^https?://[^/?#]+/[^?#]*\.(apk|xapk|apks|aab|ipa|exe|msi|jar|zip|7z|rar|gz|tgz|xz|bz2|tar|iso|img|dmg|deb|rpm|swf|pdf|mp[34]|ogg|wav|webm|mkv|png|jpe?g|gif|webp|whl|nupkg|crate)([?#].*)?$",
     "baixado", "Arquivo da internet"),
    (r"", "site", "Site")))


def endereco(t):
    """O que há num endereço da internet, ou None se T não for um."""
    m = ENDERECO.fullmatch(t)
    if not m:
        return None
    dentro, nome = next((k, n) for e, k, n in LUGARES if e.search(m[1]))
    return {"tipo": "endereco", "nome": nome, "motor_jogo": None, "dentro": dentro, "endereco": m[1], "evidencias": [m[1]]}


def _do_atalho(caminho, ext):
    b = ler_cabeca(caminho)
    if b[:6] == b"bplist":
        try:
            t = str(plistlib.loads(b).get("URL"))
        except (ValueError, AttributeError, plistlib.InvalidFileException):
            return None
    else:
        t = b.decode("utf-16" if b[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
        if ext != ".txt":
            m = NO_ATALHO.search(t)
            t = html.unescape(m[1] or m[2]) if m else ""
    return endereco(t)


def identificar(caminho, cerebro=None):
    """{tipo, nome, motor_jogo, evidencias}. CEREBRO opina quando o cabeçalho não diz nada."""
    r = _pelo_cabecalho(os.path.abspath(caminho))
    if r["tipo"] == "desconhecido" and cerebro:
        vistos = cerebro.olhar_arquivo(caminho)
        if vistos and vistos[0][1] >= 0.4:
            from cerebro import CLASSES, TEXTUAIS
            c, p = vistos[0]
            r["visto"] = [(k, round(v, 3)) for k, v in vistos[:3]]
            r["evidencias"].append(f"o cérebro acha que é {CLASSES[c]} ({p * 100:.0f}%)")
            if p >= 0.6:
                r["nome"] = f"Sem cabeçalho: parece {CLASSES[c]}"
                if c in TEXTUAIS and c != "base64":  # esse guarda um arquivo dentro
                    r.update(tipo="texto", nome=f"Texto: {CLASSES[c]}")
    if r["tipo"] == "desconhecido" and os.path.isfile(caminho):
        with open(caminho, "rb") as f:
            b = f.read(1 << 16)
        if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
            b = b.decode("utf-16", "ignore").encode("latin-1", "replace")
        # Texto puro, menos um arquivo inteiro escrito em base64.
        if b and not re.search(rb"[^\t\n\f\r\x1b -\xff]", b) and not documentos.EM_BASE64.fullmatch(b):
            r.update(tipo="texto", nome=documentos.CODIGOS.get(os.path.splitext(caminho)[1].lower()[1:], "Texto"))
            r["evidencias"].append("só letras e sinais")
    return r


def _pelo_cabecalho(caminho):
    if os.path.isdir(caminho):
        nomes = nomes_da_pasta(caminho)
        return _com_palpite({"tipo": "pasta", "nome": "Pasta", "motor_jogo": None, "evidencias": [f"{len(nomes)} arquivos"]}, nomes,
                            lambda n: ler_cabeca(os.path.join(caminho, n), 1 << 16))
    cab = ler_cabeca(caminho)
    ext = os.path.splitext(caminho)[1].lower()
    tam = os.path.getsize(caminho)
    r = {"tipo": "desconhecido", "nome": "Desconhecido", "motor_jogo": None, "evidencias": []}

    if ext in (".url", ".webloc", ".desktop", ".txt") and tam < 1 << 15:
        i = _do_atalho(caminho, ext)
        if i:
            return i
    if cab[:2] != b"MZ" and zipfile.is_zipfile(caminho):
        try:
            return identificar_zip(caminho, ext)
        except (zipfile.BadZipFile, OSError, RuntimeError) as e:
            r["evidencias"].append(f"zip ilegível: {e}")
            return r
    if cab[:2] == b"MZ":
        return identificar_pe(caminho, cab, tam)
    if cab[:4] == b"\x7fELF":
        r.update(tipo="elf", nome="Binário ELF (Linux/Android)")
        bits = {1: "32 bits", 2: "64 bits"}.get(cab[4], "?")
        maq = {0x28: "ARM", 0xB7: "ARM64", 0x3E: "x86-64", 0x03: "x86"}.get(u16(cab, 18), hex(u16(cab, 18)))
        r["evidencias"].append(f"ELF {bits}, {maq}")
        if u16(cab, 18) == 8 and cab[4:6] == b"\1\1" and (u32(cab, 36) & 0xFF0000 == 0x920000 or not u32(cab, 36) and 0x100000 <= u32(cab, 24) < 0x2000000):
            r.update(tipo="ps2", nome="Programa de PlayStation 2", evidencias=["ELF do processador R5900"])
            return r
        base = os.path.basename(caminho)
        if base in PECAS_JUNTAS:
            r["evidencias"].append(f"{base}: parte de um jogo/app, o motor precisa do APK inteiro")
        return _jogo_no_fim(caminho, tam, r) or r
    if cab[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe") or (cab[:4] == b"\xca\xfe\xba\xbe" and len(cab) >= 8
                                                           and struct.unpack(">I", cab[4:8])[0] < 30):
        r.update(tipo="macho", nome="Binário Mach-O (iOS/macOS)")
        cif = macho_cifrado(caminho)
        r["evidencias"].append("cifrado (FairPlay)" if cif else "sem cifra" if cif is False else "Mach-O")
        return r
    if cab[:4] == b"\xca\xfe\xba\xbe":
        r.update(tipo="jar", nome="Classe Java")
        r["evidencias"].append("cabeçalho CAFEBABE de classe Java")
        return r
    if cab[:16] == bytes.fromhex("0e147475674a03fc4a15909dc3377f1b") or ext == ".locres":
        r.update(tipo="texto", nome="Textos de um jogo da Unreal")
        r["evidencias"].append(".locres")
        return r
    if cab[:4] == b"\x02\0\x0c\0" and u32(cab, 4) == tam:
        r.update(tipo="texto", nome="Textos e ajustes de um app Android")
        r["evidencias"].append("resources.arsc")
        return r
    if cab[:4] == b"FORM" and cab[8:12] == b"GEN8":
        r.update(tipo="gamemaker", nome="Dados de jogo GameMaker", motor_jogo="gamemaker")
        r["evidencias"].append("FORM/GEN8 (data.win)")
        return r
    if cab[:4] == b"GDPC":
        r.update(tipo="godot", nome="Pacote Godot (.pck)", motor_jogo="godot")
        r["evidencias"].append("cabeçalho GDPC")
        return r
    if cab[:10] == b"RENPY RPC2" or (ext in (".rpyc", ".rpymc") and cab[:1] == b"\x78"):
        r.update(tipo="rpyc", nome="Script compilado do Ren'Py (.rpyc)", motor_jogo="renpy")
        r["evidencias"].append("RENPY RPC2" if cab[:5] == b"RENPY" else "formato antigo")
        return r
    if cab[2:4] == b"\r\n" and versao_pyc(u16(cab, 0)):
        v = versao_pyc(u16(cab, 0))
        r.update(tipo="pyc", nome=f"Python {v[0]}.{v[1]} compilado (.pyc)")
        r["evidencias"].append(f"número mágico {u16(cab, 0)}")
        return r
    if cab[:4] == b"dex\n":
        r.update(tipo="dex", nome="Código Android (.dex)")
        r["evidencias"].append(f"dex versão {cab[4:7].decode(errors='replace')}")
        return r
    if ext == ".asar" and u32(cab, 0) == 4:
        r.update(tipo="asar", nome="App Electron (.asar)")
        r["evidencias"].append("cabeçalho ASAR")
        return r
    inicio = cab[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if inicio.startswith((b"<!doctype html", b"<html")) or (ext in (".html", ".htm") and b"<" in inicio):
        r.update(tipo="html", nome="Página ou jogo HTML5")
        r["evidencias"].append("começa com HTML")
        return r
    if cab[:4] == b"\3\0\x08\0" and u32(cab, 4) == tam:
        r.update(tipo="xml_android", nome="XML binário do Android")
        r["evidencias"].append("cabeçalho RES_XML")
        return r
    fonte = next((t for t, (_, exts) in FONTES.items() if ext in exts), None)
    if fonte and b"\0" not in cab[:4096]:
        r.update(tipo=fonte, nome=FONTES[fonte][0])
        r["evidencias"].append(f"texto com extensão {ext}")
        return r
    if cab[:4] == b"\0asm":
        r.update(tipo="wasm", nome="Módulo WebAssembly")
        r["evidencias"].append(f"cabeçalho asm, versão {u32(cab, 4)}")
        return r
    if cab[:8] in (b"RPA-3.0 ", b"RPA-2.0 ", b"RPA-3.2 "):
        r.update(tipo="rpa", nome="Arquivo Ren'Py (.rpa)", motor_jogo="renpy")
        r["evidencias"].append(cab[:7].decode())
        return r
    if cab[:3] in (b"FWS", b"CWS", b"ZWS"):
        r.update(tipo="swf", nome=f"Flash SWF (versão {cab[3]})")
        r["evidencias"].append({b"FWS": "sem compressão", b"CWS": "zlib", b"ZWS": "LZMA"}[cab[:3]])
        return r
    if cab[:8] == HERMES_MAGIC:
        r.update(tipo="hermes", nome="Bytecode Hermes (React Native)", motor_jogo="hermes")
        r["evidencias"].append(f"bytecode versão {u32(cab, 8)}")
        return r
    if cab[:7] == b"UnityFS" or cab[:8] == b"UnityWeb" or cab[:8] == b"UnityRaw":
        r.update(tipo="unity_bundle", nome="Pacote de assets Unity", motor_jogo="unity")
        r["evidencias"].append(cab[:7].decode(errors="replace"))
        return r
    if cab[:4] in (b"PAMU", b"PAME") or ext in (".ccn", ".ccj", ".cci"):
        r.update(tipo="clickteam", nome="Jogo Clickteam Fusion", motor_jogo="clickteam")
        r["evidencias"].append(cab[:4].decode(errors="replace") if cab[:4] in (b"PAMU", b"PAME") else ext)
        return r
    n64 = {b"\x80\x37\x12\x40": "z64", b"\x37\x80\x40\x12": "v64", b"\x40\x12\x37\x80": "n64"}.get(cab[:4])
    if n64:
        r.update(tipo="n64", nome="ROM de Nintendo 64")
        r["evidencias"].append(f"formato .{n64}, {rom_n64(cab)}")
        return r
    if cab[:7] == b"RGSSAD\0":
        r.update(tipo="rgss", nome="Jogo RPG Maker " + {1: "XP ou VX", 3: "VX Ace"}.get(cab[7], "XP/VX/VX Ace") + " (pacote)")
        r["evidencias"].append(f"RGSSAD versão {cab[7]}")
        return r
    if cab[:3] in (b"\x1bLJ", b"\x1bLu"):
        r.update(tipo="lua", nome="Lua compilada" + (" (LuaJIT)" if cab[2:3] == b"J" else f" ({cab[4] >> 4}.{cab[4] & 15})"))
        r["evidencias"].append("cabeçalho de bytecode Lua")
        return r
    if cab[:3] == b"HLB":
        r.update(tipo="hashlink", nome="Jogo em Haxe (HashLink)")
        r["evidencias"].append(f"bytecode HLB versão {cab[3]}")
        return r
    if cab[:4] in (b"RIFX", b"XFIR") and cab[8:12] in (b"MV93", b"39VM", b"MC95", b"59CM", b"FGDM", b"MDGF", b"FGDC", b"CDGF"):
        r.update(tipo="director", nome="Filme do Director/Shockwave")
        r["evidencias"].append(cab[:4].decode())
        return r
    if cab[:11] == b"XP3\r\n \n\x1a\x8b\x67\x01":
        r.update(tipo="novela", nome="Pacote de visual novel (Kirikiri, .xp3)")
        r["evidencias"].append("cabeçalho XP3")
        return r
    if cab[:4] == b"ISc(":
        r.update(tipo="instalador", nome="Instalador InstallShield (.cab)")
        r["evidencias"].append("ISc(")
        return r
    if cab[:4] == b"SCE\0":
        r.update(tipo="ps3", nome="Executável de PS3 (SELF/EBOOT)")
        r["evidencias"].append("cabeçalho SCE")
        return r
    if cab[:4] in (b"SMK2", b"SMK4"):
        r.update(tipo="smk", nome="Vídeo Smacker")
        r["evidencias"].append(cab[:4].decode())
        return r
    if ext == ".wwd":
        r.update(tipo="wwd", nome="Nível WAP32 (.WWD)")
        r["evidencias"].append("extensão .wwd")
        return r
    if ext == ".gpak" and 0 < u32(cab, 0) <= formatos.GPAK_MAX and cab[6:7].isascii() and cab[6:7].isalnum():
        r.update(tipo="gpak", nome="Recursos de jogo (.gpak)")
        r["evidencias"].append(f"índice de {u32(cab, 0)} arquivos")
        return r
    if ext == ".pak" and b"\xe1\x12\x6f\x5a" in _fim(caminho, 300):
        r.update(tipo="unreal_pak", nome="Pacote de jogo Unreal (.pak)", motor_jogo="unreal")
        r["evidencias"].append("marca 5A6F12E1 no fim")
        return r
    for pos, magia, tipo, nome in MARCAS:
        if cab[pos:pos + len(magia)] == magia:
            r.update(tipo=tipo, nome=nome, motor_jogo="unreal" if tipo == "unreal_pkg" else None)
            r["evidencias"].append(f"marca {magia.decode() if magia.isalnum() else magia.hex()}{f' na posição {pos}' if pos else ''}")
            return r
    dono = next((d for m, d in SONS_JOGO if cab[:4] == m), None)
    if dono or ext in SONS_JOGO_EXT:
        r.update(tipo="som_jogo", nome=f"Som de jogo ({dono or ext[1:].upper()})", midia="som")
        r["evidencias"].append(f"marca {cab[:4].decode('latin-1').strip(chr(0))}" if dono else f"extensão {ext}")
        return r
    game = next((n for p, m, n in CARTUCHOS if cab[p:p + len(m)] == m), None)
    if game == "Cartucho de Game Boy":
        r.update(tipo="gameboy", nome=game + (" Color" if cab[0x143] & 0x80 else ""))
        r["evidencias"].append("marca do console")
        return r
    if cab[:4] == b"\x34\x12\xaa\x55":
        r.update(tipo="vpk", nome="Pacote da Valve (Source)")
        r["evidencias"].append("marca VPK")
        return r
    if game or ext in CARTUCHOS_EXT and b"\0" in cab[:0x8000]:
        r.update(tipo="cartucho", nome=game or f"Cartucho de {CARTUCHOS_EXT[ext]}")
        r["evidencias"].append("marca do console" if game else f"extensão {ext}")
        return r
    if cab[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        nome, midia = documentos.do_ole(caminho, ext)
        r.update(**{"tipo": "arquivo"} if midia == "pacote" else {"tipo": "comum", "midia": midia}, nome=nome)
        r["evidencias"].append("arquivo composto da Microsoft")
        return r
    if ext in (".cbr", ".cb7") and cab[:4] in (b"Rar!", b"7z\xbc\xaf"):
        r.update(tipo="comum", nome=documentos.POR_EXTENSAO[ext[1:]][0], midia="quadrinhos")
        r["evidencias"].append(f"extensão {ext}")
        return r
    fim = _fim(caminho, 512)
    if fim[:4] == b"koly" or fim[:8] == b"conectix":
        r.update(tipo="arquivo", nome="Arquivo compactado (" + ("imagem do macOS, DMG)" if fim[:4] == b"koly" else "disco virtual VHD)"))
        r["evidencias"].append("marca no fim do arquivo")
        return r
    for pos, magia, nome in PACOTES:
        if cab[pos:pos + len(magia)] == magia:
            r.update(tipo="arquivo", nome=f"Arquivo compactado ({nome})")
            r["evidencias"].append(nome)
            return _com_palpite(r, _nomes_do_tar(caminho)) if nome in ("gzip", "xz", "bzip2", "tar") else r
    for pos, magia, nome, midia in COMUNS:
        if cab[pos:pos + len(magia)] == magia and (magia != b"BM" or u32(cab, 2) in (tam, 0) and cab[6:10] == b"\0\0\0\0"):
            if magia == b"OggS" and b"theora" in cab[:4096]:
                nome, midia = "Vídeo OGG", "video"
            elif magia in (b"\x1a\x45\xdf\xa3", b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"):
                nome, midia = POR_NOME.get(ext, (nome, midia))
            elif magia == b"GIF8" and (b"NETSCAPE2.0" in cab[:1024] or cab.count(b"\x21\xf9\x04") > 1):
                nome = "GIF animado"
            r.update(tipo="comum", nome=nome, midia=midia)
            r["evidencias"].append("formato aberto")
            return r
    doc = documentos.do_texto(cab, ext)
    if doc:
        r.update(tipo="comum", nome=doc[0], midia=doc[1])
        r["evidencias"].append(f"extensão {ext}" if ext[1:] in documentos.POR_EXTENSAO else "pelo começo do texto")
        return r
    if len(cab) > 4 and cab[0] == 0xFF and cab[1] & 0xE6 in (0xE2, 0xE0) and cab[2] >> 4 not in (0, 15) and ext in (".mp3", ".mp2", ".aac"):
        r.update(tipo="comum", nome="Som MP3" if ext != ".aac" else "Som AAC", midia="som")
        r["evidencias"].append("quadro MPEG")
        return r
    if any(cab[p:p + 1] == b"\x47" and all(cab[p + passo * i:p + passo * i + 1] == b"\x47" for i in range(1, 5)) for p, passo in ((0, 188), (4, 192))):
        r.update(tipo="comum", nome="Vídeo MPEG-TS", midia="video")
        r["evidencias"].append("pacotes de 188 bytes")
        return r
    if ext in POR_NOME:
        r.update(tipo="comum", nome=POR_NOME[ext][0], midia=POR_NOME[ext][1])
        r["evidencias"].append(f"extensão {ext}")
        return r
    r["evidencias"].append(f"início: {cab[:16].hex(' ')}")
    return r


def _fim(caminho, n):
    with open(caminho, "rb") as f:
        f.seek(max(0, os.path.getsize(caminho) - n))
        return f.read()


def _jogo_no_fim(caminho, tam, r):
    """O jogo colado no fim de um programa (Windows ou Linux): Godot, LÖVE ou PyInstaller."""
    with open(caminho, "rb") as f:
        f.seek(max(0, tam - 70000))
        cauda = f.read()
    if cauda[-4:] == b"GDPC":
        r.update(tipo="godot", nome="Jogo Godot (programa com .pck embutido)", motor_jogo="godot")
        r["evidencias"].append("GDPC no fim do arquivo")
        return r
    if b"MEI\x0c\x0b\x0a\x0b\x0e" in cauda:
        r.update(tipo="pyinstaller", nome="Programa Python empacotado (PyInstaller)")
        r["evidencias"].append("marca MEI do PyInstaller no fim")
        return r
    if b"PK\5\6" in cauda and zipfile.is_zipfile(caminho):
        with zipfile.ZipFile(caminho) as z:
            nomes = set(z.namelist())
        if "main.lua" in nomes or "conf.lua" in nomes:
            r.update(tipo="love", nome="Jogo LÖVE (programa de PC)", motor_jogo="love")
            r["evidencias"].append("main.lua colado no fim do programa")
            return r
    return None


def identificar_zip(caminho, ext):
    with zipfile.ZipFile(caminho) as z:
        nomes = z.namelist()
        conjunto = set(nomes)
        r = {"tipo": "zip", "nome": "Arquivo zip", "motor_jogo": None, "evidencias": []}
        apks = [n for n in nomes if n.lower().endswith(".apk")]
        if "AndroidManifest.xml" in conjunto:
            r.update(tipo="apk", nome="APK Android")
            r["motor_jogo"], ev = motor_do_apk(nomes, lambda n, k: ler_entrada(z, n, k))
        elif apks and ("manifest.json" in conjunto or "info.json" in conjunto or ext in (".xapk", ".apks", ".apkm")
                       or any(os.path.basename(a) == "base.apk" for a in apks)):
            r.update(tipo="xapk" if "manifest.json" in conjunto else "apks",
                     nome="Pacote XAPK" if "manifest.json" in conjunto else "Pacote de APKs divididos (APKS/APKM)")
            todos = []
            leitores = {}
            for a in apks:
                try:
                    interno = zipfile.ZipFile(z.open(a))
                except (zipfile.BadZipFile, OSError, RuntimeError):
                    continue
                for n in interno.namelist():
                    todos.append(n)
                    leitores.setdefault(n, interno)
            r["motor_jogo"], ev = motor_do_apk(todos, lambda n, k: ler_entrada(leitores[n], n, k))
            ev = [f"{len(apks)} APKs dentro"] + ev
            if any(n.endswith(".obb") for n in nomes):
                ev.append("traz OBB")
        elif "base/manifest/AndroidManifest.xml" in conjunto or "BundleConfig.pb" in conjunto:
            r.update(tipo="aab", nome="Android App Bundle (AAB)")
            ev = ["BundleConfig.pb"]
        elif any(n.startswith("Payload/") and ".app/" in n for n in nomes):
            r.update(tipo="ipa", nome="App de iOS (IPA)")
            ev = [next(n for n in nomes if n.startswith("Payload/")).split("/")[1]]
            if any(n.endswith("UnityFramework.framework/UnityFramework") for n in nomes):
                r["motor_jogo"] = "unity_il2cpp"
            elif any(n.endswith("Flutter.framework/Flutter") for n in nomes):
                r["motor_jogo"] = "flutter"
            elif any(n.endswith("main.jsbundle") for n in nomes):
                r["motor_jogo"] = "react_native"
            elif any(n.lower().endswith((".cci", ".ccn")) for n in nomes):
                r["motor_jogo"] = "clickteam"
        elif "META-INF/MANIFEST.MF" in conjunto and any(n.endswith(".class") for n in nomes):
            mf = ler_entrada(z, "META-INF/MANIFEST.MF", 65536)
            if b"MIDlet-1" in mf:
                r.update(tipo="j2me", nome="Jogo ou app de celular antigo (J2ME)")
                ev = ["MIDlet-1 no MANIFEST.MF"]
            else:
                r.update(tipo="jar", nome="Java (JAR)")
                ev = ["META-INF/MANIFEST.MF"]
        elif "main.lua" in conjunto or "conf.lua" in conjunto:
            r.update(tipo="love", nome="Jogo LÖVE (.love)", motor_jogo="love")
            ev = ["main.lua"]
        else:
            doc = documentos.do_zip(nomes, lambda n, k: ler_entrada(z, n, k), ext)
            if doc:
                return {**r, "tipo": "comum", "nome": doc[0], "midia": doc[1], "evidencias": ["documento com zip por dentro"]}
            r["evidencias"] = [f"{len(nomes)} entradas"]
            return _com_palpite(r, nomes, lambda n: ler_entrada(z, n, 1 << 16))
        r["evidencias"] = ev
        return r


def _com_palpite(r, nomes, ler=lambda n: b""):
    """Junta a R o que parece haver lá dentro, pelos nomes."""
    p = palpite(nomes, ler)
    if p:
        r["dentro"] = p[0]
        r["evidencias"].append(f"dentro: {p[1]}")
    return r


def nomes_da_pasta(pasta, limite=50000):
    r = []
    for raiz, dirs, arqs in os.walk(pasta):
        dirs.sort()
        r += [os.path.relpath(os.path.join(raiz, a), pasta).replace(os.sep, "/") for a in sorted(arqs)]
        if len(r) > limite:
            break
    return r


def _nomes_do_tar(caminho, segundos=2):
    """Os primeiros nomes de um .tar, comprimido ou não: ler tudo demoraria num jogo grande."""
    nomes, fim = [], time.time() + segundos
    try:
        with tarfile.open(caminho, "r|*") as t:
            for m in t:
                nomes.append(m.name)
                if time.time() > fim:
                    break
    except (tarfile.TarError, OSError, EOFError, ValueError, struct.error):
        pass
    return nomes


def ler_pe(caminho):
    """Cabeçalho PE: máquina, .NET, fim das seções (o overlay) e se é DLL."""
    with open(caminho, "rb") as f:
        cab = f.read(4096)
        if len(cab) < 0x40:
            return None
        e = u32(cab, 0x3C)
        f.seek(e)
        pe = f.read(24 + 240)
        if pe[:4] != b"PE\0\0":
            return None
        maquina, nsec = u16(pe, 4), u16(pe, 6)
        opt_tam, carac = u16(pe, 20), u16(pe, 22)
        opt = pe[24:]
        magic = u16(opt, 0) if len(opt) >= 2 else 0
        clr = 0
        if magic in (0x10B, 0x20B):
            base = 96 if magic == 0x10B else 112
            ndirs = u32(opt, base - 4) if len(opt) >= base else 0
            if ndirs > 14 and len(opt) >= base + 15 * 8:
                clr = u32(opt, base + 14 * 8)
        f.seek(e + 24 + opt_tam)
        secs = f.read(40 * min(nsec, 96))
        fim = 0
        for i in range(len(secs) // 40):
            tam, ptr = u32(secs, i * 40 + 16), u32(secs, i * 40 + 20)
            fim = max(fim, ptr + tam)
    return {"maquina": {0x14C: "x86", 0x8664: "x64", 0xAA64: "ARM64", 0x1C4: "ARM"}.get(maquina, hex(maquina)),
            "dotnet": clr != 0, "overlay": fim, "dll": bool(carac & 0x2000)}


def identificar_pe(caminho, cab, tam):
    r = {"tipo": "pe", "nome": "Programa de Windows (EXE/DLL)", "motor_jogo": None, "evidencias": []}
    pe = ler_pe(caminho)
    if not pe:
        r["evidencias"].append("MZ sem cabeçalho PE (DOS?)")
        return r
    r["evidencias"].append(f"{'DLL' if pe['dll'] else 'EXE'} {pe['maquina']}")
    abre = windows.abridor(caminho)
    if abre:
        r["nome"] = "Abridor de um jogo em Unreal (Windows)"
        r["evidencias"].append(f"abre {abre[0]}")
        return r
    if pe["dotnet"]:
        r.update(tipo="pe_dotnet", nome="Programa .NET (C#)")
        r["evidencias"].append("cabeçalho CLR (.NET)")
        return r
    with open(caminho, "rb") as f:
        inno = INNO.search(f.read(min(pe["overlay"], 4 << 20)))
        ov = b""
        if 0 < pe["overlay"] < tam:
            f.seek(pe["overlay"])
            ov = f.read(16 << 20)
    if _jogo_no_fim(caminho, tam, r):
        pass
    elif b"PAMU" in ov or b"PAME" in ov:
        r.update(tipo="clickteam", nome="Jogo Clickteam Fusion (EXE)", motor_jogo="clickteam")
        r["evidencias"].append("dados PAMU/PAME depois do programa")
    elif b"NullsoftInst" in ov[:1 << 20]:
        r.update(tipo="instalador", nome="Instalador NSIS")
        r["evidencias"].append("NullsoftInst")
    elif inno or b"Inno Setup" in ov[:1 << 20]:
        r.update(tipo="instalador", nome="Instalador Inno Setup")
        r["evidencias"].append("Inno Setup")
    elif ov[:2] == b"PK" or ov[:6] == b"7z\xbc\xaf\x27\x1c" or ov[:4] == b"Rar!":
        r.update(tipo="instalador", nome="Arquivo autoextraível")
        r["evidencias"].append("arquivo compactado depois do programa")
    return r


def macho_cifrado(caminho):
    """True se o Mach-O (a fatia ARM64) está cifrado, False se não, None se ilegível."""
    try:
        with open(caminho, "rb") as f:
            cab = f.read(4096)
            base = 0
            if cab[:4] == b"\xca\xfe\xba\xbe":
                n = struct.unpack(">I", cab[4:8])[0]
                fatias = [struct.unpack_from(">iiIII", cab, 8 + i * 20) for i in range(min(n, 30))]
                arm64 = [s for s in fatias if s[0] == 0x0100000C]
                base = (arm64 or fatias)[0][2]
                f.seek(base)
                cab = f.read(4096)
            if cab[:4] == b"\xcf\xfa\xed\xfe":
                tam_cab = 32
            elif cab[:4] == b"\xce\xfa\xed\xfe":
                tam_cab = 28
            else:
                return None
            ncmds, sizeof = u32(cab, 16), u32(cab, 20)
            f.seek(base + tam_cab)
            cmds = f.read(min(sizeof, 1 << 20))
        o = 0
        for _ in range(ncmds):
            if o + 8 > len(cmds):
                break
            cmd, tam = u32(cmds, o), u32(cmds, o + 4)
            if cmd in (0x21, 0x2C) and o + 20 <= len(cmds):
                return u32(cmds, o + 16) != 0
            if tam < 8:
                break
            o += tam
        return False
    except (OSError, struct.error, IndexError):
        return None


def rom_n64(cab):
    tipo = cab[:4]
    if tipo == b"\x37\x80\x40\x12":
        cab = bytes(b for i in range(0, 0x40, 2) for b in (cab[i + 1], cab[i]))
    elif tipo == b"\x40\x12\x37\x80":
        cab = b"".join(cab[i:i + 4][::-1] for i in range(0, 0x40, 4))
    titulo = cab[0x20:0x34].decode("ascii", "replace").strip()
    codigo = cab[0x3B:0x3F].decode("ascii", "replace")
    return f'"{titulo}" ({codigo})'


def analisar_pasta(pasta, limite=50000):
    """Os arquivos conhecidos de uma pasta: [(tipo, caminho)]."""
    achados = []
    n = 0
    for raiz, dirs, arqs in os.walk(pasta):
        dirs.sort()
        for a in sorted(arqs):
            n += 1
            if n > limite:
                return achados
            c = os.path.join(raiz, a)
            low = a.lower()
            tipo = None
            if low == "global-metadata.dat":
                tipo = "unity_il2cpp"
            elif low == "assembly-csharp.dll" and os.path.basename(raiz).lower() == "managed":
                tipo = "unity_mono"
            elif low in ("data.win", "game.unx", "game.droid", "game.ios"):
                tipo = "gamemaker"
            elif low.endswith(".pck"):
                tipo = "godot"
            elif low.endswith(".rpa"):
                tipo = "rpa"
            elif low.endswith((".apk", ".xapk", ".apks", ".apkm")):
                tipo = "apk"
            elif low.endswith(".swf"):
                tipo = "swf"
            elif low.endswith((".ccn", ".ccj")):
                tipo = "clickteam"
            elif low.endswith(".exe"):
                tipo = "exe"
            elif low.endswith(".love"):
                tipo = "love"
            elif low.endswith((".z64", ".n64", ".v64")):
                tipo = "n64"
            elif low in ("index.android.bundle", "main.jsbundle"):
                tipo = "bundle_js"
            elif low.endswith(".wwd"):
                tipo = "wwd"
            elif low.endswith(".gpak"):
                tipo = "gpak"
            elif low.endswith((".rgssad", ".rgss2a", ".rgss3a")):
                tipo = "rgss"
            elif low in ("scripts.rxdata", "scripts.rvdata", "scripts.rvdata2"):
                tipo = "rgss_solto"
            elif low.endswith(".hl") or low == "hlboot.dat":
                tipo = "hashlink"
            elif low.endswith((".dir", ".dxr", ".dcr", ".cst", ".cxt", ".cct")):
                tipo = "director"
            elif low.endswith(".xp3"):
                tipo = "novela"
            elif low.endswith(".vpk"):
                tipo = "vpk"
            elif low == "data1.cab":
                tipo = "installshield"
            elif low.endswith((".aab", ".ipa", ".jar", ".asar")):
                tipo = "pacote"
            elif low.endswith((".pak", ".utoc")) and low != "global.utoc":
                tipo = "unreal_pak"
            elif low.endswith((".uasset", ".umap", ".upk", ".utx", ".ukx")):
                tipo = "unreal_pkg"
            elif low.endswith(SONS_JOGO_EXT):
                tipo = "som_jogo"
            if tipo:
                achados.append((tipo, c))
    return achados
