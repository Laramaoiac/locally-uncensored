"""O plano: quando nenhum caminho automático serve, o que foi achado, o que falta e em que ordem fazer."""

import csv
import json
import os
import struct
import time

import provas

MAX_ARQUIVOS = 5000
MAX_SOMADO = 512 << 20

# O que cada biblioteca de Windows pede do outro lado.
TROCAS = (
    (("ddraw", "d3d8", "d3d9", "d3dim"), "Vídeo DirectDraw/Direct3D antigo", "SDL2 com OpenGL ES, ou cnc-ddraw/DXVK dentro do Wine"),
    (("d3d10", "d3d11", "d3d12", "dxgi"), "Vídeo Direct3D 10 a 12", "Vulkan (DXVK, VKD3D) dentro do Wine, ou um motor novo"),
    (("opengl32", "glu32"), "Vídeo OpenGL de PC", "OpenGL ES 2/3 (gl4es traduz as chamadas antigas)"),
    (("dsound", "winmm", "xaudio", "fmod", "bass", "openal"), "Som", "OpenAL Soft, SDL2_mixer ou Oboe"),
    (("dinput", "xinput"), "Teclado, mouse e controle", "SDL2 (toque, teclado e controle)"),
    (("user32", "gdi32", "comctl32", "comdlg32"), "Janelas e menus do Windows", "telas próprias do app"),
    (("ws2_32", "wsock32", "wininet", "winhttp"), "Rede", "sockets POSIX e HTTPS do Android"),
    (("smackw32", "binkw32", "msvfw32", "avifil32", "quartz"), "Vídeos (Smacker, Bink, AVI)", "MediaCodec, ou converter para MP4 antes"),
    (("steam_api", "galaxy"), "Loja (Steam, GOG)", "tirar: não existe no celular"),
    (("msvbvm", "mscoree"), "Runtime do Visual Basic ou .NET", "Mono/.NET ou reescrever a partir do código descompilado"),
)

CAMINHOS = {
    "pe": ("Programa de Windows", [
        "Rodar como está no celular: `motor PASTA --para apk` põe o programa e o Windows (Wine e Box64) num APK só. Se abrir bem, não é preciso portar.",
        "Descompilar o programa: `analyzeHeadless` (Ghidra) ou `motor ARQUIVO --para codigo` para ter o C aproximado.",
        "Achar o motor do jogo (textos, DLLs, extensões dos dados): se for um motor conhecido, os dados dele bastam.",
        "Tirar os dados (imagens, sons, mapas) com `extrair` e com o motor na pasta do jogo.",
        "Reescrever a lógica sobre SDL2 usando o C aproximado como guia, um sistema de cada vez: tela, entrada, som, dados.",
        "Compilar para ARM64 com `zig cc -target aarch64-linux-musl` e testar no Linux local antes de fazer o APK."]),
    "elf": ("Programa nativo (ELF)", [
        "Ver para que máquina ele é: ARM64 roda direto no Linux local; x86-64 roda com Box64 ou FEX.",
        "Descompilar com `motor ARQUIVO --para codigo` (Ghidra).",
        "Trocar as bibliotecas de PC pelas do Android e recompilar as partes com o zig ou o clang da bancada."]),
    "macho": ("Programa de iPhone ou Mac", [
        "Se estiver cifrado (FairPlay), decifrar no próprio iPhone com jailbreak: aqui não há como.",
        "Descompilar com `motor ARQUIVO --para codigo` (Ghidra).",
        "Apps de iPhone antigos: tentar o touchHLE (app à parte) antes de portar."]),
    "n64": ("ROM de Nintendo 64", [
        "Procurar a descompilação do jogo (decomp) e o arquivo de símbolos dele.",
        "Escrever o .toml do N64Recomp com os endereços das funções e o ponto de entrada.",
        "Rodar `N64Recomp jogo.toml` na bancada: sai C.",
        "Ligar o C ao N64ModernRuntime e ao RT64 e compilar para ARM64."]),
    "ps2": ("Programa de PlayStation 2", [
        "`motor ARQUIVO --para codigo`: o PS2Recomp acha as funções (config.toml) e traduz o programa para C++.",
        "Ligar o C++ ao ps2xRuntime do PS2Recomp (`repo-git PS2Recomp`) e completar as chamadas do console que o jogo usa.",
        "Compilar para ARM64 e testar no Linux local antes de fazer o APK."]),
    "ps3": ("Executável de PS3", [
        "Obter o EBOOT.ELF decifrado do próprio jogo.",
        "Rodar o ps3recomp/Vajra com a configuração do jogo.",
        "Implementar as chamadas de sistema e de vídeo que faltarem e compilar para ARM64."]),
    "desconhecido": ("Formato não reconhecido", [
        "Ver a extensão e de onde o arquivo veio: o nome do programa que o criou costuma bastar.",
        "`strings ARQUIVO | head -50` e `xxd ARQUIVO | head` no terminal da Mesa.",
        "`motor ARQUIVO --completo`: procura formatos conhecidos, compressão e cifras simples lá dentro.",
        "Se for de um jogo, rodar o motor na pasta inteira do jogo, não só no arquivo."]),
}
CENARIOS = ("Abre e chega na primeira tela", "Menus e textos iguais aos do original", "Joga 5 minutos seguidos sem travar", "Salva, fecha e carrega o jogo salvo",
            "Música e efeitos no momento certo", "Toque, controle e teclado fazem o que deviam", "Sair com o botão voltar e retomar", "Imagem sem cortes nem cores trocadas")


def dependencias(caminho):
    """Bibliotecas que um programa pede, lidas da tabela de importação (PE) ou do ELF."""
    with open(caminho, "rb") as f:
        b = f.read(256 << 20)
    m = provas.maquina(b)
    try:
        return m, _dlls(b) if m and m[0] == "pe" else _needed(b) if m and m[0] == "elf" else []
    except (struct.error, IndexError, ValueError):
        return m, []


def _texto(b, o):
    return bytes(b[o:b.index(b"\0", o)]).decode("latin-1")


def _dlls(b):
    o = struct.unpack_from("<I", b, 60)[0]
    n, opt, magia = struct.unpack_from("<H12xH2xH", b, o + 6)
    dirs = o + 24 + (112 if magia == 0x20B else 96)
    secs = [struct.unpack_from("<IIII", b, o + 24 + opt + i * 40 + 8) for i in range(n)]

    def pos(rva):
        for tamv, va, tam, cru in secs:
            if va <= rva < va + max(tam, tamv):
                return rva - va + cru
        raise ValueError("fora das seções")
    tab, r = struct.unpack_from("<I", b, dirs + 8)[0], []
    if not tab:
        return r
    p = pos(tab)
    while len(r) < 400:
        nome = struct.unpack_from("<I", b, p + 12)[0]
        if not nome:
            return r
        r.append(_texto(b, pos(nome)))
        p += 20
    return r


def _needed(b):
    e64, le = b[4] == 2, "<" if b[5] == 1 else ">"
    ph = struct.unpack_from(le + ("Q" if e64 else "I"), b, 32 if e64 else 28)[0]
    tam, n = struct.unpack_from(le + "HH", b, 54 if e64 else 42)
    segs = [struct.unpack_from(le + ("IIQQQQ" if e64 else "IIIIII"), b, ph + i * tam) for i in range(n)]
    # (tipo, posição, endereço, tamanho no arquivo)
    segs = [(s[0], s[2], s[3], s[5]) if e64 else (s[0], s[1], s[2], s[4]) for s in segs]

    def pos(v):
        return next(v - e + o for t, o, e, t2 in segs if t == 1 and e <= v < e + t2)
    din = next((s for s in segs if s[0] == 2), None)
    if not din:
        return []
    nomes, textos = [], None
    f = le + ("qQ" if e64 else "iI")
    for i in range(din[3] // struct.calcsize(f)):
        k, v = struct.unpack_from(f, b, din[1] + i * struct.calcsize(f))
        if k == 0:
            break
        if k == 1:
            nomes.append(v)
        elif k == 5:
            textos = pos(v)
    return [_texto(b, textos + v) for v in nomes] if textos is not None else []


def escrever(m):
    """Escreve plano/ na saída do motor M: etapas.md, plano.json e arquivos.tsv."""
    pasta = m.dir("plano")
    ident = m.ident or {"tipo": "desconhecido", "nome": "?", "evidencias": []}
    tipo = ident["tipo"]
    titulo, passos = CAMINHOS.get(tipo, (ident["nome"], []))
    passos = [t for t, _ in m.proximos] + passos
    maq, libs = (None, [])
    if os.path.isfile(m.alvo) and tipo in ("pe", "elf", "macho", "pyinstaller", "pe_dotnet"):
        maq, libs = dependencias(m.alvo)
    trocas = [{"parte": parte, "usa": [x for x in libs if x.lower().startswith(ini)], "no_celular": novo}
              for ini, parte, novo in TROCAS if any(x.lower().startswith(ini) for x in libs)]
    n = _inventario(m, os.path.join(pasta, "arquivos.tsv"))
    tentou = [{"etapa": e.titulo, "estado": e.estado, "resumo": e.resumo} for e in m.etapas if e.estado in ("falhou", "pulada", "aviso")]
    doc = {"versao": 1, "arquivo": os.path.basename(m.alvo.rstrip("/")), "tipo": tipo, "nome": ident["nome"], "pedido": m.destino,
           "evidencias": ident["evidencias"], "maquina": provas.MAQUINAS.get(maq) if maq else None, "bibliotecas": libs, "trocas": trocas,
           "tentado": tentou, "passos": passos, "cenarios": list(CENARIOS), "criado": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with open(os.path.join(pasta, "plano.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    L = [f"# Plano: {doc['arquivo']}", "", f"O que é: {titulo}. {'; '.join(ident['evidencias'])}", ""]
    if doc["maquina"]:
        L += [f"Feito para processador {doc['maquina']}.", ""]
    if tentou:
        L += ["## O que o motor já tentou", ""] + [f"- {t['etapa']}: {t['estado']}. {t['resumo']}" for t in tentou] + [""]
    L += ["## Passos", ""] + [f"{i}. {p}" for i, p in enumerate(passos, 1)] + [""]
    if trocas:
        L += ["## O que trocar", "", "| Parte | O programa usa | No celular |", "| --- | --- | --- |"]
        L += [f"| {t['parte']} | {', '.join(t['usa'])} | {t['no_celular']} |" for t in trocas] + [""]
    L += ["## Como saber se ficou igual", "", "Faça cada item no original e no resultado, no mesmo ponto do jogo.", "", "| Teste | Original | Resultado |",
          "| --- | --- | --- |"] + [f"| {c} |  |  |" for c in CENARIOS]
    L += ["", f"A lista dos arquivos, com tamanho e SHA-256, está em arquivos.tsv ({n})."]
    with open(os.path.join(pasta, "etapas.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    m.plano = {"pasta": "plano", "passos": len(passos), "arquivos": n}
    return f"{len(passos)} passos em plano/etapas.md"


def _inventario(m, dest):
    """Uma linha por arquivo de entrada (ou do que foi extraído dela)."""
    raiz = m.alvo
    if os.path.isfile(raiz):
        ext = os.path.join(m.saida, "extraido")
        raiz = ext if os.path.isdir(ext) else raiz
    n, somado = 0, 0
    with open(dest, "w", newline="", encoding="utf-8", errors="surrogateescape") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(["arquivo", "bytes", "sha256"])
        lista = [raiz] if os.path.isfile(raiz) else (os.path.join(r, a) for r, _, fs in os.walk(raiz) for a in sorted(fs))
        for c in lista:
            if n >= MAX_ARQUIVOS:
                w.writerow([f"(parei em {MAX_ARQUIVOS})", "", ""])
                break
            if os.path.islink(c) or not os.path.isfile(c):
                continue
            tam = os.path.getsize(c)
            somado += tam
            w.writerow([os.path.relpath(c, raiz) if os.path.isdir(raiz) else os.path.basename(c), tam, provas.sha256(c) if somado < MAX_SOMADO else ""])
            n += 1
    return n
