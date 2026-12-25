"""Os textos dos jogos feitos com a Unity: nas cenas, nos arquivos de texto que vão dentro delas e no código.

Quem abre os arquivos é a peça `unity-textos` da bancada; aqui se decide o que é para uma pessoa ler. Cada texto é trocado no
lugar dele, e o resto do jogo fica igual."""
import gzip
import json
import os
import re
import struct
import subprocess

import formatos
import textos
from nucleo import achar, dica_ferramenta
from textos_jogos import Jogo
from textos_pacotes import Dentro

_RAIZ = re.compile(r"(?:^|/)(?:globalgamemanagers|data\.unity3d|mainData)$")
_CENAS = re.compile(r"(?:^|/)(?:level\d+|[^/]+\.assets|globalgamemanagers|data\.unity3d|mainData)$")
_CODIGO = re.compile(r"(?:^|/)(?:global-metadata\.dat|Assembly-[^/]*\.dll)$")
_PACOTE = re.compile(r"(?:^|/)StreamingAssets/|(?:^|/)assets/(?!bin/)")
_GRANDE = 1 << 30
# As mensagens que os pacotes de terceiros guardam para quem programa: nomes de função, chaves de montar texto entre aspas, erros.
_DE_QUEM_PROGRAMA = re.compile(r"^[\s\W]*[a-z]|^\s*[.,;:)\]/-]|[a-z][A-Z]\w|\w\(|\w\.\w|_\w|['\"\[]\{\d|\{\d\}['\"\]]|[=<>]{2}|\b(?:null|exceptions?|arguments?|parameters?|assembly|allocators?|buffers?|shaders?|"
                               r"arrays?|delegates?|callbacks?|threads?|sockets?|serializ\w+|deserializ\w+|enumerat\w+|invalid|index|indices|bytes?|strings?|pointers?|prefabs?|components?|GameObjects?|"
                               r"API|SDK|GPU|JSON|URL|RPC|handlers?|instances?|initializ\w+|unsupported|namespace|constructor|interface|methods?|tween\w*)\b", re.M)
_DO_CONTROLE = re.compile(r"^(?:Mouse|Joystick|Debug|Left|Right|D-?Pad)\s\S+$")


class DadosDaWeb(Dentro):
    """O .data de um jogo Unity para navegador: um arquivo atrás do outro."""
    MARCA = b"UnityWebData1.0\0"

    def abrir(self):
        with open(self.caminho, "rb") as f:
            b = f.read()
        self.gz = b[:2] == b"\x1f\x8b"
        self.b = b = gzip.decompress(b) if self.gz else b
        if b[:16] != self.MARCA:
            raise formatos.Erro("não é o pacote de um jogo Unity")
        fim, p, self.itens = formatos.u32(b, 16), 20, {}
        while p < fim:
            ini, tam, n = struct.unpack_from("<3I", b, p)
            self.itens[b[p + 12:p + 12 + n].decode()] = ini, tam
            p += 12 + n
        self.nomes = list(self.itens)

    def ler(self, n):
        ini, tam = self.itens[n]
        return self.b[ini:ini + tam]

    def tamanho(self, n):
        return self.itens[n][1]

    def refazer(self, mudou, dest):
        cs = {}
        for n in [*self.nomes, *(n for n in mudou if n not in self.itens)]:
            cs[n] = mudou.get(n)
            if isinstance(cs[n], str):
                with open(cs[n], "rb") as f:
                    cs[n] = f.read()
            elif cs[n] is None:
                cs[n] = self.ler(n)
        p = fim = 20 + sum(12 + len(n.encode()) for n in cs)
        cab = self.MARCA + struct.pack("<I", fim)
        for n, c in cs.items():
            cab += struct.pack("<3I", p, len(c), len(n.encode())) + n.encode()
            p += len(c)
        b = cab + b"".join(cs.values())
        with open(dest, "wb") as f:
            f.write(gzip.compress(b, 6, mtime=0) if self.gz else b)


def e_da_web(c):
    with open(c, "rb") as f:
        if f.read(2) != b"\x1f\x8b":
            f.seek(0)
            return f.read(16) == DadosDaWeb.MARCA
        f.seek(0)
        try:
            return gzip.GzipFile(fileobj=f).read(16) == DadosDaWeb.MARCA
        except (OSError, EOFError):
            return False


def _tipo(b):
    """A terminação que o conteúdo B teria se fosse um arquivo solto: dentro da Unity ela se perde."""
    s = b[:4000].decode("utf-8-sig", "replace").lstrip()
    if s[:1] in "{[" and s:
        return ".json"
    if s[:1] == "<":
        return ".xml"
    li = [x for x in s.split("\n")[:12] if x.strip()][:-1]
    for d in ",;\t":
        if len(li) > 2 and min(x.count(d) for x in li) and max(x.count(d) for x in li[:1]) >= 1 and (d != "," or len({x.count(d) for x in li}) < 4):
            return ".csv"
    return ".srt" if " --> " in s else ".txt"


class Unity(Jogo):
    """Os textos de um jogo Unity, numa pasta, num APK ou no .data dele."""
    nome = "Unity"

    @classmethod
    def achar(cls, lugar, para):
        r = []
        for n in lugar.nomes:
            raiz = os.path.dirname(n) + "/" if "/" in n else ""
            if _RAIZ.search(n) and raiz not in [x.raiz for x in r]:
                r.append(cls(lugar, para, n, raiz))
        return [x for x in r if x.itens or x.avisos]

    def __init__(self, lugar, para, arquivo, raiz):
        super().__init__()
        self.lugar, self.arquivo, self.raiz, self.onde, self.anexos, self.fontes_tmp = lugar, arquivo, raiz, {}, {}, {}
        dela = [n for n in lugar.nomes if n.startswith(raiz)]
        app = raiz[:-len("bin/Data/")] if raiz.endswith("assets/bin/Data/") else None
        meus = [n for n in dela if _CENAS.search(n) and "/" not in n[len(raiz):] or _CODIGO.search(n)]
        fechados = 0
        for n in dela if app is None else [n for n in lugar.nomes if n.startswith(app)]:
            if _PACOTE.search(n) and n not in meus and lugar.tamanho(n) > 100 and not n.endswith((".json", ".mp4", ".resS", ".resource", ".hash")) and self.comeca(n):
                if "/aa/" in n:  # os do Addressables têm a soma anotada num catálogo, e o jogo a confere
                    fechados += 1
                else:
                    meus.append(n)
        self.meus = set(meus)
        if any(n.endswith(".split0") for n in dela):
            self.avisos.append("parte das cenas deste jogo vem cortada em pedaços (.split), que ainda não sei juntar: os textos delas ficaram como eram")
        if fechados:
            self.avisos.append(f"{fechados} pacotes deste jogo têm a soma conferida por ele (Addressables): os textos deles ficaram como eram")
        for n in [n for n in meus if lugar.tamanho(n) > _GRANDE]:
            meus.remove(n)
            self.avisos.append(f"{os.path.basename(n)} é grande demais para abrir na memória: os textos dele ficaram como eram")
        if not achar("unity-textos"):
            self.avisos.append(dica_ferramenta("unity-textos"))
            return
        self.caminhos, pasta = {}, lugar.soltar("unity")
        bases = [os.path.basename(n) for n in meus]
        for i, n in enumerate(meus):
            if bases.count(os.path.basename(n)) == 1:
                self.caminhos[n] = lugar.arquivo(n)
            else:  # dois com o mesmo nome não podem ir para o mesmo lugar
                self.caminhos[n] = os.path.join(pasta, f"{i}-{os.path.basename(n)}")
                with open(self.caminhos[n], "wb") as f:
                    f.write(lugar.ler(n))
        r = self.peca(anexos=pasta)
        self.avisos += r["avisos"]
        self.fontes_tmp = {k: v and set(v) for k, v in r["fontes"].items()}
        nomes = set(r["nomes"])
        for n, parte, i, ini, fim, classe, t, fonte in r["textos"]:
            if classe == "codigo":
                bom = " " in t.strip() and textos.frase(t) and not _DE_QUEM_PROGRAMA.search(t) and not _DO_CONTROLE.match(t) and t not in nomes
            elif classe.endswith("*"):  # um script do jogo: não dá para saber para que serve cada campo
                bom = textos.frase(t) and " " in t.strip() and t not in nomes
            else:
                bom = textos.vale(t)
            if bom:
                c = self.chave(f"{parte or os.path.basename(n)}:{classe.rstrip('*') or 'script'}:{i}")
                self.itens[c], self.onde[c] = t, (n, parte, i, ini, fim, fonte)
        nomes = {f"{n}|{parte}|{i}": (nome, x) for n, parte, i, *x, nome, c in r["anexos"] for x in [(n, parte, i, *x, c)]}
        _, de_outras = textos.conjuntos([f"{k}/{v[0]}.x" for k, v in nomes.items()], para)
        de_outras |= {x for x in textos.conjuntos([f"{v[0]}.x" for v in nomes.values()], para)[1]}
        for k, (nome, x) in nomes.items():
            if f"{nome}.x" in de_outras or os.path.getsize(x[5]) > textos.GRANDE:
                continue
            with open(x[5], "rb") as f:
                b = f.read()
            y = None if b"\0" in b[:64] else textos.ler(nome + _tipo(b), b)
            for c, t in y.itens.items() if y else ():
                m = self.chave(f"{nome}:{c}")
                self.itens[m], self.onde[m] = t, (k, c)
            if y:
                self.anexos[k] = y, x

    def comeca(self, n):
        """N é um pacote da Unity? Num zip, abrir cada um custa caro: os que não têm cara de um ficam de fora."""
        if n.lower().endswith((".png", ".jpg", ".ogg", ".wav", ".mp3", ".bank", ".txt", ".xml", ".csv", ".dll", ".so", ".ttf", ".otf", ".html", ".js")) or self.lugar.tamanho(n) > _GRANDE:
            return False
        with open(self.lugar.arquivo(n), "rb") as f:
            return f.read(8) == b"UnityFS\0"

    def peca(self, **pedido):
        pasta = self.lugar.soltar("unity-pedido")
        entra, sai = (os.path.join(pasta, x) for x in ("pedido.json", "resposta.json"))
        with open(entra, "w", encoding="utf-8") as f:
            json.dump({"arquivos": self.caminhos, "saida": sai, **pedido}, f)
        p = subprocess.run([achar("unity-textos"), entra], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=3600)
        if p.returncode:
            raise formatos.Erro(p.stderr.decode("utf-8", "replace").strip().split("\n")[-1] or "a memória não chegou para abrir os arquivos deste jogo")
        with open(sai, encoding="utf-8") as f:
            return json.load(f)

    def gravar(self, trocas):
        troca, anexos, sem = {}, {}, set()
        for c, t in self.novos(trocas).items():
            if len(self.onde[c]) == 2:
                k, chave = self.onde[c]
                anexos.setdefault(k, {})[chave] = t
                continue
            n, parte, i, ini, fim, fonte = self.onde[c]
            if letras := self.fontes_tmp.get(fonte):
                t, faltam = textos.caber(t, letras)
                sem |= faltam
            troca.setdefault(n, {}).setdefault(parte, {}).setdefault(str(i), []).append([ini, fim, t])
        pasta = self.lugar.soltar("unity-novos")
        for j, (k, ts) in enumerate(anexos.items()):
            y, (n, parte, i, ini, fim, _) = self.anexos[k]
            c = os.path.join(pasta, f"anexo{j}")
            with open(c, "wb") as f:
                f.write(y.gravar(ts))
            troca.setdefault(n, {}).setdefault(parte, {})[str(i)] = [[ini, fim, {"de": c}]]
        if sem:
            self.avisos.append(f"uma fonte do jogo não tem {' '.join(sorted(sem)[:12])}: onde ele a usar, essas letras saem como um quadrado")
        return self.peca(trocas=troca, pasta=pasta) if troca else {}
