"""Os textos que estão num pacote dentro do programa: o .asar do Electron, o .nw, o .love, o .obb e os .pak da Unreal.

A mesa abre o pacote e trata o que há nele como um lugar qualquer: os mesmos leitores servem. Na volta, refaz o pacote com o que
mudou, ou põe ao lado outro que o jogo carrega por cima.
"""

import filecmp
import hashlib
import json
import mmap
import os
import re
import shutil
import struct
import subprocess
import zipfile

import apk
import formatos
import textos
from nucleo import ESPERADOS, achar, dica_ferramenta
from textos_jogos import Jogo


class Dentro:
    """O que há num pacote, com a mesma cara de uma pasta: `nomes`, `ler`, `tamanho` e `arquivo`."""

    def __init__(self, caminho, soltar):
        self.caminho, self.soltar, self.nomes = caminho, soltar, []
        self.abrir()

    def arquivo(self, n):
        dest = os.path.join(self.soltar("de-dentro"), os.path.basename(n))
        with open(dest, "wb") as f:
            f.write(self.ler(n))
        return dest


class DentroDoZip(Dentro):
    """Um zip, lido sem descompactar, com o nome que tiver; ou no fim de um programa, como nos jogos LÖVE prontos."""

    def abrir(self):
        self.z = zipfile.ZipFile(self.caminho)
        if any(i.flag_bits & 1 for i in self.z.infolist()):
            raise formatos.Erro("o pacote tem senha")
        self.nomes = [i.filename for i in self.z.infolist() if not i.is_dir()]
        self.antes = min((i.header_offset for i in self.z.infolist()), default=0)

    def ler(self, n):
        return self.z.read(n)

    def tamanho(self, n):
        return self.z.getinfo(n).file_size

    def arquivo(self, n):
        dest = os.path.join(self.soltar("de-dentro"), os.path.basename(n))
        with self.z.open(n) as de, open(dest, "wb") as para:
            shutil.copyfileobj(de, para, 1 << 20)
        return dest

    def refazer(self, mudou, dest):
        parte, resta, jar = dest + ".parcial", dict(mudou), self.caminho.lower().endswith(".jar")
        crus = {os.path.splitext(i.filename)[1] for i in self.z.infolist() if i.compress_type == 0 and i.file_size > 32}
        w = apk.EscritorApk(parte)
        try:
            for i in self.z.infolist():
                # Um .jar assinado com um arquivo trocado não abre: sem a assinatura, abre.
                if i.is_dir() or i.filename in w.nomes or jar and apk.ASSINATURA_V1.match(i.filename) and not i.filename.endswith(".MF"):
                    continue
                if i.filename in resta:
                    w.por(i.filename, resta.pop(i.filename), i.compress_type != 0)
                else:
                    w.copiar(self.z, i)
            for n, b in resta.items():  # a Unreal só lê do .obb o que está sem comprimir, como os outros de lá
                w.por(n, b, False if os.path.splitext(n)[1] in crus else None)
            w.fechar()
        except BaseException:
            w.abortar()
            os.remove(parte)
            raise
        if not self.antes:
            return os.replace(parte, dest)
        with open(self.caminho, "rb") as de, open(dest, "wb") as para, open(parte, "rb") as z:  # o programa, e o zip novo no fim dele
            falta = self.antes
            while b := de.read(min(falta, 1 << 20)):
                para.write(b)
                falta -= len(b)
            shutil.copyfileobj(z, para, 1 << 20)
        return os.remove(parte)


class DentroDoAsar(Dentro):
    """O pacote dos programas feitos com o Electron."""
    BLOCO = 4 << 20

    def abrir(self):
        with open(self.caminho, "rb") as f:
            cab = f.read(16)
            if len(cab) < 16 or formatos.u32(cab, 0) != 4:
                raise formatos.Erro("não é um .asar")
            self.base = 8 + formatos.u32(cab, 4)
            self.indice = json.loads(f.read(formatos.u32(cab, 12)))
        self.onde = {}
        self.andar(self.indice, "")
        self.nomes = list(self.onde)

    def andar(self, no, pre):
        for nome, x in no.get("files", {}).items():
            if "files" in x:
                self.andar(x, f"{pre}{nome}/")
            elif "offset" in x:
                self.onde[pre + nome] = x

    def ler(self, n):
        x = self.onde[n]
        with open(self.caminho, "rb") as f:
            f.seek(self.base + int(x["offset"]))
            return f.read(int(x["size"]))

    def tamanho(self, n):
        return int(self.onde[n]["size"])

    def refazer(self, mudou, dest):
        for n in mudou:
            if n not in self.onde:
                *pastas, nome = n.split("/")
                no = self.indice
                for p in pastas:
                    no = no["files"].setdefault(p, {"files": {}})
                self.onde[n] = no["files"][nome] = {}
        conteudo, lugar = {}, 0
        antes = {n: (int(x["offset"]), int(x["size"])) for n, x in self.onde.items() if x}
        for n, x in self.onde.items():
            b = mudou.get(n)
            if b is not None:
                if isinstance(b, str):
                    with open(b, "rb") as f:
                        b = f.read()
                conteudo[n] = b
                x["size"] = len(b)
                if "integrity" in x or not antes.get(n):
                    x["integrity"] = {"algorithm": "SHA256", "hash": hashlib.sha256(b).hexdigest(), "blockSize": self.BLOCO,
                                      "blocks": [hashlib.sha256(b[i:i + self.BLOCO]).hexdigest() for i in range(0, max(len(b), 1), self.BLOCO)]}
            x["offset"] = str(lugar)
            lugar += int(x["size"])
        j = json.dumps(self.indice, ensure_ascii=False, separators=(",", ":")).encode()
        cheio = j + b"\0" * (-len(j) % 4)
        with open(self.caminho, "rb") as de, open(dest, "wb") as para:
            para.write(struct.pack("<IIII", 4, len(cheio) + 8, len(cheio) + 4, len(j)) + cheio)
            for n in self.onde:
                if n in conteudo:
                    para.write(conteudo[n])
                    continue
                ini, resta = antes[n]
                de.seek(self.base + ini)
                while resta:
                    b = de.read(min(resta, 1 << 20))
                    if not b:
                        raise formatos.Erro(f"{n}: o pacote acaba antes da hora")
                    para.write(b)
                    resta -= len(b)


class Aninhado(Jogo):
    """Um pacote que volta refeito, com os textos dos arquivos de dentro."""

    def __init__(self, lugar, para, nome, dentro, colher):
        super().__init__()
        self.lugar, self.para, self.arquivo, self.dentro = lugar, para, nome, dentro
        self.meus = {nome}
        self.colher(colher)

    def colher(self, colher):
        self.c = c = colher(self.dentro, self.para)
        for n, x in c.leitores.items():
            self.itens |= {f"{n}|{k}": t for k, t in x.itens.items()}
            self.avisos += x.avisos
            for li, ts in x.prontas.items():
                self.prontas.setdefault(li, {}).update({f"{n}|{k}": t for k, t in ts.items()})
        self.pronta = not self.itens and bool(c.ja or c.escolher)

    def letras(self, usa):
        r = {n: (lambda n=n: self.dentro.ler(n)) for n in self.dentro.nomes if textos.FONTE.search(n) and self.dentro.tamanho(n) < textos.GRANDE}
        for x in self.c.leitores.values():
            if isinstance(x, Jogo):
                r |= x.letras(usa)
        return {f"{self.arquivo}|{n}": f for n, f in r.items()}

    def mudou(self, trocas):
        """{nome dentro do pacote: conteúdo} do que muda."""
        minhas = {n.split("|", 1)[1]: b for n, b in self.completadas.items() if n.startswith(self.arquivo + "|")}
        for x in self.c.leitores.values():
            if isinstance(x, Jogo):
                x.completadas = minhas
        r = self.c.gravar({tuple(k.split("|", 1)): t for k, t in trocas.items()}) if self.itens else dict(self.c.escolher)
        self.ruins = [f"{self.arquivo}: {n}" for n in self.c.ruins]
        return r | {n: b for n, b in minhas.items() if "|" not in n} if r else {}

    def gravar(self, trocas):
        mudou = self.mudou(trocas)
        if not mudou:
            return {}
        return {self.arquivo: self.refeito(mudou, os.path.basename(self.arquivo))}

    def refeito(self, mudou, nome):
        """O caminho do pacote novo, já lido de novo para conferir."""
        dest = os.path.join(self.lugar.soltar("refeito"), nome)
        self.dentro.refazer(mudou, dest)
        novo = type(self.dentro)(dest, self.lugar.soltar)
        for n, b in mudou.items():
            if n not in novo.nomes or not (filecmp.cmp(novo.arquivo(n), b, shallow=False) if isinstance(b, str) else novo.ler(n) == b):
                raise formatos.Erro(f"{nome}: {n} não ficou igual ao que escrevi")
        return dest


# ─── Unreal ─────────────────────────────────────────────────────────────────


def _repak(*argv):
    if not achar("repak"):
        raise formatos.Erro(dica_ferramenta("repak"))
    p = subprocess.run([achar("repak"), *argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800)
    if p.returncode:
        raise formatos.Erro(p.stderr.decode("utf-8", "replace").strip().split("\n")[-1] or "o repak não abriu o pacote")
    return p.stdout


class DentroDosPak(Dentro):
    """Tudo o que há nos .pak de uma pasta Paks. Vale o do último que o jogo carrega, como faz a Unreal."""
    RAIZ = "../../../"

    def __init__(self, caminhos, soltar):
        self.caminhos = sorted([caminhos] if isinstance(caminhos, str) else caminhos, key=self.ordem)
        super().__init__(self.caminhos[0], soltar)

    @staticmethod
    def ordem(c):
        m = re.search(r"(?:_(\d+))?_P\.pak$", c)
        return (int(m[1] or 0) + 1 if m else 0), c

    def abrir(self):
        self.de, self.fechados, self.versao = {}, [], "V11"
        for c in self.caminhos:
            try:
                info = dict(x.split(": ", 1) for x in _repak("info", c).decode("utf-8", "replace").splitlines() if ": " in x)
                if info.get("encrypted index") == "true":
                    raise formatos.Erro("o índice está cifrado com uma chave do jogo")
                self.versao = info.get("version", self.versao)
                for n in _repak("list", c).decode("utf-8", "replace").splitlines():
                    self.de[n] = c
            except ESPERADOS as x:
                self.fechados.append((os.path.basename(c), str(x)))
        # Os textos do próprio motor são de quem desenvolve; os do jogo ficam na pasta dele.
        self.nomes = sorted(n for n in self.de if not n.startswith("Engine/"))

    def ler(self, n):
        try:
            return _repak("get", self.de[n], n)
        except ESPERADOS as x:
            self.fechados.append((f"{n}, do {os.path.basename(self.de[n])}", str(x)))
            return b""

    def tamanho(self, _):
        return 0  # o índice do pacote não conta; os de texto são pequenos

    def refazer(self, mudou, dest):
        """Um pacote só com o que mudou: o nome acabado em _P faz o jogo dar a vez a ele."""
        pasta = self.soltar("pak")
        for n, b in mudou.items():
            c = formatos.seguro(pasta, n)
            os.makedirs(os.path.dirname(c), exist_ok=True)
            if isinstance(b, str):
                shutil.copyfile(b, c)
            else:
                with open(c, "wb") as f:
                    f.write(b)
        _repak("pack", "--quiet", "--mount-point", self.RAIZ, "--version", self.versao, pasta, dest)


def locmeta(b, novas):
    """O .locmeta B com as línguas NOVAS na lista das que o jogo traz; None se ele não tem lista."""
    x = textos.Locres.__new__(textos.Locres)
    x.b, x.o = b, 17
    if b[:16] != bytes.fromhex("4fee4ca1684855836c4c46bd70da507c") or b[16] < 1:
        return None
    x.texto(), x.texto()
    ini, linguas = x.o, []
    for _ in range(x.le("i")):
        linguas.append(x.texto())
    linguas += [n for n in novas if n not in linguas]
    return b[:ini] + struct.pack("<i", len(linguas)) + b"".join(map(x.escreve, linguas)) + b[x.o:]


class Unreal(Aninhado):
    """Os .pak de um jogo da Unreal: ele ganha um pacote a mais, com as traduções no lugar das do jogo e na língua nova."""
    nome = "Unreal"

    @classmethod
    def achar(cls, lugar, para, colher):
        pastas = {}
        for n in lugar.nomes:
            if m := re.match(r"((?:.*/)?Paks/)(?:.*/)?[^/]+\.pak$", n) or len(lugar.nomes) == 1 and re.match(r"()[^/]+\.pak$", n):
                pastas.setdefault(m[1], []).append(n)
        r = []
        for p, ns in sorted(pastas.items()):
            dentro = DentroDosPak([lugar.arquivo(n) for n in ns], lugar.soltar)
            r.append(cls(lugar, para, p, ns, dentro, colher))
        return r

    def __init__(self, lugar, para, pasta, nomes, dentro, colher):
        self.pasta, self.paks = pasta, nomes
        super().__init__(lugar, para, pasta.rstrip("/"), dentro, colher)
        self.meus = set(nomes)
        for n, x in dentro.fechados:
            self.avisos.append(f"não deu para abrir {n} ({x}): os textos dele ficaram como eram")
        if any(n.lower().endswith(".sig") and n.startswith(pasta) for n in lugar.nomes):
            self.avisos.append("os pacotes deste jogo são assinados: se ele recusar o pacote novo, a tradução não aparece")

    def mudou(self, trocas):
        r = super().mudou(trocas)
        for n in [n for n in r if re.search(r"/Localization/[^/]+/[^/]+/[^/]+\.locres$", n)]:
            alvo, _, arquivo = n.rsplit("/", 2)
            nova = f"{alvo}/{self.para}/{arquivo}"
            if nova in self.dentro.de:
                continue
            r[nova] = r[n]
            meta = f"{alvo}/{os.path.splitext(arquivo)[0]}.locmeta"
            b = locmeta(self.dentro.ler(meta), [self.para]) if meta in self.dentro.de else None
            if b:
                r[meta] = b
        return r

    def gravar(self, trocas):
        mudou = self.mudou(trocas)
        if not mudou:
            return {}
        principal = min(self.paks, key=lambda n: (DentroDosPak.ordem(n)[0], "pakchunk0" not in n and "global" not in n, n))
        nome = re.sub(r"(?:_\d+)?(?:_P)?\.pak$", "", os.path.basename(principal)) + "_9_P.pak"
        return {self.pasta + nome: self.refeito(mudou, nome)}


# ─── achar os pacotes ───────────────────────────────────────────────────────

PACOTE = re.compile(r"\.(?:asar|pak|pck)$", re.I)  # os que uma pessoa pode dar sozinhos, e que não são um zip
_PROGRAMA = re.compile(r"\.(?:exe|x86_64|x86_32|arm64)$", re.I)
_DA_WEB = re.compile(r"\.data(?:\.gz|\.unityweb)?$", re.I)
_ZIPS = re.compile(r"\.(?:nw|love|obb|obb\.png)$", re.I)
_DO_ELECTRON = re.compile(r"(?:^|/)(?:default_app|electron)\.asar$", re.I)
# O Electron traz no programa a lista do que ele confere: esta marca, a versão da lista, o tamanho dela e um caractere por item.
_FUSIVEIS, _CONFERE_O_ASAR = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX", 4


def abrir(lugar, n, irmaos):
    """O que há no pacote N, ou None se N não é um. IRMAOS: os nomes em minúsculas de tudo o que há em LUGAR."""
    baixo = n.lower()
    if baixo.endswith(".asar"):
        return None if _DO_ELECTRON.search(n) else DentroDoAsar(lugar.arquivo(n), lugar.soltar)
    if _DA_WEB.search(n):
        import textos_unity
        c = lugar.arquivo(n)
        return textos_unity.DadosDaWeb(c, lugar.soltar) if textos_unity.e_da_web(c) else None
    pasta = baixo.rpartition("/")[0] + "/" if "/" in baixo else ""
    if _ZIPS.search(n) or baixo.endswith(".exe") and (pasta + "love.dll" in irmaos or pasta + "nw.dll" in irmaos):
        c = lugar.arquivo(n)
        return DentroDoZip(c, lugar.soltar) if zipfile.is_zipfile(c) else None
    return None


def confere_o_pacote(lugar, n):
    """O programa do Electron que abre o .asar N recusa um pacote mudado?"""
    pasta = os.path.dirname(os.path.dirname(n))
    for e in lugar.nomes:
        if e.lower().endswith(".exe") and os.path.dirname(e) == pasta:
            with open(lugar.arquivo(e), "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
                p = m.find(_FUSIVEIS) + len(_FUSIVEIS)
                if p >= len(_FUSIVEIS) and m[p + 2 + _CONFERE_O_ASAR:p + 3 + _CONFERE_O_ASAR] == b"1":
                    return True
    return False


def termina_em_pck(c):
    """Os jogos do Godot podem vir com o pacote no fim do programa."""
    with open(c, "rb") as f:
        f.seek(max(0, os.path.getsize(c) - 4))
        return f.read(4) == b"GDPC"


def e_pacote(lugar, n):
    """O arquivo N, dado sozinho, é um pacote de jogo?"""
    return bool(PACOTE.search(n) or _DA_WEB.search(n)) or n.lower().endswith(".unity3d") or bool(_PROGRAMA.search(n)) and termina_em_pck(lugar.arquivo(n))


def _godot(lugar, para, colher):
    """Os pacotes do Godot: os .pck, e os que vêm no fim do programa."""
    from textos_godot import DentroDoPck
    r = []
    for n in lugar.nomes:
        solto = n.lower().endswith(".pck")
        if not solto and not _PROGRAMA.search(n) or lugar.tamanho(n) < 100:
            continue
        try:
            c = lugar.arquivo(n)
            if not solto and not termina_em_pck(c):
                continue
            x = Aninhado(lugar, para, n, dentro := DentroDoPck(c, lugar.soltar), colher)
            if dentro.k.algum_cifrado():
                x.avisos.append(f"{os.path.basename(n)} tem partes cifradas: os textos que estão ali ficaram como eram")
        except ESPERADOS:
            continue
        r.append(x)
    return r


def achar_pacotes(lugar, para, colher):
    """Os leitores dos pacotes que há em LUGAR."""
    r, irmaos = [], {n.lower() for n in lugar.nomes}
    for n in lugar.nomes:
        try:
            dentro = abrir(lugar, n, irmaos)
            x = dentro and Aninhado(lugar, para, n, dentro, colher)
            if x and x.itens and isinstance(dentro, DentroDoAsar) and confere_o_pacote(lugar, n):
                x.avisos.append("este programa confere o pacote dele e pode não abrir com o traduzido")
        except ESPERADOS:
            continue
        if x:
            r.append(x)
    return [x for x in (*r, *Unreal.achar(lugar, para, colher), *_godot(lugar, para, colher)) if x.itens or x.avisos or x.pronta]
