#!/usr/bin/env python3
"""sak: o que o Switch Army Knife faz, com as ferramentas desta mesa.

  sak ver JOGO                              o que há dentro do arquivo
  sak extrair JOGO [--update A] [--dlc A]   tira o ExeFS e o RomFS
  sak converter JOGO --para nsp|nsz|xci|xcz troca o formato
  sak comprimir JOGO…                       NSP → NSZ, XCI → XCZ
  sak descomprimir JOGO…                    NSZ → NSP, XCZ → XCI
  sak firmware JOGO --alvo 11.0.0           ajusta o jogo para um firmware mais antigo
  sak atualizar JOGO UPDATE [DLC…] --para nsp|xci   põe tudo num arquivo só
  sak aparar XCI  /  sak desaparar XCI      tira ou devolve o espaço vazio
  sak dividir ARQ  /  sak juntar ARQ.00     pedaços de 4 GB, para cartão FAT32
  sak sistema XCI                           os arquivos de firmware que vêm no XCI
  sak save ARQ                              abre um save copiado da partição User

A saída vai para a pasta atual, ou para a de -o PASTA. As chaves são as do seu
console: ponha o prod.keys em /workspace/.switch. O SAK original é um programa
fechado de Windows; aqui cada função é de um projeto aberto (NxExtractor, nsz,
NSC_BUILDER, hactool). Os atalhos de .nro e a formatação do cartão não existem.
"""
import glob
import os
import subprocess
import sys

PEDACO = 0xFFFF0000  # o maior múltiplo de 64 KiB que o FAT32 guarda


def usar(msg):
    sys.exit(f"sak: {msg}\n(sak sem nada mostra a ajuda)")


def ext(arq):
    return os.path.splitext(arq)[1].lower().lstrip(".")


def rodar(*cmd, cwd=None):
    print("$", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=cwd).returncode
    if r:
        sys.exit(f"sak: {cmd[0]} falhou (saída {r})")


def dividir(arq, saida):
    tam = os.path.getsize(arq)
    if tam <= PEDACO:
        usar(f"{arq} já cabe num cartão FAT32")
    base, partes = os.path.join(saida, os.path.basename(arq)), []
    with open(arq, "rb") as f:
        for i in range(-(-tam // PEDACO)):
            nome = f"{base[:-1]}{i}" if ext(arq) == "xci" else f"{base}.{i:02}"
            falta = PEDACO
            with open(nome, "wb") as g:
                while falta and (b := f.read(min(falta, 1 << 22))):
                    g.write(b)
                    falta -= len(b)
            partes.append(nome)
    print("\n".join(partes))


def juntar(primeiro, saida):
    """ARQ.nsp.00 (ou ARQ.xc0) e os seguintes viram um arquivo só."""
    if os.path.isdir(primeiro):
        partes, nome = sorted(glob.glob(glob.escape(primeiro) + "/[0-9][0-9]")), os.path.basename(os.path.abspath(primeiro))
    elif primeiro.endswith(".00"):
        partes, nome = sorted(glob.glob(glob.escape(primeiro[:-2]) + "[0-9][0-9]")), os.path.basename(primeiro[:-3])
    elif primeiro[-4:-1].lower() == ".xc" and primeiro[-1] == "0":
        partes, nome = sorted(glob.glob(glob.escape(primeiro[:-1]) + "[0-9]")), os.path.basename(primeiro[:-1]) + "i"
    else:
        usar("passe o primeiro pedaço (ARQ.00 ou ARQ.xc0) ou a pasta com 00, 01…")
    if not partes:
        usar(f"não achei os pedaços de {primeiro}")
    alvo = os.path.join(saida, nome)
    if os.path.exists(alvo):
        usar(f"{alvo} já existe")
    with open(alvo, "wb") as g:
        for p in partes:
            with open(p, "rb") as f:
                while b := f.read(1 << 22):
                    g.write(b)
    print(alvo)


def converter(arqs, para, saida):
    for a in arqs:
        de = ext(a)
        if de == para:
            usar(f"{a} já é {para}")
        if para in ("nsp", "nsz") and de in ("nsp", "nsz", "xci", "xcz"):
            rodar("nxextractor", "converter", a, "--para", para, "-o", saida)
        elif para == "xcz" and de == "xci":
            rodar("nsz", "-C", "-o", saida, a)
        elif para == "xci" and de == "xcz":
            rodar("nsz", "-D", "-o", saida, a)
        elif para == "xci" and de == "nsp":
            rodar("nsc-builder", "-dc", a, "-t", "xci", "-o", saida)
        elif para in ("nup", "nx"):
            rodar("nxextractor", "converter", a, "--para", para, "-o", saida)
        else:
            usar(f"de {de} para {para} não dá direto: passe antes por nsp")


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "ajuda"):
        print(__doc__.strip())
        return 0
    acao, arqs, op, dlc = args[0], [], {}, []
    i = 1
    while i < len(args):
        a = {"-o": "--saida"}.get(args[i], args[i])
        if a.startswith("--"):
            if i + 1 >= len(args) or a not in ("--saida", "--para", "--alvo", "--update", "--dlc"):
                usar(f"não entendi {a}")
            i += 1
            dlc.append(args[i]) if a == "--dlc" else op.__setitem__(a, args[i])
        else:
            arqs.append(a)
        i += 1
    if not arqs:
        usar(f"falta o arquivo de {acao}")
    for a in arqs + dlc + ([op["--update"]] if "--update" in op else []):
        if not os.path.exists(a):
            usar(f"{a} não existe")
    saida = os.path.abspath(op.get("--saida", "."))
    os.makedirs(saida, exist_ok=True)
    um, nome = arqs[0], os.path.splitext(os.path.basename(arqs[0]))[0]
    if acao == "ver":
        rodar("nsc-builder", "--ADVfilelist" if ext(um) in ("nsp", "nsz", "xci", "xcz") else "--info", um)
    elif acao == "extrair":
        rodar("nxextractor", "extrair", um, *(["--update", op["--update"]] if "--update" in op else []),
              *[x for d in dlc for x in ("--dlc", d)], "-o", saida)
    elif acao == "converter":
        converter(arqs, op.get("--para", "").lower() or usar("falta --para"), saida)
    elif acao in ("comprimir", "descomprimir"):
        rodar("nsz", "-C" if acao == "comprimir" else "-D", "-o", saida, *arqs)
    elif acao == "firmware":
        rodar("nxextractor", "firmware", *arqs, "--alvo", op.get("--alvo") or usar("falta --alvo (veja: nxextractor alvos)"), "-o", saida)
    elif acao == "atualizar":
        lista = os.path.join(saida, ".sak-lista.txt")
        with open(lista, "w", encoding="utf-8") as f:
            f.write("\n".join(os.path.abspath(a) for a in arqs + dlc) + "\n")
        try:
            rodar("nsc-builder", "-b", "65536", "-pv", "false", "-kp", "false", "--RSVcap", "268435656", "-fat", "exfat", "-fx", "files",
                  "-ND", "true", "-t", op.get("--para", "nsp"), "-o", saida, "-tfile", lista, "-roma", "TRUE", "-dmul", "calculate")
        finally:
            os.unlink(lista)
    elif acao in ("aparar", "desaparar"):
        rodar("nsc-builder", "-xci_tr" if acao == "aparar" else "-xci_untr", um, "-o", saida)
    elif acao == "dividir":
        dividir(um, saida)
    elif acao == "juntar":
        juntar(um, saida)
    elif acao == "sistema":
        rodar("hactool", "-t", "xci", f"--updatedir={saida}/{nome}-firmware", um)
    elif acao == "save":
        rodar("hactool", "-t", "save", f"--outdir={saida}/{nome}", um)
    else:
        usar(f"não conheço {acao}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
