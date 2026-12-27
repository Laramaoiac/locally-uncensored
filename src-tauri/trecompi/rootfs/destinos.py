"""Em que cada arquivo pode virar: a lista do "Converter em", na ordem que mais serve a quem usa."""

import os
import re

import documentos
import jogos
import modulos
import textos
import windows
from nucleo import achar, descricao_destino, dica_ferramenta, nome_destino, tradutor_aqui, voz_aqui

# O que se pode pedir para cada tipo de arquivo, do mais comum ao menos comum. Depois dos dois-pontos, do que
# precisa: "a+b" são as duas ferramentas, "a|b" é qualquer uma, "@motor" é o APK-modelo desse motor.
OPCOES = {
    "apk": "codigo:jadx recursos:apktool apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/unity_il2cpp": "codigo:il2cppdumper|cpp2il recursos:assetripper projeto:assetripper apk:apktool+aapt2 traduz:traduzir+unity-textos limpa",
    "apk/unity_mono": "codigo:ilspycmd recursos:assetripper projeto:assetripper apk:apktool+aapt2 traduz:traduzir+unity-textos limpa",
    "apk/unity": "recursos:assetripper projeto:assetripper codigo:jadx apk:apktool+aapt2 traduz:traduzir+unity-textos limpa",
    "apk/flutter": "codigo:blutter recursos:apktool apk:apktool+aapt2 limpa",
    "apk/hermes": "codigo:hermes-dec recursos:apktool apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/react_native": "codigo recursos:apktool apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/unreal": "dumper7:dumper7 recursos:repak|apktool codigo:jadx apk:apktool+aapt2 traduz:traduzir+repak limpa",
    "apk/godot": "projeto codigo recursos apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/gamemaker": "recursos:undertalemodcli codigo:undertalemodcli apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/clickteam": "projeto:ctfak recursos:ctfak|ctfak1 codigo:ctfak apk:apktool+aapt2 limpa",
    "apk/renpy": "codigo:unrpyc recursos projeto:unrpyc apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/cordova": "web codigo recursos:apktool apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/xamarin": "codigo:ilspycmd recursos:apktool apk:apktool+aapt2 limpa",
    "apk/kivy": "codigo:pycdc|pycdas recursos apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/love": "codigo recursos apk:apktool+aapt2 traduz:traduzir limpa",
    "apk/cocos": "codigo recursos:apktool apk:apktool+aapt2 limpa",
    "apks": "apk codigo:jadx recursos:apktool traduz:traduzir limpa",
    "aab": "apk:aapt2|bundletool codigo:jadx recursos:apktool+aapt2 traduz:traduzir limpa",
    "ipa": "recursos codigo:ghidra|r2 limpa",
    "ipa/unity_il2cpp": "codigo:il2cppdumper recursos limpa",
    "ipa/hermes": "codigo:hermes-dec recursos limpa",
    "ipa/clickteam": "recursos:pbdump codigo:ghidra|r2 limpa",
    "jar": "codigo:jadx recursos:jadx traduz:traduzir limpa",
    "j2me": "apk:@j2me codigo:jadx recursos:jadx traduz:traduzir limpa",
    "rgss": "apk:@windows recursos codigo traduz:traduzir limpa",
    "gdevelop": "apk web linux ios projeto codigo traduz:traduzir limpa",
    "lua": "codigo:ljd+unluac",
    "hashlink": "apk:@windows codigo:hlbc limpa",
    "director": "apk:dirplayer web:dirplayer projeto:projectorrays codigo:projectorrays recursos:projectorrays linux:dirplayer ios:dirplayer",
    "onscripter": "apk:onscripter web:onscripter linux:onscripter ios:onscripter codigo limpa",
    "vpk": "recursos:source2viewer",
    "gameboy": "codigo:gbrecomp",
    "novela": "apk:@windows recursos:msg-tool",
    "ps2": "codigo:ps2_recomp",
    "dex": "codigo:jadx",
    "love": "apk:@love codigo recursos traduz:traduzir limpa",
    "godot": "apk:@godot projeto codigo recursos traduz:traduzir limpa",
    "swf": "apk web codigo:ffdec recursos linux ios limpa",
    "web": "apk web linux ios codigo traduz:traduzir limpa",
    "rpgmaker": "apk web linux ios recursos traduz:traduzir limpa",
    "easyrpg": "apk:@easyrpg recursos limpa",
    "renpy": "apk:@renpy traduz:traduzir codigo:unrpyc recursos projeto:unrpyc limpa",
    "rpa": "recursos codigo:unrpyc",
    "rpyc": "codigo:unrpyc",
    "pyc": "codigo:pycdc|pycdas",
    "pyinstaller": "codigo:pycdc|pycdas recursos",
    "gamemaker": "apk:@windows recursos:undertalemodcli codigo:undertalemodcli traduz:traduzir limpa",
    "clickteam": "apk:@windows projeto:ctfak recursos:ctfak|ctfak1 codigo:ctfak limpa",
    "hermes": "codigo:hermes-dec",
    "pe_dotnet": "codigo:ilspycmd limpa",
    "unity_bundle": "recursos:assetripper projeto:assetripper traduz:traduzir+unity-textos limpa",
    "unity_il2cpp": "apk:@windows codigo:il2cppdumper|cpp2il recursos:assetripper projeto:assetripper traduz:traduzir+unity-textos limpa",
    "unity_mono": "apk:@windows codigo:ilspycmd recursos:assetripper projeto:assetripper traduz:traduzir+unity-textos limpa",
    "wwd": "web:wwd2html",
    "gpak": "apk:@windows recursos limpa",
    "smk": "recursos:smk-extract",
    "unreal_pak": "apk:@windows recursos:repak codigo:kismet-analyzer traduz:traduzir+repak limpa",
    "unreal_pkg": "recursos:umodel",
    "save_unreal": "recursos:uesave",
    "switch": "recursos:nxextractor",
    "repkg": "recursos:repkg",
    "som_jogo": "mp3:vgmstream-cli+ffmpeg wav:vgmstream-cli ogg:vgmstream-cli+ffmpeg legenda:vgmstream-cli+legendar+ffmpeg",
    "disco": "recursos:extrair|binwalk",
    "car": "recursos:carutil",
    "elf": "codigo:ghidra|r2 limpa",
    "pe": "apk:@windows codigo:ghidra|r2 limpa",
    "fonte_c": "apk:zig web:zig linux:zig windows:zig wasm:zig macos:zig",
    "fonte_java": "jar:javac",
    "fonte_py": "linux",
    "fonte_node": "web:npm apk:npm linux:npm ios:npm",
    "fonte_android": "apk:aapt2",
    "fonte_unreal": "apk:unreal-motor linux:unreal-motor",
    "wasm": "apk web codigo:wasm-decompile",
    "documento": "pdf:soffice docx:soffice|pandoc epub:pandoc txt:pandoc html:pandoc md:pandoc traduz:traduzir recursos:soffice",
    "planilha": "xlsx:soffice csv:soffice pdf:soffice html:soffice traduz:traduzir",
    "slides": "pdf:soffice pptx:soffice png:soffice+mutool traduz:traduzir recursos:soffice",
    "desenho": "png:soffice+mutool pdf:soffice svg:soffice",
    "quadrinhos": "pdf:mutool recursos",
    "livro": "pdf:mutool epub:pandoc docx:pandoc txt:pandoc html:pandoc traduz:traduzir recursos:mutool",
    "pdf": "docx:mutool+pandoc txt:mutool+pandoc png:mutool html:mutool+pandoc epub:mutool+pandoc md:mutool+pandoc traduz:traduzir recursos:mutool",
    "paginas": "pdf:mutool png:mutool txt:mutool+pandoc docx:mutool+pandoc traduz:traduzir",
    "fonte": "ttf:fonte woff2:fonte png:fonte",
    "modelo3d": "glb:assimp obj:assimp stl:assimp fbx:assimp",
    "banco": "csv json sql",
    "legendas": "srt:ffmpeg vtt:ffmpeg ass:ffmpeg txt:ffmpeg traduz:traduzir",
    "musica": "mp3:fluidsynth+openmpt123+ffmpeg ogg:fluidsynth+openmpt123+ffmpeg wav:fluidsynth+openmpt123",
    "imagem": "png:ffmpeg jpg:ffmpeg webp:ffmpeg pdf:mutool+ffmpeg txt:tesseract+ffmpeg docx:tesseract+ffmpeg+pandoc",
    "animado": "mp4:ffmpeg webm:ffmpeg png:ffmpeg jpg:ffmpeg webp:ffmpeg",
    "som": "mp3:ffmpeg ogg:ffmpeg wav:ffmpeg m4a:ffmpeg flac:ffmpeg legenda:legendar+ffmpeg",
    "video": "mp4:ffmpeg webm:ffmpeg mp3:ffmpeg gif:ffmpeg legenda:legendar+ffmpeg",
    "xml_android": "codigo",
    "texto": "traduz:traduzir",
    "site": "apk:clonar aovivo:clonar web:clonar linux:clonar ios:clonar codigo:clonar traduz:clonar+traduzir limpa:clonar",
    "repositorio": "codigo:clonar apk:clonar web:clonar linux:clonar windows:clonar jar:clonar",
    "biblioteca": "codigo:clonar",
    "baixado": "recursos:clonar codigo:clonar apk:clonar",
    "zip": "recursos apk codigo traduz:traduzir limpa",
    "desconhecido": "recursos",
}
# Quem vira APK de outro app pode ser clonado: o mesmo app, com outro nome de pacote.
OPCOES.update({k: re.sub(r"(?<!\S)apk(:\S+)?", r"\g<0> clone", v, count=1) for k, v in OPCOES.items() if k.split("/")[0] in ("apk", "apks", "aab")})
# De onde saem os sons de um jogo, saem as legendas das falas. Destes só saem imagens, modelos ou texto.
MUDOS = {"jar", "j2me", "novela", "car", "repkg", "unreal_pkg", "pyinstaller", "baixado", "documento", "slides", "livro", "quadrinhos", "pdf"}
OPCOES.update({k: re.sub(r"( limpa)?$", r" legenda:legendar+ffmpeg\1", v, count=1) for k, v in OPCOES.items()
               if k not in MUDOS and (k == "web" or re.search(r"\brecursos\b", v))})
IGUAIS = {"xapk": "apks", "html": "web", "asar": "web", "macho": "elf", "arquivo": "zip", "instalador": "zip", "pasta": "zip",
          "apk/capacitor": "apk/cordova", "apk/unity_pc": "apk/unity"}
MODELOS = {"love": (11, "baixa o motor LÖVE (7 MB) na primeira vez"), "godot": (None, "baixa o motor Godot da versão do jogo na primeira vez"),
           "renpy": (None, None), "easyrpg": (None, None), "j2me": (None, None), "windows": (None, None)}


def _falta(precisa):
    """(o que falta, aviso) para um destino."""
    if precisa.startswith("@"):
        motor = precisa[1:]
        maior, baixa = MODELOS[motor]
        if jogos.na_bancada(motor, maior):
            return None, None
        return (None, baixa) if baixa else (f'falta o motor {jogos.MOTORES_APK[motor]} de Android: toque em "Baixar complementos" no app', None)
    for nome in precisa.split("+") if precisa else ():
        alternativas = nome.split("|")
        if not any(achar(a) for a in alternativas):
            return dica_ferramenta(alternativas[0]), None
    if precisa.startswith("clonar"):
        return None, "precisa de internet para copiar o que há no endereço"
    pesa = "de 0,5 a 2,2 GB" if "legendar" in precisa and not voz_aqui() else "de 0,3 a 1,4 GB" if "traduzir" in precisa and not tradutor_aqui() else None
    return None, f"baixa {pesa} do Hugging Face na primeira vez; depois funciona sem internet" if pesa else None


def chave_de(ident):
    """A linha de OPCOES que vale para este arquivo."""
    tipo = ident["tipo"]
    if tipo == "comum":
        return "animado" if ident["nome"] == "GIF animado" else ident.get("midia")
    if ident.get("dentro"):
        tipo = ident["dentro"]
    k = f"{tipo}/{ident['motor_jogo']}" if ident.get("motor_jogo") else tipo
    for c in (IGUAIS.get(k, k), IGUAIS.get(tipo, tipo)):
        if c in OPCOES:
            return c
    return None


def contexto(ident):
    x = {f"tipo:{ident['tipo']}": 1.0}
    if ident.get("motor_jogo") or ident.get("dentro"):
        x[f"motor:{ident.get('motor_jogo') or ident['dentro']}"] = 1.0
    return x


def listar(ident, alvo, cerebro=None):
    """[{id, nome, descricao, estado (pronto, baixa ou falta), motivo}], o recomendado primeiro."""
    k = chave_de(ident)
    r = []
    for i, item in enumerate(OPCOES[k].split() if k else ()):
        d, _, precisa = item.partition(":")
        if ident["tipo"] == "comum" and (alvo.lower().endswith("." + d) or d == "recursos" and os.path.splitext(alvo)[1].lower()[1:] in documentos.SO_TEXTO):
            continue  # já está nesse formato, ou é só texto e não há o que tirar
        if ident["tipo"] == "texto" and not textos.pelo_nome(alvo):
            continue  # código de programa
        falta, aviso = _falta(precisa)
        if precisa == "@windows":
            impede = windows.serve(alvo)
            if impede is None:
                continue
            falta = impede or falta
        p = cerebro.chance(f"destino:{d}", contexto(ident), -0.8 * i) if cerebro else 1 / (1 + i)
        r.append((falta is not None, -p, i, {"id": d, "nome": nome_destino(d), "descricao": descricao_destino(d), "estado": "falta" if falta else "baixa" if aviso else "pronto",
                                             "motivo": falta or aviso}))
    r = [x for *_, x in sorted(r, key=lambda t: t[:3])]
    return r + [{"id": f"modulo:{m['modulo']}:{m['rota']}:{m['alvo']}", "nome": m["texto"], "descricao": f"módulo {m['modulo']}, para {m['alvo']}",
                 "estado": "pronto", "motivo": None} for m in modulos.que_servem(alvo)]


def escolheu(cerebro, ident, alvo, destino):
    """Quem usa pediu DESTINO: da próxima vez, com um arquivo assim, ele vem na frente."""
    if not cerebro:
        return
    x = contexto(ident)
    ordem = [d["id"] for d in listar(ident, alvo, cerebro)]
    if destino not in ordem or destino.startswith("modulo:"):
        return
    base = [i.partition(":")[0] for i in OPCOES[chave_de(ident)].split()]
    for d in ordem[:ordem.index(destino)]:
        if not d.startswith("modulo:"):
            cerebro.aprender("destino", d, x, False, -0.8 * base.index(d))
    cerebro.aprender("destino", destino, x, True, -0.8 * base.index(destino))

