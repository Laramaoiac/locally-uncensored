#!/usr/bin/env python3
"""motor: a mesa de recompilação do Trecompi trabalhando sozinha, sem nuvem e sem IA de fora.

uso: motor ARQUIVO [--para X] [--lingua LÍNGUA] [--saida PASTA] [--completo] [--sem-reempacotar]
           [--eventos] [--esforco N0|N1|N2|N3] [--sem-rede]
       Descobre o que é o arquivo (ou a pasta) e faz tudo o que der com ele. Com --para, faz só o
       que leva a X e entrega um arquivo pronto e conferido em pronto/. O esforço (leve, médio, forte,
       máximo) sai do aparelho se você não disser. Com --sem-rede, nada é baixado. Com --lingua, o que
       sair já vem com os textos nessa língua.
     motor converter ARQUIVO [--para X] ...   o mesmo; sem --para, escolhe o destino mais provável
     motor clonar ENDEREÇO|APP [--para X] ... copia o que há num endereço da internet (site, repositório, biblioteca
                                              ou arquivo) e segue com o que veio; de um APK, XAPK ou AAB, faz o clone
                                              que instala ao lado do original. ARQUIVO também pode ser um endereço
     motor traduzir ARQUIVO [--lingua X] ...  o mesmo arquivo (app, jogo, site, documento) em outra língua
     motor lingua [LÍNGUA]                    a língua em que a mesa entrega, se você não disser outra; muda para LÍNGUA
     motor linguas [--json]                   as 101 que ela sabe
     motor destinos ARQUIVO [--json]          em que este arquivo pode virar
     motor continuar PASTA_DE_SAIDA           segue um trabalho interrompido sem refazer o que já terminou
     motor recompilar PASTA_DE_SAIDA          remonta o APK depois de você mexer em apktool/, ou refaz a tradução depois
                                              de você mexer em textos/textos.csv
     motor conferir PROJETO [ORIGINAL]        projeto do "Refazer do zero": algo do original passou para ele?
     motor aparelho [--json]                  núcleos, memória e calor medidos agora, e o esforço que dá
     motor identificar ARQUIVO [--json]       só diz o que é
     motor receitas | ferramentas [--json]    o que o motor sabe fazer; o que há na bancada
     motor cerebro [--json | --esquecer]      o que ele já aprendeu neste aparelho
     motor versao

A saída fica em NOME-motor/ na pasta atual (ou em --saida): RELATORIO.txt, relatorio.json, logs/,
pronto/ e uma pasta por etapa. Com --eventos, cada passo vira uma linha "MOTOR {json}".
"""

import json
import os
import re
import signal
import sys
import threading
import traceback

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import destinos  # noqa: E402
import esforco  # noqa: E402
import idioma  # noqa: E402
import limpa  # noqa: E402
from diario import Diario, pedido_de  # noqa: E402
from identidade import MOTORES, endereco, identificar  # noqa: E402
from nucleo import DESTINOS, FERRAMENTAS, PROTOCOLO, Etapa, achar, carregar_env, cerebro, lingua_da_mesa, marca, pasta_do_aparelho  # noqa: E402
from receitas import Motor  # noqa: E402

MOTOR_REVISAO = 15
Motor.REVISAO = MOTOR_REVISAO
SINAIS = (signal.SIGTERM, signal.SIGINT)  # como a Mesa e o terminal mandam parar

RECEITAS = """\
O que o motor faz sozinho, por formato (A = automático, S = semiautomático: parte depende de você ou de
internet, M = manual: o motor diz o que é e escreve o plano):

  APK                       A  código (jadx), recursos (apktool), remonta e assina
    Unity IL2CPP            A  Il2CppDumper e Cpp2IL; Completo: projeto com o AssetRipper
    Unity Mono, Xamarin     A  C# (ILSpy), também das DLLs em assemblies.blob
    Flutter                 S  libapp.so e assets; código com o blutter (baixa o Dart)
    React Native            A  JavaScript (hermes-dec quando é Hermes)
    Godot                   A  projeto recuperado (gdre-tools)
    GameMaker, Clickteam    A  UndertaleModCli, CTFAK 2.0
    Ren'Py                  A  jogo, .rpa e scripts legíveis (unrpyc)
    Cordova/Capacitor       A  o app web
    Kivy, LÖVE              A  código Python e Lua
    Cocos2d-x               A  scripts, abrindo o XXTEA quando a chave está na biblioteca
    Unreal Engine           S  APK com o Dumper-7 dentro: abra o jogo e o SDK aparece
    Clone (--para clone)    A  o mesmo app com outro nome de pacote: instala ao lado do original, com dados próprios
  XAPK, APKS/APKM           A  junta num APK só e assina
  AAB                       A  APK universal (aapt2 ou bundletool)
  IPA                       S  Info.plist, imagens, Unity, Hermes e Clickteam; o que está cifrado precisa do iPhone
  JAR, DEX, .class          A  jadx
  Jogo de PC para APK       A  Ren'Py, LÖVE, Godot (menos C#), RPG Maker 2000/2003/MV/MZ, HTML5, Electron/NW.js, Flash
  Jogo de Windows           A  Unity, Unreal, GameMaker, Clickteam e outros: APK com o programa original e o Windows dentro, que
                               abre direto no jogo. Até 600 MB vai tudo no APK; maior, o app acha a pasta ou o .zip em Download
  Jogo Unity de PC          A  também o C# e o projeto
  .exe .NET                 A  projeto C# (ILSpy)
  .exe do PyInstaller, .pyc A  Python legível (pycdc)
  .rpa, .rpyc, .pck, .gpak, data.win, .ccn, UnityFS, .hbc, SWF, .WWD, .smk
                            A  recursos e código de cada um
  .pak, .utoc da Unreal     A  os arquivos do jogo, modelos em glTF, texturas, sons e a lógica dos blueprints, da Unreal 4 e 5
  Projeto da Unreal         S  APK e Linux, com o motor oficial instalado (unreal-motor); jogo salvo (GVAS) em JSON
  Som de jogo               A  FSB, WEM, ADX, HCA, BRSTM e outros em WAV, MP3 ou OGG (vgmstream)
  Firmware, imagem de disco A  os arquivos de dentro (7-Zip, binwalk)
  Assets.car, .pkg do Wallpaper Engine
                            A  as imagens (carutil, RePKG)
  Jogo de Switch            S  só com as chaves do seu próprio console (nxextractor)
  C/C++                     A  Linux, Windows, macOS, WebAssembly, página e APK de console (zig)
  Java, Python, página      A  .jar; pacote para Linux; APK, Linux e projeto do Xcode
  Projeto Android, npm      S  montados com o Gradle e o npm (baixam na primeira vez)
  Imagem, som e vídeo       A  PNG, JPG, MP3, OGG, WAV, MP4, WebM (ffmpeg)
  Falas de som, vídeo ou jogo
                            A  legendas (--para legenda) em português ou na língua que você escolher: ouve com o Whisper e
                               traduz aqui mesmo; os modelos vêm do Hugging Face uma vez só (de 0,5 a 2,2 GB)
  Textos de app, jogo, site, documento ou arquivo de tradução
                            A  o mesmo arquivo em qualquer das 101 línguas (motor traduzir), com os códigos no lugar. Tudo o
                               que mudou fica em textos/textos.csv: corrija ali e peça de novo (motor recompilar). A letra
                               do jogo ganha os acentos e o alfabeto que não tinha
  Zip, 7z, rar, tar, instalador
                            A  extrai e segue com o que achar dentro
  Endereço da internet      A  copia (motor clonar ENDEREÇO) e segue com o que veio:
    Site                    A  APK, página, Linux e projeto do Xcode com a cópia, que funciona sem internet; e um APK que abre o
                               site de verdade. O que só existe no servidor (contas, pagamento, tempo real) fica só no ao vivo
    Repositório             A  o código e, se for um projeto que a bancada monta, o programa
    Biblioteca              A  npm, PyPI, crates.io, RubyGems, NuGet, Packagist, pub.dev e Maven
  ELF, Mach-O, EXE nativo   S  C aproximado (Ghidra), que serve de guia para portar
  Qualquer jogo ou app      A  "Refazer do zero" (--para limpa): mede o original por fora e cria um projeto novo que já
                               abre; a parede confere se nada do original passou para ele
  ROM N64, EBOOT PS3        M  N64Recomp e Vajra precisam de configuração por jogo
  Outro qualquer            A  procura arquivos, compressão e cifra simples lá dentro; descreve os campos (Kaitai, ImHex)

Quando uma etapa falha, o cérebro lê o log, decide a causa e tenta outro caminho. O que dá certo fica na
memória do aparelho.
"""


def saida_padrao(alvo):
    base = os.path.join(os.getcwd(), os.path.splitext(os.path.basename(alvo.rstrip("/")))[0] + "-motor")
    p, i = base, 2
    while os.path.exists(p) and os.listdir(p):
        p, i = f"{base}-{i}", i + 1
    return p


def inteiro(t):
    """O caminho completo de T, com uma barra só no começo: em //pasta, quem lê endereços (LibreOffice, SQLite) toma "pasta" por um servidor."""
    return "/" + os.path.abspath(t).lstrip("/")


def arquivo_de(t, clonar=False):
    """O caminho de T: o próprio arquivo ou, se T for um endereço da internet, um atalho .url para ele. None se não for nada disso."""
    if os.path.exists(t):
        return inteiro(t)
    i = endereco(t) or (endereco("https://" + t) if clonar or t.lower().startswith("www.") else None)
    if not i:
        return None
    nome = re.sub(r"[^\w.-]+", "-", re.sub(r"^https?://(www\.)?", "", i["endereco"], flags=re.I)).strip("-.")[:80]
    arq, texto = os.path.join(pasta_do_aparelho(), "enderecos", nome + ".url"), f"[InternetShortcut]\nURL={i['endereco']}\n"
    os.makedirs(os.path.dirname(arq), exist_ok=True)
    try:
        with open(arq, encoding="utf-8") as f:
            igual = f.read() == texto  # um trabalho interrompido confere se o arquivo não mudou
    except OSError:
        igual = False
    if not igual:
        with open(arq, "w", encoding="utf-8") as f:
            f.write(texto)
    return arq


def uso():
    print(__doc__.strip(), file=sys.stderr)
    return 2


def mostrar(dados, como_json, texto):
    print(json.dumps(dados, ensure_ascii=False) if como_json else texto(dados))
    return 0


def ferramentas(como_json):
    lista = [{"nome": n, "presente": bool(achar(n)), "botao": b, "para": p} for n, (_, b, p) in FERRAMENTAS.items()]
    return mostrar({"revisao": MOTOR_REVISAO, "ferramentas": lista}, como_json, lambda d: "\n".join(
        f"{'ok   ' if f['presente'] else 'falta'} {f['nome']:<20} {f['para']}" + ("" if f["presente"] or not f["botao"] else f'  (botão "{f["botao"]}")')
        for f in d["ferramentas"]))


def ver_cerebro(args):
    c = cerebro.Cerebro() if cerebro else None
    if not c:
        print("motor: falta o cerebro.py", file=sys.stderr)
        return 1
    if "--esquecer" in args:
        c.esquecer()
        print("O cérebro esqueceu o que aprendeu neste aparelho.")
        return 0
    d = {"acordado": c.acordado, "redes": {n: r.get("nota") for n, r in c.cab.get("redes", {}).items()}, "trabalhos": c.trabalhos,
         "neuronios": len(c.neuronios), "casos": len(c.casos), "memoria": c.arq}
    return mostrar(d, "--json" in args, lambda d: "\n".join(
        [f"Redes treinadas: {', '.join(d['redes']) or 'nenhuma (o motor segue a ordem fixa)'}", f"Trabalhos feitos aqui: {d['trabalhos']}",
         f"Neurônios que já aprenderam: {d['neuronios']}; arquivos lembrados: {d['casos']}", f"Memória: {d['memoria']}"]))


def olhar(alvo, como_json, com_destinos):
    c = cerebro.Cerebro() if cerebro else None
    r = identificar(alvo, c)
    r["motor_nome"] = MOTORES.get(r["motor_jogo"])
    if com_destinos:
        r["destinos"] = destinos.listar(r, inteiro(alvo), c)

    def texto(r):
        L = [r["nome"] + (f" · {r['motor_nome']}" if r["motor_nome"] else "")] + [f"  - {e}" for e in r["evidencias"]]
        L += [f"  {d['id']:<10} {d['nome']}: {d['descricao']}" + (f" ({d['motivo']})" if d["motivo"] else "") for d in r.get("destinos", ())]
        return "\n".join(L)
    return mostrar(r, como_json, texto)


def opcoes(argv):
    """As opções da linha de comando, ou None se estiver errada."""
    o = {"alvo": None, "saida": None, "para": None, "esforco": None, "lingua": None, "completo": False, "reempacotar": True, "eventos": False, "rede": True}
    liga = {"--completo": ("completo", True), "--sem-reempacotar": ("reempacotar", False), "--eventos": ("eventos", True), "--sem-rede": ("rede", False)}
    fila = list(argv)
    while fila:
        a = fila.pop(0)
        nome, igual, valor = a.partition("=")
        if a in liga:
            k, v = liga[a]
            o[k] = v
        elif nome in ("--saida", "--para", "--esforco", "--lingua"):
            if not igual:
                if not fila:
                    return None
                valor = fila.pop(0)
            o[nome[2:]] = valor
        elif a.startswith("-") or o["alvo"]:
            return None
        else:
            o["alvo"] = a
    if o["esforco"] and o["esforco"] not in esforco.NIVEIS:
        return None
    if (o["para"] or "").startswith("traduz:"):  # traduz:es é traduz com --lingua es
        o["para"], o["lingua"] = o["para"].split(":", 1)
    if o["lingua"]:
        li = idioma.achar(o["lingua"])
        if not li:
            print(f'motor: não conheço a língua "{o["lingua"]}": veja motor linguas', file=sys.stderr)
            return None
        o["lingua"] = li
    return o if o["alvo"] else None


def trabalhar(m, func):
    """Roda FUNC com o motor M; o relatório sai mesmo cancelado ou com um erro do próprio motor."""
    def parar(_sinal, _quadro):
        for s in SINAIS:
            signal.signal(s, signal.SIG_IGN)
        # O sinal pode ter interrompido um print, e o Python não deixa entrar de novo no mesmo buffer.
        sys.stdout = open(1, "w", encoding="utf-8", errors="replace", closefd=False)
        m.tela = threading.RLock()
        try:
            m.matar_filho()
            m.dizer("\nCancelado.")
            m.relatorio(cancelado=True)
        finally:
            os._exit(130)
    for s in SINAIS:
        signal.signal(s, parar)
    try:
        return func()
    except Exception as x:
        with open(os.path.join(m.saida, "logs", "motor-erro.log"), "w") as f:
            traceback.print_exc(file=f)
        m.proximo(f"Erro interno do motor: {x!r} (logs/motor-erro.log)", manual=True)
        m.relatorio()
        return 1


def rodar(argv, converter=False, clonar=False):
    o = opcoes(argv)
    if not o:
        return uso()
    alvo = arquivo_de(o["alvo"], clonar)
    if not alvo:
        print(f"motor: {o['alvo']} não {'é um endereço da internet' if clonar else 'existe'}", file=sys.stderr)
        return 1
    para = o["para"]
    if para and para not in DESTINOS and not para.startswith("modulo:"):
        print(f"motor: não conheço o destino {para}. Os que existem: {', '.join(DESTINOS)}", file=sys.stderr)
        return 2
    if converter and not para:
        c = cerebro.Cerebro() if cerebro else None
        lista = destinos.listar(identificar(alvo, c), alvo, c)
        para = next((d["id"] for d in lista if d["estado"] != "falta"), lista[0]["id"] if lista else None)
    if clonar and not para:
        para = "clone" if any(d["id"] == "clone" for d in destinos.listar(identificar(alvo), alvo)) else None
    if not o["rede"]:
        os.environ["MOTOR_SEM_REDE"] = "1"
    m = Motor(alvo, inteiro(o["saida"] or saida_padrao(alvo)), o["completo"], o["reempacotar"], o["eventos"], para, esforco=o["esforco"])
    m.lingua = o["lingua"] or (lingua_da_mesa() if para in ("traduz", "legenda") else None)
    m.pedido = o["para"] is not None
    m.diario.comecar_trabalho(revisao=MOTOR_REVISAO, alvo=alvo, marca=m.marca, completo=m.completo, reempacotar=m.reemp, destino=para, pedido=m.pedido,
                              esforco=o["esforco"], rede=o["rede"], pouca_ram=m.pouca_ram, lingua=m.lingua)
    return trabalhar(m, m.rodar)


def continuar(argv):
    """Segue um trabalho que parou no meio: a energia acabou, o Android fechou o app, alguém cancelou."""
    o = opcoes(argv)
    if not o:
        return uso()
    saida = inteiro(o["alvo"])
    p = pedido_de(saida)
    porque = ("não há trabalho interrompido nesta pasta" if not p else "o motor foi atualizado: rode de novo desde o começo"
              if p["revisao"] != MOTOR_REVISAO else "o arquivo original mudou ou sumiu: rode de novo desde o começo" if marca(p["alvo"]) != p["marca"] else None)
    if porque:
        print(f"motor: não dá para continuar: {porque}", file=sys.stderr)
        return 1
    if not p["rede"]:
        os.environ["MOTOR_SEM_REDE"] = "1"
    try:
        diario = Diario(saida, continuar=True)
    except OSError as x:
        print(f"motor: não consegui arrumar a pasta para continuar: {x}", file=sys.stderr)
        return 1
    m = Motor(p["alvo"], saida, p["completo"], p["reempacotar"], o["eventos"], p["destino"], esforco=o["esforco"] or p["esforco"], diario=diario)
    m.pedido, m.pouca_ram, m.lingua = p["pedido"], p["pouca_ram"], p.get("lingua")
    return trabalhar(m, m.rodar)


def aparelho(como_json):
    e = esforco.Esforco()
    e.sentir()
    d = {**e.json(), "niveis": {k: n._asdict() for k, n in esforco.NIVEIS.items()}}
    return mostrar(d, como_json, lambda d: "\n".join([
        f"Aparelho classe {d['classe']}: {d['nucleos_livres']} núcleos para o motor, {d['ram_livre_mb'] / 1024:.1f} GB de RAM livre".replace(".", ","),
        "Calor: " + ("não dá para saber" if d["calor"] is None else esforco.NOMES_CALOR[d["calor"]]),
        f"Esforço que dá agora: {d['nivel']} ({d['nome']}), {d['tarefas']} tarefa{'s' if d['tarefas'] > 1 else ''} por vez"]))


def recompilar(argv):
    o = opcoes(argv)
    if not o:
        return uso()
    saida = inteiro(o["alvo"])
    try:
        with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
            r = json.load(f)
    except (OSError, ValueError):
        print(f"motor: {saida} não é a pasta de saída de um trabalho do motor", file=sys.stderr)
        return 1
    if not r.get("refazer"):
        print("motor: este trabalho não deixou nada para editar (nem apktool/, nem textos/textos.csv)", file=sys.stderr)
        return 1
    para = r["destino"] if r["refazer"]["pasta"] == "textos" or r["destino"] == "apk" else None
    m = Motor(r["arquivo"], saida, r["completo"], True, o["eventos"], para)
    m.retomar(r, [Etapa.de(e) for e in r["etapas"]])
    return trabalhar(m, m.recompilar)


def ver_lingua(args):
    if len(args) > 1:
        return uso()
    if args:
        li = idioma.achar(args[0])
        if not li:
            print(f'motor: não conheço a língua "{args[0]}": veja motor linguas', file=sys.stderr)
            return 1
        os.makedirs(pasta_do_aparelho(), exist_ok=True)
        with open(os.path.join(pasta_do_aparelho(), "lingua"), "w", encoding="utf-8") as f:
            f.write(li + "\n")
        os.environ.pop("MOTOR_LINGUA", None)
    li = lingua_da_mesa()
    print(f"A mesa entrega em {idioma.nome(li)} ({li}).")
    return 0


def main(argv):
    if not argv:
        return uso()
    c, resto = argv[0], argv[1:]
    if c in ("-h", "--help", "ajuda"):
        print(__doc__.strip())
        return 0
    if c in ("--versao", "versao", "--version"):
        print(f"motor revisão {MOTOR_REVISAO} (protocolo {PROTOCOLO})")
        return 0
    if c == "receitas":
        print(RECEITAS, end="")
        return 0
    carregar_env()
    if c == "ferramentas":
        return ferramentas("--json" in resto)
    if c == "cerebro":
        return ver_cerebro(resto)
    if c in ("identificar", "destinos"):
        alvo = [a for a in resto if a != "--json"]
        if len(alvo) != 1:
            return uso()
        arq = arquivo_de(alvo[0])
        if not arq:
            print(f"motor: {alvo[0]} não existe", file=sys.stderr)
            return 1
        return olhar(arq, "--json" in resto, c == "destinos")
    if c in ("recompilar", "continuar"):
        return (recompilar if c == "recompilar" else continuar)(resto)
    if c == "aparelho":
        return aparelho("--json" in resto)
    if c == "lingua":
        return ver_lingua(resto)
    if c == "linguas":
        return mostrar([{"id": x.cod, "nome": x.nome, "propria": x.propria} for x in idioma.LINGUAS.values()], "--json" in resto, lambda d: "\n".join(
            f"{x['id']:<6} {x['nome']} ({x['propria']})" for x in d))
    if c == "traduzir":
        return rodar([*resto, "--para=traduz"])
    if c == "conferir":
        return limpa.comando(resto)
    if c in ("converter", "clonar"):
        return rodar(resto, c == "converter", c == "clonar")
    return rodar(resto if c == "rodar" else argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
