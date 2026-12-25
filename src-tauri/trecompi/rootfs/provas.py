"""Provas: confere cada arquivo pronto por conta própria e compara jeitos de fazer pelo que eles medem.

Quem confere não usa nada de quem fez. A conferência diz que o arquivo está inteiro, no formato e na
arquitetura pedidos. Ela não diz que o programa se comporta igual ao original: isso é a paridade, que só
um teste no aparelho mostra e que o relatório marca como pendente.
"""

import hashlib
import json
import os
import re
import struct
import zipfile
import zlib

import apk

# Alvo de um programa: formato e máquina do cabeçalho.
ALVOS = {
    "linux-arm64": ("elf", 183), "linux-x86_64": ("elf", 62), "android-arm64": ("elf", 183), "android-x86_64": ("elf", 62),
    "windows-x86_64": ("pe", 0x8664), "windows-arm64": ("pe", 0xAA64), "windows-x86": ("pe", 0x14C),
    "macos-arm64": ("macho", 0x0100000C), "macos-x86_64": ("macho", 0x01000007), "wasm32": ("wasm", 0),
}
MAQUINAS = {("elf", 183): "ARM64", ("elf", 62): "x86-64", ("elf", 40): "ARM 32 bits", ("elf", 3): "x86", ("elf", 243): "RISC-V",
            ("elf", 8): "MIPS", ("elf", 21): "PowerPC 64", ("pe", 0x8664): "x86-64", ("pe", 0xAA64): "ARM64", ("pe", 0x14C): "x86",
            ("macho", 0x0100000C): "ARM64", ("macho", 0x01000007): "x86-64", ("wasm", 0): "WebAssembly"}
ABI_ELF = {"arm64-v8a": 183, "armeabi-v7a": 40, "armeabi": 40, "x86_64": 62, "x86": 3, "riscv64": 243}
CABECAS = {".png": (0, b"\x89PNG\r\n\x1a\n"), ".jpg": (0, b"\xff\xd8\xff"), ".gif": (0, b"GIF8"), ".webp": (8, b"WEBP"), ".ogg": (0, b"OggS"),
           ".wav": (8, b"WAVE"), ".webm": (0, b"\x1aE\xdf\xa3"), ".mkv": (0, b"\x1aE\xdf\xa3"), ".mp4": (4, b"ftyp"), ".m4a": (4, b"ftyp"), ".flac": (0, b"fLaC")}
DENTRO = {".docx": ["word/document.xml"], ".xlsx": ["xl/workbook.xml"], ".pptx": ["ppt/presentation.xml"], ".epub": ["mimetype", "META-INF/container.xml"]}
TEXTO_TEM = {".html": "<html", ".svg": "<svg", ".vtt": "webvtt", ".ass": "[script info]"}
ABERTOS = {*DENTRO, *TEXTO_TEM, ".pdf", ".glb", ".stl", ".fbx", ".ttf", ".woff2", ".txt", ".md", ".csv", ".sql", ".obj"}


class Reprovado(Exception):
    """O arquivo pronto não passou na conferência."""


def exigir(ok, motivo):
    if not ok:
        raise Reprovado(motivo)


def sha256(caminho):
    with open(caminho, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def impressao(caminho):
    """SHA-256 de um arquivo; de uma pasta, dos nomes e tamanhos do que há nela."""
    if os.path.isfile(caminho):
        return sha256(caminho)
    h = hashlib.sha256()
    for raiz, pastas, arqs in os.walk(caminho):
        pastas.sort()
        for a in sorted(arqs):
            c = os.path.join(raiz, a)
            try:
                h.update(f"{os.path.relpath(c, caminho)}\0{os.lstat(c).st_size}\n".encode("utf-8", "surrogateescape"))
            except OSError:
                continue
    return h.hexdigest()


# ─── programas ──────────────────────────────────────────────────────────────


def maquina(b):
    """(formato, máquina) pelo cabeçalho, ou None."""
    if len(b) >= 20 and b[:4] == b"\x7fELF" and b[4] in (1, 2) and b[5] in (1, 2):
        return "elf", struct.unpack_from("<H" if b[5] == 1 else ">H", b, 18)[0]
    if len(b) >= 64 and b[:2] == b"MZ":
        o = struct.unpack_from("<I", b, 60)[0]
        if b[o:o + 4] == b"PE\0\0" and len(b) >= o + 6:
            return "pe", struct.unpack_from("<H", b, o + 4)[0]
    if b[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        return "macho", struct.unpack_from("<I", b, 4)[0]
    if b[:8] == b"\0asm\1\0\0\0":
        return "wasm", 0
    return None


def programa(caminho, alvo):
    """Confere um executável ou biblioteca contra o ALVO, sem rodar nada."""
    with open(caminho, "rb") as f:
        b = f.read()
    exigir(len(b) > 32, "o programa saiu vazio")
    formato, cpu = ALVOS[alvo]
    exigir(maquina(b) == (formato, cpu), f"o programa não é {formato.upper()} para {alvo}")
    feito = [f"{formato.upper()} {MAQUINAS[formato, cpu]}"]
    if formato == "elf":
        feito += _elf(b)
    elif formato == "pe":
        feito += _pe(b)
    elif formato == "wasm":
        o, n = 8, 0
        while o < len(b):
            tam, i, passo = 0, o + 1, 0
            while True:
                exigir(i < len(b) and passo < 35, "módulo WebAssembly cortado")
                tam |= (b[i] & 127) << passo
                passo += 7
                i += 1
                if b[i - 1] < 128:
                    break
            exigir(b[o] <= 13 and i + tam <= len(b), "módulo WebAssembly com uma seção que passa do fim")
            o, n = i + tam, n + 1
        feito.append(f"{n} seções inteiras")
    return feito


def _elf(b):
    exigir(b[4] == 2 and b[5] == 1, "o ELF não é de 64 bits")
    tipo, _, _, entrada, ph = struct.unpack_from("<HHIQQ", b, 16)
    tam, n = struct.unpack_from("<HH", b, 54)
    exigir(tam == 56 and 0 < n < 512 and ph + n * tam <= len(b), "tabela de segmentos do ELF cortada")
    dentro = pilha = False
    for i in range(n):
        t, fl, off, end, _, noarq, _, _ = struct.unpack_from("<IIQQQQQQ", b, ph + i * tam)
        exigir(off + noarq <= len(b), "o ELF termina antes do fim de um segmento")
        if t == 1:
            exigir(fl & 3 != 3, "o ELF tem memória que grava e executa ao mesmo tempo")
            dentro |= bool(fl & 1) and end <= entrada < end + noarq
        elif t == 0x6474E551:
            pilha = not fl & 1
    exigir(tipo == 3 or dentro, "o ELF não tem ponto de entrada válido")
    return ["segmentos inteiros"] + (["pilha sem execução"] if pilha else [])


def _pe(b):
    o = struct.unpack_from("<I", b, 60)[0]
    n, opt = struct.unpack_from("<H12xH", b, o + 6)
    sec = o + 24 + opt
    exigir(0 < n <= 96 and sec + n * 40 <= len(b), "tabela de seções do EXE cortada")
    for i in range(n):
        tam, pos = struct.unpack_from("<II", b, sec + i * 40 + 16)
        exigir(not tam or pos + tam <= len(b), "o EXE termina antes do fim de uma seção")
    return ["seções inteiras"]


# ─── pacotes ────────────────────────────────────────────────────────────────


def pacote(caminho, precisa=()):
    """Confere um zip: CRC de tudo, nomes seguros e sem repetição, e o que não pode faltar."""
    with zipfile.ZipFile(caminho) as z:
        nomes = z.namelist()
        exigir(nomes, "o pacote saiu vazio")
        exigir(len(nomes) == len(set(nomes)), "há nomes repetidos no pacote")
        exigir(not any(n.startswith(("/", "\\")) or ".." in n.replace("\\", "/").split("/") for n in nomes), "há um caminho que sai do pacote")
        for p in precisa:
            exigir(p in nomes, f"falta {p} no pacote")
        ruim = z.testzip()
        exigir(not ruim, f"{ruim} está corrompido no pacote")
        return [f"CRC de {len(nomes)} arquivos"]


def _digestos_v2(caminho):
    """[(algoritmo, resumo, assinado, assinaturas, spki)] do bloco v2, e o resumo de verdade do conteúdo."""
    with open(caminho, "rb") as f:
        eocd, dir_ini, fim = apk._fim_do_zip(f)
        f.seek(max(0, dir_ini - 24))
        pe = f.read(24)
        if pe[8:] != b"APK Sig Block 42":
            return None
        ini = dir_ini - 8 - struct.unpack_from("<Q", pe)[0]
        f.seek(ini + 8)
        pares = f.read(dir_ini - 24 - ini - 8)
        v2, o = None, 0
        while o + 12 <= len(pares):
            n, ident = struct.unpack_from("<QI", pares, o)
            if ident == 0x7109871A:
                v2 = pares[o + 12:o + 8 + n]
            o += 8 + n
        if v2 is None:
            return None
        f.seek(0)
        resumos = {}

        def somar(d):
            for h in ("sha256", "sha512"):
                resumos.setdefault(h, []).append(hashlib.new(h, b"\xa5" + apk._pref(d)).digest())
        resta = ini
        while resta:
            d = f.read(min(resta, 1 << 20))
            exigir(d, "o APK está cortado")
            resta -= len(d)
            somar(d)
        f.seek(dir_ini)
        diretorio = f.read(eocd - dir_ini)
        fim = fim[:16] + struct.pack("<I", ini) + fim[20:]
        for parte in (diretorio, fim):
            for i in range(0, len(parte), 1 << 20):
                somar(parte[i:i + (1 << 20)])
        reais = {h: hashlib.new(h, b"\x5a" + struct.pack("<I", len(r)) + b"".join(r)).digest() for h, r in resumos.items()}
    return v2, reais


def _pedacos(b):
    o = 0
    while o + 4 <= len(b):
        n = struct.unpack_from("<I", b, o)[0]
        yield b[o + 4:o + 4 + n]
        o += 4 + n


def assinatura_v2(caminho):
    """Confere a assinatura v2: o resumo do conteúdo e, se for RSA PKCS#1, a assinatura. False se não há v2."""
    r = _digestos_v2(caminho)
    if not r:
        return False
    v2, reais = r
    n = 0
    for signatario in _pedacos(next(_pedacos(v2))):
        assinado, assinaturas, spki = list(_pedacos(signatario))[:3]
        resumos = next(_pedacos(assinado))
        for item in _pedacos(resumos):
            alg = struct.unpack_from("<I", item)[0]
            h = "sha512" if alg in (0x0102, 0x0104, 0x0202) else "sha256"
            if alg in (0x0101, 0x0102, 0x0103, 0x0104, 0x0201, 0x0202, 0x0301):
                exigir(next(_pedacos(item[4:])) == reais[h], "o conteúdo do APK não bate com a assinatura")
                n += 1
        for item in _pedacos(assinaturas):
            if struct.unpack_from("<I", item)[0] == 0x0103:
                _conferir_rsa(assinado, next(_pedacos(item[4:])), spki)
    exigir(n, "a assinatura v2 não traz nenhum resumo conhecido")
    return True


def _conferir_rsa(dados, assinatura, spki):
    # SubjectPublicKeyInfo: o BIT STRING no fim guarda SEQUENCE { n, e }.
    def tlv(b, o):
        n, k = b[o + 1], o + 2
        if n & 0x80:
            q = n & 0x7F
            n, k = int.from_bytes(b[k:k + q], "big"), k + q
        return b[o], b[k:k + n], k + n
    _, corpo, _ = tlv(spki, 0)
    _, _, fim = tlv(corpo, 0)
    _, bits, _ = tlv(corpo, fim)
    _, chave, _ = tlv(bits, 1)
    _, n, meio = tlv(chave, 0)
    _, e, _ = tlv(chave, meio)
    n, e = int.from_bytes(n, "big"), int.from_bytes(e, "big")
    tam = (n.bit_length() + 7) // 8
    m = pow(int.from_bytes(assinatura, "big"), e, n).to_bytes(tam, "big")
    exigir(m.endswith(hashlib.sha256(dados).digest()) and m.startswith(b"\0\x01\xff"), "a assinatura do APK não confere com a chave dele")


def montado(caminho, base):
    """True se o APK recém-montado tem o manifesto e, se BASE tinha código, o código."""
    try:
        with zipfile.ZipFile(caminho) as z, zipfile.ZipFile(base) as o:
            nomes = set(z.namelist())
            return "AndroidManifest.xml" in nomes and ("classes.dex" in nomes or "classes.dex" not in o.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


def aplicativo(caminho, sem_codigo=False):
    """Confere um APK pronto como o Android vai ler: inteiro, assinado, com código e bibliotecas certas."""
    try:
        m = apk.conferir(caminho, sem_codigo)
    except (apk.ErroApk, struct.error, IndexError, KeyError) as x:
        raise Reprovado(str(x) or "manifesto ilegível") from x
    feito = []
    with zipfile.ZipFile(caminho) as z, open(caminho, "rb") as f:
        feito.append(f"CRC de {len(z.namelist())} arquivos")
        dex = [n for n in z.namelist() if re.fullmatch(r"classes\d*\.dex", n)]
        for n in dex:
            d = z.read(n)
            exigir(d[:4] == b"dex\n" and len(d) >= 112 and struct.unpack_from("<I", d, 32)[0] <= len(d), f"{n} não é um DEX inteiro")
        feito.append(f"{len(dex)} DEX" if dex else "só recursos, como o original")
        abis, extrai = set(), m.aplicacao.valor("extractNativeLibs") if m.aplicacao is not None else None
        for i in z.infolist():
            p = i.filename.split("/")
            if len(p) != 3 or p[0] != "lib" or not p[2].endswith(".so"):
                continue
            with z.open(i) as src:
                cab = src.read(64)
            if cab[:4] == b"\x7fELF" and p[1] in ABI_ELF:
                exigir(maquina(cab) == ("elf", ABI_ELF[p[1]]), f"{i.filename} é de outra arquitetura")
                abis.add(p[1])
            if i.compress_type == 0 and extrai in (0, False):
                f.seek(i.header_offset + 26)
                nn, ne = struct.unpack("<HH", f.read(4))
                exigir((i.header_offset + 30 + nn + ne) % 4096 == 0, f"{i.filename} está desalinhado: o Android não o abre de dentro do APK")
        if abis:
            feito.append("bibliotecas " + ", ".join(sorted(abis)))
    if assinatura_v2(caminho):
        feito.append("assinatura v2 confere")
    else:
        exigir(apk.assinado(caminho), "o APK está sem assinatura")
        feito.append("assinatura v1")
    feito.append(f"pacote {m.pacote}")
    return feito


def midia(caminho):
    ext = os.path.splitext(caminho)[1].lower()
    with open(caminho, "rb") as f:
        b = f.read(32)
    if ext == ".mp3":
        exigir(b[:3] == b"ID3" or (len(b) > 1 and b[0] == 255 and b[1] & 224 == 224), "não é um MP3")
    elif ext in CABECAS:
        o, m = CABECAS[ext]
        exigir(b[o:o + len(m)] == m, f"o cabeçalho não é de {ext[1:].upper()}")
    return [f"cabeçalho {ext[1:].upper()}"]


def legenda(caminho):
    """Um .srt: numerado, com texto em cada uma, na ordem em que aparecem."""
    with open(caminho, encoding="utf-8") as f:
        blocos = f.read().strip().split("\n\n")
    antes, comeco, juntas = 0, 0, False
    for i, b in enumerate(blocos, 1):
        n, tempo, *texto = [*b.split("\n"), ""]
        m = re.fullmatch(r"(\d+):(\d\d):(\d\d),(\d{3}) --> (\d+):(\d\d):(\d\d),(\d{3})", tempo)
        exigir(m and n == str(i) and "".join(texto).strip(), f"a legenda {i} está fora do formato")
        h, mi, s, ms, h2, mi2, s2, ms2 = map(int, m.groups())
        de, ate = ((h * 60 + mi) * 60 + s) * 1000 + ms, ((h2 * 60 + mi2) * 60 + s2) * 1000 + ms2
        exigir(comeco <= de < ate, f"a legenda {i} está fora de ordem")
        juntas |= de < antes
        comeco, antes = de, max(antes, ate)
    return [f"{len(blocos)} legenda{'s' * (len(blocos) > 1)}, em ordem" + ("" if juntas else " e sem sobrepor")]


def documento(caminho, ext):
    """O que se sabe de cada formato aberto só pelo arquivo: o cabeçalho, o fim e o que tem de haver dentro."""
    if ext in DENTRO:
        return pacote(caminho, DENTRO[ext])
    tam = os.path.getsize(caminho)
    with open(caminho, "rb") as f:
        b = f.read(4096)
        f.seek(max(0, tam - 2048))
        fim = f.read()
    if ext == ".pdf":
        exigir(b[:5] == b"%PDF-" and b"%%EOF" in fim, "não é um PDF inteiro")
    elif ext == ".glb":
        exigir(b[:4] == b"glTF" and struct.unpack_from("<II", b, 4) == (2, tam), "não é um GLB inteiro")
    elif ext == ".stl":
        exigir(b[:5] == b"solid" and b"endsolid" in fim or tam == 84 + 50 * struct.unpack_from("<I", b, 80)[0] > 84, "não é um STL inteiro")
    elif ext == ".fbx":
        exigir(b[:18] == b"Kaydara FBX Binary", "não é um FBX")
    elif ext == ".ttf":
        exigir(b[:4] in (b"\0\1\0\0", b"true"), "não é uma fonte TrueType")
    elif ext == ".woff2":
        exigir(b[:4] == b"wOF2" and struct.unpack_from(">I", b, 8)[0] == tam, "não é um WOFF2 inteiro")
    else:
        with open(caminho, encoding="utf-8") as f:
            t = f.read()
        exigir(t.strip(), "o texto saiu vazio")
        exigir(TEXTO_TEM.get(ext, "") in t.lower(), f"não é um {ext[1:].upper()}")
        return [f"texto em UTF-8, {len(t)} letras"]
    return [f"{ext[1:].upper()} inteiro"]


def conferir(caminho, alvo=None, sem_codigo=False):
    """Confere um arquivo pronto e devolve o que foi conferido. Levanta Reprovado se não passar."""
    exigir(os.path.isfile(caminho) and not os.path.islink(caminho) and os.path.getsize(caminho), "o arquivo pronto está vazio ou sumiu")
    low = caminho.lower()
    if alvo in ALVOS:
        feito = programa(caminho, alvo)
    elif low.endswith(".apk"):
        feito = aplicativo(caminho, sem_codigo)
    elif low.endswith(".jar"):
        feito = pacote(caminho, ["META-INF/MANIFEST.MF"])
    elif low.endswith((".zip", ".pyz", ".love")):
        feito = pacote(caminho)
    elif low.endswith(".json"):
        with open(caminho, encoding="utf-8") as f:
            json.load(f)
        feito = ["JSON válido"]
    elif low.endswith((".mp3", *CABECAS)):
        feito = midia(caminho)
    elif low.endswith(".srt"):
        feito = legenda(caminho)
    elif os.path.splitext(low)[1] in ABERTOS:
        feito = documento(caminho, os.path.splitext(low)[1])
    else:
        feito = [f"{os.path.getsize(caminho)} bytes"]
    return feito


ERROS = (Reprovado, zipfile.BadZipFile, zlib.error, struct.error, ValueError, EOFError, OSError, StopIteration)


# ─── comparar variantes ─────────────────────────────────────────────────────


def comparar(base, propostas, provar, somar=None):
    """Prova BASE, cada proposta sozinha e a soma das que melhoraram; fica com a de maior nota.

    A ideia vem do Harness² (Google Research, Apache 2.0): duas hipóteses independentes partem do mesmo
    plano, e uma composição junta só o que rendeu. BASE é um dict; PROPOSTAS, {nome: {mudanças}};
    PROVAR(variante) devolve (nota, detalhe) ou levanta um erro esperado. Devolve (variante, provas), com
    variante None se nada passou.
    """
    provas, vistos = [], {}

    def rodar(nome, v):
        k = json.dumps(v, sort_keys=True, default=str)
        if k in vistos:
            return vistos[k]
        try:
            nota, detalhe = provar(v)
            p = {"nome": nome, "variante": v, "ok": True, "nota": nota, "detalhe": detalhe}
        except (Reprovado, ValueError, OSError, RuntimeError) as x:
            p = {"nome": nome, "variante": v, "ok": False, "nota": None, "detalhe": str(x)[:200]}
        provas.append(p)
        vistos[k] = p
        return p
    b = rodar("base", dict(base))
    piso = b["nota"] if b["ok"] else None
    boas = []
    for nome, muda in propostas.items():
        p = rodar(nome, {**base, **muda})
        if p["ok"] and (piso is None or p["nota"] >= piso):
            boas.append((p["nota"], nome, muda))
    if len(boas) > 1:
        junto = dict(base)
        for _, _, muda in sorted(boas, key=lambda t: t[0]):  # a melhor escreve por último
            junto = somar(junto, muda) if somar else {**junto, **muda}
        rodar("soma", junto)
    passaram = [p for p in provas if p["ok"]]
    if not passaram:
        return None, provas
    ordem = {"soma": 0, "base": 1}
    melhor = min(passaram, key=lambda p: (-p["nota"], ordem.get(p["nome"], 2)))
    for p in provas:
        p["escolhida"] = p is melhor
    return melhor["variante"], provas
