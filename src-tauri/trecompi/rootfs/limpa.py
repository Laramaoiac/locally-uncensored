"""Refazer do zero: a ficha do original, um projeto novo e a parede entre os dois.

O original só é lido por fora: tipos, contagens, medidas e durações. Nenhum descompilador roda, e arte, texto, valores
e código dele não vão para a ficha nem para o projeto. A parede compara o projeto com o original e mostra o que passou.
"""

import base64
import collections
import fnmatch
import hashlib
import io
import json
import os
import re
import struct
import zipfile

import formatos
import jogos
import plano
from formatos import u16, u32, u64
from nucleo import Falha, duracao, tamanho_legivel

TIPOS = {
    "imagem": "png jpg jpeg webp gif bmp dds tga ktx astc pvr psd svg ico", "som": "wav ogg mp3 flac opus m4a fsb bank wem bnk xm mod mid it s3m",
    "vídeo": "mp4 webm ogv avi bk2 usm smk mov", "animação": "swf skel atlas ase aseprite fla riv", "modelo 3D": "fbx obj gltf glb dae mesh",
    "fonte": "ttf otf fnt woff woff2", "mapa": "tmx tmj ldtk lvl map wwd", "dados": "json xml yaml yml toml csv tsv txt ini cfg gon plist db sqlite",
    "shader": "glsl vert frag hlsl fx shader vsh fsh shd", "código": "dll exe so dex js py lua rpy rpyc pyc class luac gd gdc cs wasm dylib jar",
    "pacote fechado": "zip pak gpak pck rpa assets bundle obb",
}
DE_EXT = {e: t for t, es in TIPOS.items() for e in es.split()}
MIDIA = ("imagem", "som", "vídeo", "fonte")
TEXTO = set("json xml yaml yml toml csv tsv txt ini cfg gon plist tmx tmj ldtk svg atlas fnt".split())
Item = collections.namedtuple("Item", "nome tamanho abrir")
CABECA, FIM = 1 << 18, 1 << 16
LIMITE_CODIGO, LIMITE_TEXTO, JANELA, MINIMO, LONGO = 256 << 20, 3 << 20, 32, 63, 300


# ─── ler o original no lugar, sem extrair ───────────────────────────────────


class _Fatia(io.RawIOBase):
    def __init__(self, caminho, ini, tam):
        self.f, self.resta = open(caminho, "rb"), tam
        self.f.seek(ini)

    def readable(self):
        return True

    def readinto(self, b):
        n = self.f.readinto(memoryview(b)[:min(len(b), self.resta)])
        self.resta -= n
        return n

    def close(self):
        self.f.close()
        super().close()


def _fatia(caminho, ini, tam):
    return lambda: io.BufferedReader(_Fatia(caminho, ini, tam), 1 << 20)


def _pacote(c):
    """Os itens de dentro de um pacote, ou None se C não é um que se leia no lugar."""
    with open(c, "rb") as f:
        cab = f.read(4)
        f.seek(max(0, os.path.getsize(c) - 4))
        fim = f.read(4)
    try:
        if c.lower().endswith(".gpak"):
            with open(c, "rb") as f:
                indice, o = formatos.indice_gpak(f), f.tell()
            r = []
            for nome, tam in indice:
                r.append(Item(nome, tam, _fatia(c, o, tam)))
                o += tam
            return r
        if b"GDPC" in (cab, fim):
            return [Item(n, tam, _fatia(c, o, tam)) for n, (o, tam, _, _) in formatos.Pck(c).arquivos.items()]
        if cab[:2] == b"PK" and zipfile.is_zipfile(c):
            z = zipfile.ZipFile(c)
            return [Item(i.filename, i.file_size, lambda i=i: z.open(i)) for i in z.infolist() if not i.is_dir() and not i.flag_bits & 1]
    except (formatos.Erro, struct.error, zipfile.BadZipFile, OSError):
        pass
    return None


def itens(alvo):
    """Cada arquivo do original. Numa pasta, os pacotes que dá para ler no lugar contam pelo que têm dentro."""
    if not os.path.isdir(alvo):
        r = _pacote(alvo)
        return r if r is not None else [Item(os.path.basename(alvo), os.path.getsize(alvo), lambda: open(alvo, "rb"))]
    r = []
    for rel, c in jogos.arquivos(alvo):
        dentro = _pacote(c)
        r += [Item(f"{rel}/{i.nome}", i.tamanho, i.abrir) for i in dentro] if dentro is not None else [Item(rel, os.path.getsize(c), lambda c=c: open(c, "rb"))]
    return r


def tipo_de(nome):
    return DE_EXT.get(os.path.splitext(nome)[1][1:].lower(), "outro")


# ─── medir ──────────────────────────────────────────────────────────────────


def medida(b):
    """(largura, altura) pelo cabeçalho, ou None."""
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return formatos.medida_png(b)
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return formatos.medida_webp(b)
    if b[:4] == b"GIF8":
        return u16(b, 6), u16(b, 8)
    if b[:2] == b"BM":
        return u32(b, 18), abs(struct.unpack_from("<i", b, 22)[0])
    if b[:4] == b"DDS ":
        return u32(b, 16), u32(b, 12)
    if b[:2] == b"\xff\xd8":
        o = 2
        while o + 9 < len(b) and b[o] == 0xFF:
            if b[o + 1] in (0xC0, 0xC1, 0xC2):
                return struct.unpack_from(">H", b, o + 7)[0], struct.unpack_from(">H", b, o + 5)[0]
            o += 2 + struct.unpack_from(">H", b, o + 2)[0]
    return None


def segundos(b, fim):
    """A duração de um WAV, OGG ou FLAC, ou None."""
    if b[:4] == b"RIFF" and b[8:12] == b"WAVE":
        o, taxa = 12, 0
        while o + 8 <= len(b):
            t = u32(b, o + 4)
            if b[o:o + 4] == b"fmt ":
                taxa = u32(b, o + 16)
            elif b[o:o + 4] == b"data":
                return t / taxa if taxa else None
            o += 8 + t + (t & 1)
    elif b[:4] == b"OggS":
        i, j = b.find(b"\x01vorbis", 0, 200), fim.rfind(b"OggS")
        taxa = u32(b, i + 12) if i > 0 else 48000 if b"OpusHead" in b[:200] else 0
        return u64(fim, j + 6) / taxa if taxa and 0 <= j <= len(fim) - 14 and u64(fim, j + 6) < 1 << 40 else None
    elif b[:4] == b"fLaC":
        v = int.from_bytes(b[18:26], "big")
        return (v & (1 << 36) - 1) / (v >> 44) if v >> 44 else None
    return None


def filme(b):
    """(versão, largura, altura, quadros por segundo, quadros) de um SWF, ou None."""
    try:
        c = formatos.corpo_swf(b)
        n = c[0] >> 3
        bits, tam = int.from_bytes(c[:17], "big"), 17 * 8
        v = [bits >> tam - 5 - n * (k + 1) & (1 << n) - 1 for k in range(4)]
        o = (5 + 4 * n + 7) // 8
        return b[3], (v[1] - v[0]) // 20, (v[3] - v[2]) // 20, round(u16(c, o) / 256, 2), u16(c, o + 2)
    except (formatos.Erro, formatos.zlib.error, formatos.lzma.LZMAError, IndexError, struct.error, ValueError):
        return None


CAMPOS = {"json": rb'"([A-Za-z_]\w{1,40})"\s*:', "xml": rb"<([A-Za-z_]\w{1,40})|\s([A-Za-z_]\w{1,40})=[\"']"}
CAMPO_LINHA = rb"(?m)^[ \t]*([A-Za-z_]\w{1,40})[ \t]*[:=\s]"


def medir(alvo, dizer=lambda t: None):
    """(ficha, digitais): os fatos do original, e o começo do SHA-256 de cada arquivo dele."""
    lista, digitais = itens(alvo), []
    por, pastas, medidas, sons, filmes = collections.Counter(), collections.Counter(), collections.Counter(), [], collections.Counter()
    bytes_por, bytes_pasta, quadros = collections.Counter(), collections.Counter(), 0
    campos = collections.defaultdict(collections.Counter)
    total, lido, aviso = sum(i.tamanho for i in lista), 0, 1 << 30
    for i in lista:
        t, ext = tipo_de(i.nome), os.path.splitext(i.nome)[1][1:].lower()
        h, cab, fim = hashlib.sha256(), b"", b""
        with i.abrir() as f:
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                h.update(b)
                cab = cab if len(cab) >= CABECA else cab + b[:CABECA - len(cab)]
                fim = (fim + b)[-FIM:]
                lido += len(b)
        if lido > aviso:
            dizer(f"    | {tamanho_legivel(lido)} de {tamanho_legivel(total)}")
            aviso += 1 << 30
        if i.tamanho >= 16:
            digitais.append(h.digest()[:6])
        por[t] += 1
        bytes_por[t] += i.tamanho
        topo = i.nome.replace("\\", "/").split("/")[0] if "/" in i.nome.replace("\\", "/") else ""
        pastas[topo] += 1
        bytes_pasta[topo] += i.tamanho
        try:
            if t == "imagem" and medida(cab):
                medidas[medida(cab)] += 1
            elif t == "som" and segundos(cab, fim) is not None:
                sons.append(segundos(cab, fim))
            elif ext == "swf" and filme(cab):
                v = filme(cab)
                filmes[v[:4]] += 1
                quadros += v[4]
        except (struct.error, IndexError):  # arquivo cortado ou de mentira
            pass
        if t == "dados" and ext in TEXTO and b"\0" not in cab:
            for m in re.finditer(CAMPOS.get(ext, CAMPO_LINHA), cab):
                campos[ext][next(g for g in m.groups() if g)] += 1
    r = {"nome": os.path.basename(alvo.rstrip("/")), "arquivos": len(lista), "bytes": total,
         "tipos": [{"tipo": t, "arquivos": n, "bytes": bytes_por[t]} for t, n in por.most_common()],
         "pastas": [{"pasta": p or "(raiz)", "arquivos": n, "bytes": bytes_pasta[p]} for p, n in pastas.most_common(12)],
         "imagens": {"medidas": [{"largura": a, "altura": b, "quantas": n} for (a, b), n in medidas.most_common(12)], "medidas_diferentes": len(medidas)} if medidas else None,
         "sons": {"medidos": len(sons), "segundos": round(sum(sons), 1), "curtos": sum(s < 3 for s in sons), "longos": sum(s >= 30 for s in sons)} if sons else None,
         "filmes": {"quadros": quadros, "formatos": [{"versao": v, "largura": a, "altura": b, "por_segundo": q, "quantos": n} for (v, a, b, q), n in filmes.most_common(6)]}
         if filmes else None,
         "campos": {e: [k.decode() for k, n in c.most_common(40) if n >= 5] for e, c in sorted(campos.items()) if c and c.most_common(1)[0][1] >= 5}}
    return r, digitais


# ─── escrever a ficha e o projeto ───────────────────────────────────────────


def tabela(cab, linhas):
    linhas = [cab] + [[str(c) for c in x] for x in linhas]
    larg = [max(len(x[k]) for x in linhas) for k in range(len(cab))]
    L = ["| " + " | ".join(c.ljust(n) for c, n in zip(x, larg)) + " |" for x in linhas]
    return "\n".join([L[0], "|" + "|".join("-" * (n + 2) for n in larg) + "|"] + L[1:])


def ficha_md(d):
    tm = tamanho_legivel
    L = [f"# Ficha de {d['nome']}", "", "Medida por fora: nenhum código foi aberto e nada do original foi copiado para cá.", "",
         f"- {d['arquivos']} arquivos, {tm(d['bytes'])}", f"- Reconhecido como: {d['reconhecido']}"]
    if d.get("bibliotecas"):
        L.append(f"- Bibliotecas do sistema que o programa pede: {', '.join(d['bibliotecas'])}")
    L += ["", "## Do que é feito", "", tabela(["Tipo", "Arquivos", "Tamanho"], [(t["tipo"], t["arquivos"], tm(t["bytes"])) for t in d["tipos"]]),
          "", tabela(["Pasta", "Arquivos", "Tamanho"], [(t["pasta"], t["arquivos"], tm(t["bytes"])) for t in d["pastas"]])]
    if d["imagens"]:
        L += ["", "## Imagens", "", tabela(["Medida", "Quantas"], [(f"{m['largura']}x{m['altura']}", m["quantas"]) for m in d["imagens"]["medidas"]]), "",
              f"Medidas diferentes ao todo: {d['imagens']['medidas_diferentes']}."]
    if d["sons"]:
        s = d["sons"]
        L += ["", "## Sons", "", f"Medidos: {s['medidos']}, {duracao(s['segundos'])} ao todo. Com menos de 3 segundos (efeitos): {s['curtos']}. Com 30 segundos ou mais (músicas e falas): {s['longos']}."]
    if d["filmes"]:
        L += ["", "## Animações SWF", "", f"{d['filmes']['quadros']} quadros ao todo.", "", tabela(
            ["Palco", "Quadros por segundo", "Versão", "Quantos"], [(f"{f['largura']}x{f['altura']}", f["por_segundo"], f["versao"], f["quantos"]) for f in d["filmes"]["formatos"]])]
    if d["campos"]:
        L += ["", "## Campos dos arquivos de dados", "", "Servem para um leitor abrir, com o jogo rodando, a cópia de quem joga. O projeto novo não precisa usar estes nomes.", ""]
        L += [f"- `.{e}`: {', '.join(v)}" for e, v in d["campos"].items()]
    return "\n".join(L) + "\n"


def escrever(pasta, alvo, ident, dizer=lambda t: None):
    """ficha/ e projeto/ em PASTA. Devolve os fatos."""
    d, digitais = medir(alvo, dizer)
    d["reconhecido"] = " · ".join([ident["nome"]] + [x for x in [ident.get("motor_nome")] if x] + [e[8:] for e in ident["evidencias"] if e.startswith("dentro: ")])
    exe = [c for c in ([alvo] if os.path.isfile(alvo) else (c for _, c in jogos.arquivos(alvo))) if c.lower().endswith((".exe", ".so"))]
    d["bibliotecas"] = sorted(set(plano.dependencias(max(exe, key=os.path.getsize))[1]), key=str.lower)[:60] if exe else []
    def por(rel, t):
        c = os.path.join(pasta, rel)
        os.makedirs(os.path.dirname(c), exist_ok=True)
        with open(c, "w", encoding="utf-8") as f:
            f.write(t)
    por("ficha/FICHA.md", ficha_md(d))
    por("ficha/ficha.json", json.dumps(d, ensure_ascii=False, indent=1))
    por("ficha/OBSERVAR.md", OBSERVAR)
    por("ficha/REGRAS.md", REGRAS)
    for n, t in PROJETO.items():
        por("projeto/" + n, t)
    por("projeto/limpa.json", json.dumps({"original": os.path.abspath(alvo), "arquivos": d["arquivos"], "livres": [],
                                          "digitais": base64.b64encode(b"".join(digitais)).decode()}, ensure_ascii=False))
    return d


# ─── a parede ───────────────────────────────────────────────────────────────

MARCAS = [(r"\bsub_1[0-9A-Fa-f]{8,}\b|\bloc_1[0-9A-Fa-f]{8,}\b", "nome que o IDA dá a código sem símbolos"), (r"\b(FUN|DAT|LAB|PTR)_[0-9a-f]{8,}\b|\bundefined[1248]\b", "saída do Ghidra"),
          (r"\bL_[0-9A-F]{12}\b|/\* 0001[0-9A-F]{8}:", "tradução feita pelo recompilador"), (r"/\* renamed from: |JADX (WARN|INFO|DEBUG)", "saída do jadx"),
          (r"// Token: 0x0[0-9A-F]{7}|// RVA: 0x", "saída de um descompilador de C#"), (r"(?m)^\s*\.(method|locals|registers) ", "smali")]
COMUM = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
# O que toda página e todo programa têm: não conta como trecho copiado, a não ser em trecho LONGO.
DE_PAGINA = rb"html|head|body|meta|link|script|style|title|canvas|div|span|p|a|br|hr|h[1-6]|ul|ol|li|button|input|label|form|img|svg|g|section|header|footer|main|nav|table|tr|t[dh]"
DE_TODOS = re.compile(rb"""<!doctype[^<>]*>|<\?xml[^<>]*>|([-=*_~\#]|\xe2\x94\x80){8,}|</?(""" + DE_PAGINA + rb""")(\s[^<>]*)?>|^[ \t]*(import|export|from|require|using|package|\#include)\b[^\n]*
    |(//|/\*|\#|<!--)[ \t]*(eslint|prettier|tslint|@ts-|noqa|pylint|global)[^\n]*|[\w-]+[ \t]*:[ \t]*[^;:{}"'\n]{1,80};|["']use\ (strict|client)["'];?""", re.I | re.M | re.X)
CONFIGURACAO = re.compile(r"(^|/)(package(-lock)?|tsconfig[^/]*|jsconfig|composer|capacitor\.config)\.json$|\.config\.[cm]?[jt]s$|(^|/)\.[^/]+$|\.lock$")
FORA_PROJETO = re.compile(r"^limpa\.json$|(^|/)(node_modules|\.git|\.trabalho)/")


def conferir(projeto, original=None):
    """{achados: [(arquivo, o quê)], cobertura: [frases]}. Compara o PROJETO (pasta, zip ou APK) com o ORIGINAL; sem ele, com o que o limpa.json diz."""
    marca, d = os.path.join(projeto, "limpa.json"), {}
    if os.path.isfile(marca):
        with open(marca, encoding="utf-8") as f:
            d = json.load(f)
    b = base64.b64decode(d.get("digitais", ""))
    digitais, livres = {b[i:i + 6] for i in range(0, len(b), 6)}, d.get("livres", [])
    if original:
        ficha, agora = medir(original)
        digitais.update(agora)
        d["arquivos"] = ficha["arquivos"]
    original = original or d["original"]
    achados, cobertura, textos, pulados, total = [], [], [], [], 0
    arqs = [i for i in itens(projeto) if not FORA_PROJETO.search(i.nome)]
    postos = [i.nome for i in arqs if any(fnmatch.fnmatch(i.nome, p) for p in livres)]
    for rel, _, abrir in arqs:
        if rel in postos:
            continue
        with abrir() as f:
            b = f.read()
        if len(b) >= 16 and hashlib.sha256(b).digest()[:6] in digitais:
            achados.append((rel, "arquivo igual, byte a byte, a um do original"))
            continue
        if b"\0" in b[:4096] or not b or CONFIGURACAO.search(rel):
            continue
        if len(b) + total > LIMITE_TEXTO:
            pulados.append(rel)
            continue
        total += len(b)
        textos.append((rel, b))
        t = b.decode("utf-8", "replace")
        for r, nome in MARCAS:
            m = re.search(r, t)
            if m:
                achados.append((rel, f"linha {t.count(chr(10), 0, m.start()) + 1}: {nome} ({m[0].strip()[:40]})"))
    cobertura.append(f"{len(arqs) - len(postos)} arquivos do projeto comparados inteiros com os {d['arquivos']} do original")
    if os.path.exists(original):
        lidos, faltou = _trechos(textos, original, achados)
        cobertura.append(f"{len(textos)} arquivos de texto comparados trecho a trecho com {tamanho_legivel(lidos)} de código e dados do original")
        if faltou:
            cobertura.append(f"{faltou} arquivos do original ficaram sem comparação de trechos: passou de {tamanho_legivel(LIMITE_CODIGO)}")
    else:
        cobertura.append(f"não achei o original em {original}: não comparei trechos de texto")
    if pulados:
        cobertura.append(f"grandes demais para comparar por trecho: {', '.join(pulados[:5])}")
    if postos:
        cobertura.append(f"marcados como livres em limpa.json, não comparados: {', '.join(postos[:5])}")
    cobertura.append("imagem ou som regravado, redesenhado por cima ou traduzido não aparece aqui: isso é com você")
    return {"achados": achados, "cobertura": cobertura}


def _junta(b):
    return len(b" ".join(b.split()))


def _estende(b, o, p, q, passo):
    """Quantos bytes iguais há em B a partir de P e em O a partir de Q, andando para a frente (1) ou para trás (-1)."""
    n = 0
    for bloco in (4096, 64, 1):
        while True:
            x, y = (b[p + n:p + n + bloco], o[q + n:q + n + bloco]) if passo > 0 else (b[max(0, p - n - bloco):p - n], o[max(0, q - n - bloco):q - n])
            if len(x) < bloco or x != y:
                break
            n += bloco
    return n


def _trechos(textos, original, achados):
    """Procura trechos iguais: um de MINIMO bytes ou mais contém um bloco inteiro de JANELA bytes do original. Conta o trecho com
    MINIMO letras além do que toda página tem, ou com LONGO letras de qualquer coisa."""
    modelo = "\n".join(PROJETO.values()).encode()
    textos = [(rel, b, DE_TODOS.sub(lambda m: b"\0" * len(m[0]), b), []) for rel, b in textos]
    janelas = set()
    for _, b, _, _ in textos:
        janelas.update(b[i:i + JANELA] for i in range(len(b) - JANELA + 1))
    lidos, faltou, vistos = 0, 0, set()
    if not janelas:
        return 0, 0
    for i in sorted(itens(original), key=lambda i: tipo_de(i.nome) not in ("dados", "código", "shader")):
        if tipo_de(i.nome) in MIDIA or i.tamanho < MINIMO:
            continue
        if lidos + i.tamanho > LIMITE_CODIGO:
            faltou += 1
            continue
        with i.abrir() as f:
            o = f.read()
        lidos += len(o)
        for n, (w,) in enumerate(struct.iter_unpack(f"{JANELA}s", o[:len(o) - len(o) % JANELA])):
            if w not in janelas or len(set(w)) < 8 or w in COMUM or w in modelo:
                continue
            for rel, b, util, feitos in textos:
                p, q = b.find(w), n * JANELA
                if p < 0 or any(x <= p < y for x, y in feitos):
                    continue
                ini, fim = p - _estende(b, o, p, q, -1), p + _estende(b, o, p, q, 1)
                if _junta(util[ini:fim].replace(b"\0", b" ")) < MINIMO and _junta(b[ini:fim]) < LONGO:
                    continue
                feitos.append((ini, fim))
                igual = b[ini:fim]
                linha = b.count(b"\n", 0, ini + len(igual) - len(igual.lstrip())) + 1
                if (rel, linha) not in vistos and len(vistos) < 200:
                    vistos.add((rel, linha))
                    achados.append((rel, f"linha {linha}: {len(igual.strip())} letras seguidas iguais às do original"))
    return lidos, faltou


SAIDAS = ("Refaça o que foi apontado a partir da ficha e do que você observou jogando. Se o arquivo for de terceiros e livre para usar (uma biblioteca, uma fonte), "
          'ponha o nome dele em "livres", no limpa.json do projeto.')


class Limpa:
    """A parte do Motor que faz o "Refazer do zero"."""

    def do_zero(self, original=None):
        def fazer():
            d = escrever(self.saida, original or self.alvo, self.ident, self.dizer)
            return f"medi {d['arquivos']} arquivos por fora ({tamanho_legivel(d['bytes'])}); nenhum código aberto"
        if self.interna("ficha", "Medir o original por fora e criar o projeto novo", fazer, saida="projeto", principal=True):
            self.rendeu("limpa", "ficha", "projeto")
            self.proximo("Jogue o original e preencha ficha/OBSERVAR.md com as suas palavras: regras, telas, ritmo. É daí que sai o jogo novo.")
            self.proximo("Escreva o jogo em projeto/ (as regras em regras.js, as cenas em jogo.js). Ele já abre: rode o motor na pasta projeto e peça APK.")
            self.proximo("Ao virar APK ou página, o motor confere a parede sozinho e para se algo do original tiver passado para o projeto.")

    def parede(self, raiz):
        """Projeto do "Refazer do zero" só vira APK ou página se nada do original passou para ele."""
        if not os.path.isfile(os.path.join(raiz, "limpa.json")):
            return True

        def olhar():
            r = conferir(raiz)
            if r["achados"]:
                raise Falha("; ".join(f"{a}: {o}" for a, o in r["achados"][:12]) + (f" e mais {len(r['achados']) - 12}" if len(r["achados"]) > 12 else ""))
            return "nada do original no projeto. " + "; ".join(r["cobertura"])
        ok = self.interna("parede", "Conferir se algo do original passou para o projeto", olhar, principal=True)
        if not ok:
            self.manual(SAIDAS)
        return ok


def comando(argv):
    """motor conferir PROJETO [ORIGINAL]"""
    if not (len(argv) == 1 and os.path.isfile(os.path.join(argv[0], "limpa.json")) or len(argv) == 2 and all(map(os.path.exists, argv))):
        print("uso: motor conferir PROJETO [ORIGINAL]\n     PROJETO é a pasta feita pelo \"Refazer do zero\"; com ORIGINAL, pode ser qualquer pasta, zip ou APK")
        return 2
    r = conferir(*argv)
    for a, o in r["achados"]:
        print(f"  {a}: {o}")
    print("\n".join(f"  - {c}" for c in r["cobertura"]))
    print("LIMPO: nada do original no projeto." if not r["achados"] else f"{len(r['achados'])} achados. {SAIDAS}")
    return 1 if r["achados"] else 0


# ─── o que vai escrito para a ficha e para o projeto ────────────────────────

OBSERVAR = r'''# O que observar jogando

Escreva com as suas palavras. Não cole texto, imagem nem número tirado dos arquivos: só o que se vê e se ouve na tela.

## Uma partida, do começo ao fim
O que a pessoa faz no primeiro minuto? E em meia hora? O que faz querer continuar?

## Telas
Para cada tela: o que mostra, o que dá para tocar, para onde leva.

## Regras
Para cada regra: o que entra, o que sai, quando vale. Ex.: "quem anda não ataca no mesmo turno".

## Números que dá para ver
Contados na tela: quantos por equipe, quantos turnos, quanto tempo.

## Sensação
Ritmo, tamanho dos textos, sons que marcam acerto e erro.

## O que muda no jogo novo
Nome, personagens, história, desenho e som: tudo seu. O que você faria diferente?
'''

REGRAS = r'''# A parede

| Pode passar para o projeto                          | Não pode                                                   |
|-----------------------------------------------------|------------------------------------------------------------|
| O que está na ficha: contagens, medidas, durações   | Código aberto, descompilado ou traduzido do original       |
| O que você observou jogando, com as suas palavras   | Imagem, som, fonte ou animação, mesmo redesenhada por cima |
| Ideias de regra: turnos, tabuleiro, herança         | Textos, nomes, personagens e história                      |
| O formato dos arquivos, para ler a cópia de alguém  | Tabelas de valores copiadas dos arquivos                   |

1. Quem escreve em `projeto/` não abre o original por dentro. Trabalhando com mais gente, separe: uma pessoa preenche a ficha, outra escreve.
2. A parede roda sozinha antes do APK e da página, e a qualquer hora com `motor conferir projeto`.
3. Ela acha arquivo igual, trecho igual e marca de descompilador. No teste da Mesa, achou 91 de cada 100 trechos copiados de 150 letras e 97 de cada 100 de 300;
   cópia menor que 63 letras, imagem redesenhada por cima, tradução e som regravado ela não acha.
'''

PROJETO = {
    "index.html": r'''<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<title>Jogo novo</title>
<style>html,body{margin:0;height:100%;background:#1d1a26;overflow:hidden}canvas{display:block;width:100vw;height:100vh;touch-action:none}</style>
</head>
<body>
<canvas id="tela"></canvas>
<script src="base.js"></script>
<script src="regras.js"></script>
<script src="jogo.js"></script>
</body>
</html>
''',
    "regras.js": r'''"use strict";
/* regras.js: os números do SEU jogo, decididos por você. Nada aqui vem do original. */
const REGRAS = {
  nome: "Jogo novo",
  tabuleiro: { colunas: 6, linhas: 8 },
  passos: 3,                                        // casas que a peça anda por turno
  vida: 5,
  inimigos: 3,
  dano: 2,
};
''',
    "jogo.js": r'''"use strict";
/* jogo.js: as cenas. Este exemplo já se joga: ande, encoste nos inimigos para atacar, limpe o tabuleiro. Troque pelo seu. */

const Titulo = {
  desenha(g) {
    texto(g, REGRAS.nome, Tela.l / 2, Tela.a * 0.32, 48, Cores.destaque, "center", 700);
    botao(g, Tela.l / 2 - 120, Tela.a * 0.55, 240, 64, "Jogar", () => vaiPara(Tabuleiro));
    botao(g, Tela.l / 2 - 120, Tela.a * 0.55 + 80, 240, 48, Som.mudo ? "Som desligado" : "Som ligado", () => { Som.mudo = !Som.mudo; }, { tam: 18 });
  },
};

const Tabuleiro = {
  entra() {
    const r = sorteio(Date.now()), { colunas, linhas } = REGRAS.tabuleiro;
    this.eu = { c: 0, l: linhas - 1, vida: REGRAS.vida }; this.fim = null; this.inimigos = [];
    while (this.inimigos.length < REGRAS.inimigos) {
      const n = { c: r.ate(colunas), l: r.ate(linhas - 3), vida: 3 };
      if (!this.inimigos.some(i => i.c === n.c && i.l === n.l)) this.inimigos.push(n);
    }
  },
  dist(a, b) { return Math.abs(a.c - b.c) + Math.abs(a.l - b.l); },
  jogar(c, l) {
    const alvo = this.inimigos.find(i => i.c === c && i.l === l), casa = { c, l };
    if (alvo) {
      if (this.dist(this.eu, alvo) > 1) return;
      alvo.vida -= REGRAS.dano; tom(180, 0.12, "square", 0.1, 70);
      this.inimigos = this.inimigos.filter(i => i.vida > 0);
    } else {
      const d = this.dist(this.eu, casa);
      if (!d || d > REGRAS.passos) return;
      this.eu.c = c; this.eu.l = l;
    }
    for (const i of this.inimigos) {                // a vez deles: um passo para perto, ou um ataque
      if (this.dist(i, this.eu) === 1) { this.eu.vida--; tom(120, 0.15, "sawtooth", 0.1, 60); continue; }
      const passos = [[1, 0], [-1, 0], [0, 1], [0, -1]].map(([x, y]) => ({ c: i.c + x, l: i.l + y }))
        .filter(p => !this.inimigos.some(o => o.c === p.c && o.l === p.l) && this.dist(p, this.eu) > 0);
      passos.sort((a, b) => this.dist(a, this.eu) - this.dist(b, this.eu));
      if (passos[0] && this.dist(passos[0], this.eu) < this.dist(i, this.eu)) { i.c = passos[0].c; i.l = passos[0].l; }
    }
    if (!this.inimigos.length) this.fim = "Você limpou o tabuleiro!"; else if (this.eu.vida <= 0) this.fim = "Fim. Tente outro caminho.";
  },
  desenha(g) {
    const { colunas, linhas } = REGRAS.tabuleiro, t = Math.min((Tela.l - 40) / colunas, (Tela.a - 190) / linhas), x0 = (Tela.l - t * colunas) / 2, y0 = 80;
    texto(g, "Vida " + Math.max(0, this.eu.vida), 24, 42, 24, Cores.bom); texto(g, "Inimigos " + this.inimigos.length, Tela.l - 24, 42, 24, Cores.ruim, "right");
    for (let l = 0; l < linhas; l++) for (let c = 0; c < colunas; c++) {
      const perto = !this.fim && this.dist(this.eu, { c, l }) <= REGRAS.passos;
      caixa(g, x0 + c * t + 2, y0 + l * t + 2, t - 4, t - 4, 8, perto ? "#38314a" : "#262133");
      if (!this.fim) area(x0 + c * t, y0 + l * t, t, t, () => this.jogar(c, l));
    }
    const peca = (p, cor) => { g.beginPath(); g.arc(x0 + (p.c + .5) * t, y0 + (p.l + .5) * t, t * .32, 0, 7); g.fillStyle = cor; g.fill(); texto(g, String(Math.max(0, p.vida)), x0 + (p.c + .5) * t, y0 + (p.l + .5) * t, t * .34, "#1d1a26", "center", 700); };
    this.inimigos.forEach(i => peca(i, Cores.ruim)); peca(this.eu, Cores.destaque);
    if (this.fim) texto(g, this.fim, Tela.l / 2, Tela.a - 84, 24, Cores.texto, "center", 600);
    botao(g, Tela.l / 2 - 110, Tela.a - 60, 220, 48, this.fim ? "Jogar de novo" : "Recomeçar", () => vaiPara(Tabuleiro), { tam: 18 });
  },
  volta() { vaiPara(Titulo); },
};

document.title = REGRAS.nome;
comecar(Titulo);
''',
    "base.js": r'''"use strict";
/* base.js: tela, toque, cenas, botões, som e gravação. Sem imagem e sem som de fora: tudo é desenhado e sintetizado aqui. */

const Tela = { c: null, g: null, l: 540, a: 960, deitada: false, escala: 1, t: 0 };
const Cores = { fundo: "#1d1a26", painel: "#2c2738", borda: "#4a4260", texto: "#f4efe6", fraco: "#a89fb8", destaque: "#f2b34c", bom: "#7ccf8a", ruim: "#e8665a" };

function ajustarTela() {
  const c = Tela.c, larg = Math.max(1, innerWidth), alt = Math.max(1, innerHeight), dpr = Math.min(devicePixelRatio || 1, 2);
  c.width = Math.round(larg * dpr); c.height = Math.round(alt * dpr);
  Tela.deitada = larg > alt;
  const s = Math.min(larg, alt) / 540;              // o lado curto vale sempre 540 unidades
  Tela.l = larg / s; Tela.a = alt / s; Tela.escala = s * dpr;
}

/* ---- cenas: { entra(dados), quadro(dt), desenha(g), toque(x, y), arrasta(dx, dy), volta() } ---- */
const Cena = { atual: null, prox: null, dados: null, veu: 0, saindo: false };
function vaiPara(cena, dados) { if (Cena.saindo) return; Cena.prox = cena; Cena.dados = dados; Cena.saindo = true; }
function trocar() {
  Cena.atual = Cena.prox; Cena.prox = null; Cena.saindo = false; Botoes.length = 0; Rolagem.y = 0;
  if (Cena.atual.entra) Cena.atual.entra(Cena.dados);
}

/* ---- desenho ---- */
function caixa(g, x, y, l, a, r, cor, borda) {
  g.beginPath(); g.roundRect ? g.roundRect(x, y, l, a, r) : g.rect(x, y, l, a);
  if (cor) { g.fillStyle = cor; g.fill(); }
  if (borda) { g.strokeStyle = borda; g.lineWidth = 2; g.stroke(); }
}
function texto(g, s, x, y, tam, cor, onde, peso) {
  g.font = (peso || 500) + " " + tam + "px system-ui, Roboto, sans-serif"; g.textAlign = onde || "left"; g.textBaseline = "middle";
  g.fillStyle = cor || Cores.texto; g.fillText(s, x, y);
}
/* quebra em linhas; devolve o y de baixo */
function paragrafo(g, s, x, y, larg, tam, cor, onde) {
  g.font = "500 " + tam + "px system-ui, Roboto, sans-serif";
  for (const bloco of s.split("\n")) {
    let linha = "";
    for (const p of bloco.split(" ")) {
      const t = linha ? linha + " " + p : p;
      if (g.measureText(t).width > larg && linha) { texto(g, linha, x, y, tam, cor, onde); y += tam * 1.35; linha = p; } else linha = t;
    }
    texto(g, linha, x, y, tam, cor, onde); y += tam * 1.35;
  }
  return y;
}

/* ---- botões: a cena chama botao() a cada quadro; o toque procura no que foi desenhado por último ---- */
const Botoes = [];
let apertado = null;
function area(x, y, l, a, acao, s) { Botoes.push({ x, y, l, a, acao, s }); }
function botao(g, x, y, l, a, s, acao, o) {
  o = o || {};
  const desce = apertado && !o.fora && apertado.x === x && apertado.y === y ? 2 : 0;
  caixa(g, x, y + desce, l, a, 12, o.fora ? "#26222f" : o.cor || Cores.painel, o.marcado ? Cores.destaque : Cores.borda);
  texto(g, s, x + l / 2, y + a / 2 + desce, o.tam || 20, o.fora ? "#6b6379" : o.corTexto || Cores.texto, "center", 600);
  if (!o.fora) area(x, y, l, a, acao, s);
}

/* ---- som: um tom curto por acontecimento ---- */
const Som = { ctx: null, mudo: false };
function tom(freq, dur, tipo, vol, ate, atraso) {
  if (Som.mudo || !Som.ctx) return;
  const t = Som.ctx.currentTime + (atraso || 0), o = Som.ctx.createOscillator(), v = Som.ctx.createGain();
  o.type = tipo || "sine"; o.frequency.setValueAtTime(freq, t);
  if (ate) o.frequency.exponentialRampToValueAtTime(ate, t + dur);
  v.gain.setValueAtTime(vol || 0.12, t); v.gain.exponentialRampToValueAtTime(0.0001, t + dur);
  o.connect(v); v.connect(Som.ctx.destination); o.start(t); o.stop(t + dur + 0.02);
}

/* ---- sorteio com semente: a mesma semente dá sempre o mesmo jogo ---- */
function sorteio(semente) {
  let e = semente >>> 0;
  const r = () => { e = (e + 0x6D2B79F5) >>> 0; let t = Math.imul(e ^ e >>> 15, 1 | e); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  r.ate = n => Math.floor(r() * n);                 // 0 .. n-1
  r.um = lista => lista[Math.floor(r() * lista.length)];
  r.estado = () => e;
  return r;
}

/* ---- gravação ---- */
const Gravacao = {
  por(nome, dados) { try { localStorage.setItem(nome, JSON.stringify(dados)); return true; } catch (_) { return false; } },
  ler(nome) { try { return JSON.parse(localStorage.getItem(nome)); } catch (_) { return null; } },
  apagar(nome) { try { localStorage.removeItem(nome); } catch (_) { /* sem armazenamento */ } },
};

/* ---- toque e mouse ---- */
const Rolagem = { y: 0, fim: 0 };                   // cena com lista comprida: desenhe em y - Rolagem.y e diga Rolagem.fim
let dedo = null;
function ponto(e) { const s = Tela.escala / Math.min(devicePixelRatio || 1, 2); return [e.clientX / s, e.clientY / s]; }
function desceu(e) {
  if (!Som.ctx && window.AudioContext) try { Som.ctx = new AudioContext(); } catch (_) { /* aparelho sem som */ }
  if (Som.ctx && Som.ctx.state === "suspended") Som.ctx.resume();
  const [x, y] = ponto(e); dedo = { x, y, x0: x, y0: y, andou: false, id: e.pointerId };
  apertado = achar(x, y);
}
function moveu(e) {
  if (!dedo || e.pointerId !== dedo.id) return;
  const [x, y] = ponto(e), dx = x - dedo.x, dy = y - dedo.y;
  if (Math.hypot(x - dedo.x0, y - dedo.y0) > 14) { dedo.andou = true; apertado = null; }
  dedo.x = x; dedo.y = y;
  if (!dedo.andou) return;
  Rolagem.y = Math.max(0, Math.min(Rolagem.fim, Rolagem.y - dy));
  if (Cena.atual && Cena.atual.arrasta) Cena.atual.arrasta(dx, dy);
}
function subiu(e) {
  if (!dedo || e.pointerId !== dedo.id) return;
  const d = dedo, b = achar(d.x, d.y); dedo = null; apertado = null;
  if (d.andou || Cena.saindo) return;
  if (b) { tom(520, 0.06, "triangle", 0.08); b.acao(d.x - b.x, d.y - b.y); } else if (Cena.atual && Cena.atual.toque) Cena.atual.toque(d.x, d.y);
}
function achar(x, y) { for (let i = Botoes.length - 1; i >= 0; i--) { const b = Botoes[i]; if (x >= b.x && x <= b.x + b.l && y >= b.y && y <= b.y + b.a) return b; } return null; }

/* ---- laço ---- */
function comecar(cena, dados) {
  Tela.c = document.getElementById("tela"); Tela.g = Tela.c.getContext("2d");
  ajustarTela(); addEventListener("resize", ajustarTela);
  Tela.c.addEventListener("pointerdown", desceu); addEventListener("pointermove", moveu); addEventListener("pointerup", subiu);
  addEventListener("pointercancel", () => { dedo = null; apertado = null; });
  Tela.c.addEventListener("wheel", e => { Rolagem.y = Math.max(0, Math.min(Rolagem.fim, Rolagem.y + e.deltaY)); }, { passive: true });
  // o botão Voltar do Android chega aqui como Esc
  addEventListener("keydown", e => { if (e.key === "Escape" && !Cena.saindo && Cena.atual && Cena.atual.volta && Cena.atual.volta() !== false) e.preventDefault(); });
  Cena.prox = cena; Cena.dados = dados; trocar();
  let antes = performance.now();
  const passo = agora => {
    const dt = Math.min(0.05, (agora - antes) / 1000); antes = agora; Tela.t += dt;
    if (Cena.saindo) { Cena.veu = Math.min(1, Cena.veu + dt * 7); if (Cena.veu === 1) trocar(); } else Cena.veu = Math.max(0, Cena.veu - dt * 7);
    if (Cena.atual.quadro) Cena.atual.quadro(dt);
    const g = Tela.g; Botoes.length = 0; Rolagem.fim = 0;
    g.setTransform(Tela.escala, 0, 0, Tela.escala, 0, 0); g.fillStyle = Cores.fundo; g.fillRect(0, 0, Tela.l, Tela.a);
    Cena.atual.desenha(g); Rolagem.y = Math.min(Rolagem.y, Rolagem.fim);
    if (Cena.veu > 0) { g.globalAlpha = Cena.veu; g.fillStyle = Cores.fundo; g.fillRect(0, 0, Tela.l, Tela.a); g.globalAlpha = 1; }
    requestAnimationFrame(passo);
  };
  requestAnimationFrame(passo);
}
if (typeof module !== "undefined") module.exports = { sorteio };
''',
    "leitor.js": r'''"use strict";
/* leitor.js: abre, com o jogo rodando, o pacote da cópia de quem joga (.gpak ou .zip). Nada dele fica no projeto.
   Para usar: <script src="leitor.js"> no index.html e, num toque, const p = await escolherPacote(); depois await p.ler("nome"). */
function escolherPacote() {
  return new Promise((ok, erro) => {
    const e = document.createElement("input"); e.type = "file";
    e.onchange = () => e.files[0] ? abrirPacote(e.files[0]).then(ok, erro) : erro(new Error("nada escolhido"));
    e.click();
  });
}
async function abrirPacote(arq) {
  const vista = async (de, ate) => new DataView(await arq.slice(de, ate).arrayBuffer());
  return (await vista(0, 4)).getUint32(0, true) === 0x04034b50 ? abrirZip(arq, vista) : abrirGpak(arq, vista);
}
async function abrirGpak(arq, vista) {              // quantos; depois, de cada um: tamanho do nome, nome, tamanho. Os dados vêm em seguida
  let v = await vista(0, 1 << 20), p = 4;
  const n = v.getUint32(0, true), itens = new Map(), lista = [], texto = new TextDecoder();
  if (!n || n > 500000) throw new Error("não é um pacote que eu conheça");
  for (let i = 0; i < n; i++) {
    if (p + 65541 > v.byteLength && v.byteLength < arq.size) v = await vista(0, v.byteLength * 4);
    const t = v.getUint16(p, true);
    lista.push([texto.decode(new Uint8Array(v.buffer, p + 2, t)).replace(/\\/g, "/"), v.getUint32(p + 2 + t, true)]); p += 6 + t;
  }
  for (const [nome, tam] of lista) { itens.set(nome, [p, tam]); p += tam; }
  if (p > arq.size) throw new Error("o pacote está cortado");
  return { nomes: [...itens.keys()], ler: async nome => { const e = itens.get(nome); return e ? arq.slice(e[0], e[0] + e[1]) : null; } };
}
async function abrirZip(arq, vista) {
  const f = await vista(Math.max(0, arq.size - 65557), arq.size), itens = new Map(), texto = new TextDecoder();
  let o = f.byteLength - 22;
  while (o >= 0 && f.getUint32(o, true) !== 0x06054b50) o--;
  if (o < 0) throw new Error("o zip está cortado");
  const c = await vista(f.getUint32(o + 16, true), f.getUint32(o + 16, true) + f.getUint32(o + 12, true));
  for (let p = 0; p + 46 <= c.byteLength && c.getUint32(p, true) === 0x02014b50;) {
    const t = c.getUint16(p + 28, true);
    itens.set(texto.decode(new Uint8Array(c.buffer, p + 46, t)), { modo: c.getUint16(p + 10, true), tam: c.getUint32(p + 20, true), de: c.getUint32(p + 42, true) });
    p += 46 + t + c.getUint16(p + 30, true) + c.getUint16(p + 32, true);
  }
  return {
    nomes: [...itens.keys()],
    ler: async nome => {
      const e = itens.get(nome); if (!e) return null;
      const h = await vista(e.de, e.de + 30), ini = e.de + 30 + h.getUint16(26, true) + h.getUint16(28, true), b = arq.slice(ini, ini + e.tam);
      return e.modo === 0 ? b : new Response(b.stream().pipeThrough(new DecompressionStream("deflate-raw"))).blob();
    },
  };
}
''',
    "LEIA-ME.md": r'''# Projeto novo

- `regras.js`: os números e nomes do seu jogo. Comece por aqui.
- `jogo.js`: as cenas. O exemplo já se joga; troque pelo seu.
- `base.js`: tela, toque, botões, som e gravação. Não precisa mexer.
- `leitor.js`: só para quem quiser que o jogo abra, na hora, arquivos da cópia de quem joga.
- `limpa.json`: a parede. Guarda onde está o original; fica fora do APK.

Ver no navegador: abra `index.html`. APK: rode o motor nesta pasta e peça APK; ele confere a parede antes.
Só a parede: `motor conferir PASTA_DO_PROJETO`.
''',
}
