#!/usr/bin/env python3
"""extrair: descompacta um arquivo numa pasta sem deixar nada sair dela.

    extrair ARQUIVO [PASTA] [--max-gb N] [--max-arquivos N] [--senha S] [--listar]

Zip e tar (gz, bz2, xz) pelo Python; o resto (7z, rar, zst, iso, cab...)
pelo 7zz. Cada entrada é conferida antes de ser gravada:

* Zip Slip: o caminho tem de ficar dentro da PASTA. Nada absoluto, nenhum
  "..", e nenhum link já extraído no meio do caminho que leve para fora.
* Links simbólicos só para dentro da PASTA; hardlinks só para o que já foi
  extraído.
* Bomba de descompressão: o total declarado tem de caber em --max-gb (padrão:
  o espaço livre menos 1 GB, até 50 GB) e o número de entradas em
  --max-arquivos. Na extração os bytes gravados de fato também são contados,
  porque o tamanho declarado pode mentir.

A PASTA (padrão: o nome do arquivo sem a extensão) tem de ser nova ou vazia;
se o arquivo for recusado no meio, o que já saiu dele é apagado.
Sai com 0 se extraiu tudo, 1 se recusou o arquivo, 2 se o uso está errado.
"""

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import zipfile

CHUNK = 1 << 20
GB = 1 << 30
TAXA_SUSPEITA = 1000  # descomprimido / comprimido, numa entrada de mais de 100 MB
SUFIXOS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tgz", ".tbz2", ".txz")


class Recusa(Exception):
    pass


class Limite:
    def __init__(self, max_bytes, max_arquivos):
        self.max_bytes, self.max_arquivos = max_bytes, max_arquivos
        self.bytes = self.arquivos = 0

    def entrada(self):
        self.arquivos += 1
        if self.arquivos > self.max_arquivos:
            raise Recusa(f"mais de {self.max_arquivos} entradas (use --max-arquivos)")

    def soma(self, n):
        self.bytes += n
        if self.bytes > self.max_bytes:
            raise Recusa(f"passou de {gb(self.max_bytes)} extraídos: bomba de descompressão? (use --max-gb)")

    def declarado(self, total, n):
        if total > self.max_bytes:
            raise Recusa(f"declara {gb(total)} extraídos, acima do limite de {gb(self.max_bytes)} (use --max-gb)")
        if n > self.max_arquivos:
            raise Recusa(f"tem {n} entradas, acima do limite de {self.max_arquivos} (use --max-arquivos)")


def gb(n):
    return f"{n / GB:.2f} GB"


def dentro(base, caminho):
    base = os.path.realpath(base)
    alvo = os.path.realpath(caminho)
    return alvo == base or alvo.startswith(base + os.sep)


def destino(base, nome):
    """O caminho da entrada NOME em BASE, ou None para uma entrada vazia."""
    texto = nome.replace("\\", "/")
    partes = [p for p in texto.split("/") if p not in ("", ".")]
    if not partes:
        return None
    if texto.startswith("/") or partes[0].endswith(":"):
        raise Recusa(f"caminho absoluto: {nome}")
    if ".." in partes:
        raise Recusa(f"caminho com '..': {nome}")
    alvo = os.path.join(base, *partes)
    # Um link já extraído no meio do caminho é seguido pelo sistema ao gravar.
    if not dentro(base, os.path.dirname(alvo)):
        raise Recusa(f"o caminho passa por um link que sai da pasta: {nome}")
    return alvo


def limpar(alvo):
    """Tira um arquivo ou link que já esteja no caminho (entrada repetida)."""
    if os.path.islink(alvo) or (os.path.lexists(alvo) and not os.path.isdir(alvo)):
        os.unlink(alvo)


def gravar(origem, alvo, limite, modo):
    os.makedirs(os.path.dirname(alvo), exist_ok=True)
    limpar(alvo)
    # "x" (O_EXCL) nunca segue um link no lugar do arquivo.
    with open(alvo, "xb") as out:
        while True:
            bloco = origem.read(CHUNK)
            if not bloco:
                break
            limite.soma(len(bloco))
            out.write(bloco)
    if modo:
        os.chmod(alvo, modo & 0o755)  # sem setuid/setgid e sem escrita para todos


def criar_link(base, alvo, link, nome):
    if link.startswith("/") or not dentro(base, os.path.join(os.path.dirname(alvo), link)):
        print(f"extrair: link ignorado (aponta para fora da pasta): {nome} -> {link}", file=sys.stderr)
        return
    os.makedirs(os.path.dirname(alvo), exist_ok=True)
    limpar(alvo)
    os.symlink(link, alvo)


def extrair_zip(arq, base, limite, senha, listar):
    with zipfile.ZipFile(arq) as z:
        if senha:
            z.setpassword(senha.encode())
        infos = z.infolist()
        limite.declarado(sum(i.file_size for i in infos), len(infos))
        for i in infos:
            alvo = destino(base, i.filename)
            if i.file_size > 100 << 20 and i.file_size > TAXA_SUSPEITA * max(i.compress_size, 1):
                raise Recusa(f"taxa de compressão suspeita ({i.file_size // max(i.compress_size, 1)}:1) em {i.filename}")
            if listar:
                print(f"{i.file_size:>14}  {i.filename}")
            if listar or alvo is None:
                continue
            limite.entrada()
            modo = (i.external_attr >> 16) & 0xFFFF
            if i.is_dir():
                limpar(alvo)
                os.makedirs(alvo, exist_ok=True)
            elif stat.S_ISLNK(modo):
                if i.file_size > 4096:
                    raise Recusa(f"link simbólico grande demais: {i.filename}")
                criar_link(base, alvo, z.read(i).decode("utf-8", "replace"), i.filename)
            else:
                with z.open(i) as origem:
                    gravar(origem, alvo, limite, stat.S_IMODE(modo))


def e_tar(arq):
    """Para o Python, um arquivo que começa com zeros é um tar vazio; um disco inteiro também começa assim."""
    if not tarfile.is_tarfile(arq):
        return False
    with tarfile.open(arq, "r|*") as t:
        return t.next() is not None or os.path.getsize(arq) <= 10240


def extrair_tar(arq, base, limite, listar):
    # Em fluxo ("r|*"): uma passada só, sem guardar a lista de entradas.
    with tarfile.open(arq, "r|*") as t:
        for m in t:
            alvo = destino(base, m.name)
            if listar:
                print(f"{m.size:>14}  {m.name}")
            if listar or alvo is None:
                continue
            limite.entrada()
            if m.isdir():
                limpar(alvo)
                os.makedirs(alvo, exist_ok=True)
            elif m.issym():
                criar_link(base, alvo, m.linkname, m.name)
            elif m.islnk():
                origem = destino(base, m.linkname)
                if origem is None or os.path.islink(origem) or not os.path.isfile(origem):
                    raise Recusa(f"hardlink para o que não foi extraído: {m.name} -> {m.linkname}")
                os.makedirs(os.path.dirname(alvo), exist_ok=True)
                limpar(alvo)
                try:
                    os.link(origem, alvo)
                except OSError:
                    shutil.copy2(origem, alvo)
            elif m.isreg():
                with t.extractfile(m) as origem:
                    gravar(origem, alvo, limite, stat.S_IMODE(m.mode))
            else:
                print(f"extrair: ignorado (dispositivo ou FIFO): {m.name}", file=sys.stderr)


def sete_z():
    for nome in ("7zz", "7z", "7za"):
        caminho = shutil.which(nome)
        if caminho:
            return caminho
    raise Recusa("formato que só o 7-Zip abre, e não há 7zz/7z no PATH")


def extrair_7z(arq, base, limite, senha, listar):
    sz = sete_z()
    senha_arg = ["-p" + (senha or ""), "-spd", "-scsUTF-8"]  # -spd: nome é nome, não curinga
    lista = subprocess.run([sz, "l", "-slt", "-ba", *senha_arg, arq], capture_output=True, text=True, errors="replace")
    if lista.returncode != 0:
        msg = (lista.stderr or lista.stdout).strip().splitlines()
        raise Recusa("o 7-Zip não abriu o arquivo: " + (msg[-1] if msg else f"saída {lista.returncode}"))
    entradas, links = [], []
    for bloco in lista.stdout.split("\n\n"):
        campos = dict(l.split(" = ", 1) for l in bloco.splitlines() if " = " in l)
        if "Path" not in campos:
            continue
        entradas.append((campos["Path"], int(campos.get("Size") or 0)))
        modo = (campos.get("Attributes") or "").split()
        if len(modo) > 1 and len(modo[-1]) == 10 and modo[-1].startswith("l"):
            links.append(campos["Path"])
    limite.declarado(sum(s for _, s in entradas), len(entradas))
    pelos_links = {l.replace("\\", "/").strip("/") + "/" for l in links}
    for nome, tamanho in entradas:
        destino(base, nome)
        texto = nome.replace("\\", "/")
        if any(texto.startswith(p) for p in pelos_links):
            raise Recusa(f"o caminho passa por um link do próprio arquivo: {nome}")
        if listar:
            print(f"{tamanho:>14}  {nome}")
    if listar:
        return
    # Primeiro tudo menos os links, que o 7-Zip grava sem conferir para onde
    # apontam; depois cada link, conferido aqui.
    excluir = os.path.join(base, ".extrair-links")
    with open(excluir, "w", encoding="utf-8") as f:
        f.writelines(l + "\n" for l in links)
    proc = subprocess.Popen([sz, "x", "-y", "-bd", "-bso0", "-bsp0", *senha_arg, "-x@" + excluir, "-o" + base, arq])
    try:
        # O 7-Zip grava sozinho: o tamanho da pasta é vigiado enquanto ele roda.
        while proc.poll() is None:
            time.sleep(0.5)
            if tamanho_pasta(base) > limite.max_bytes:
                raise Recusa(f"passou de {gb(limite.max_bytes)} extraídos: bomba de descompressão? (use --max-gb)")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.unlink(excluir)
    if proc.returncode not in (0, 1):  # 1 = aviso do 7-Zip, o arquivo saiu
        raise Recusa(f"o 7-Zip saiu com {proc.returncode}")
    for nome in links:
        alvo = destino(base, nome)
        if alvo is None:
            continue
        r = subprocess.run([sz, "e", "-so", *senha_arg, arq, nome], capture_output=True)
        if r.returncode != 0 or len(r.stdout) > 4096:
            raise Recusa(f"não leu o link {nome}")
        criar_link(base, alvo, r.stdout.decode("utf-8", "replace"), nome)
    conferir_pasta(base, limite)


def tamanho_pasta(base):
    total = 0
    for raiz, _, arquivos in os.walk(base):
        for a in arquivos:
            try:
                total += os.lstat(os.path.join(raiz, a)).st_size
            except OSError:
                pass
    return total


def conferir_pasta(base, limite):
    """Depois do 7-Zip: links para fora saem, e o total e a contagem valem."""
    n = 0
    for raiz, pastas, arquivos in os.walk(base):
        for a in pastas + arquivos:
            n += 1
            p = os.path.join(raiz, a)
            if os.path.islink(p) and not dentro(base, p):
                print(f"extrair: link removido (aponta para fora da pasta): {os.path.relpath(p, base)} -> {os.readlink(p)}", file=sys.stderr)
                os.unlink(p)
    limite.arquivos = n
    if n > limite.max_arquivos:
        raise Recusa(f"mais de {limite.max_arquivos} entradas (use --max-arquivos)")
    limite.soma(tamanho_pasta(base))


def pasta_padrao(arq):
    nome = os.path.basename(arq)
    for s in SUFIXOS:
        if nome.lower().endswith(s):
            return nome[: -len(s)]
    raiz, ext = os.path.splitext(nome)
    return raiz if ext else nome + ".d"


def main():
    ap = argparse.ArgumentParser(prog="extrair", description="Descompacta sem deixar nada sair da pasta (Zip Slip) e com limite de tamanho (bomba de descompressão).")
    ap.add_argument("arquivo")
    ap.add_argument("pasta", nargs="?", help="destino, novo ou vazio (padrão: o nome do arquivo sem extensão)")
    ap.add_argument("--max-gb", type=float, help="máximo extraído em GB (padrão: espaço livre menos 1 GB, até 50 GB)")
    ap.add_argument("--max-arquivos", type=int, default=1_000_000, help="máximo de entradas (padrão: 1.000.000)")
    ap.add_argument("--senha", help="senha do zip/7z/rar")
    ap.add_argument("--listar", action="store_true", help="só confere e lista, sem extrair")
    o = ap.parse_args()

    arq = os.path.abspath(o.arquivo)
    if not os.path.isfile(arq):
        ap.error(f"não existe: {o.arquivo}")
    base = os.path.abspath(o.pasta or pasta_padrao(arq))
    criada = not os.path.lexists(base)
    if not criada and (os.path.islink(base) or not os.path.isdir(base) or os.listdir(base)):
        ap.error(f"a pasta tem de ser nova ou vazia: {base}")
    pai = os.path.dirname(base)
    if o.max_gb is not None:
        max_bytes = int(o.max_gb * GB)
    else:
        livre = shutil.disk_usage(pai if os.path.isdir(pai) else ".").free
        max_bytes = max(min(livre - GB, 50 * GB), 0)
    limite = Limite(max_bytes, o.max_arquivos)

    if not o.listar:
        os.makedirs(base, exist_ok=True)
    try:
        if zipfile.is_zipfile(arq):
            extrair_zip(arq, base, limite, o.senha, o.listar)
        elif e_tar(arq):
            extrair_tar(arq, base, limite, o.listar)
        else:
            extrair_7z(arq, base, limite, o.senha, o.listar)
    except (Recusa, zipfile.BadZipFile, tarfile.TarError, RuntimeError, OSError, EOFError) as e:
        if not o.listar:
            shutil.rmtree(base, ignore_errors=True) if criada else limpar_conteudo(base)
        print(f"extrair: recusado: {e}", file=sys.stderr)
        return 1
    if not o.listar:
        n = limite.arquivos
        print(f"{base}: {n} entrada{'s' if n != 1 else ''}, {gb(limite.bytes)}")
    return 0


def limpar_conteudo(base):
    for a in os.listdir(base):
        p = os.path.join(base, a)
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            os.unlink(p)


if __name__ == "__main__":
    sys.exit(main())
