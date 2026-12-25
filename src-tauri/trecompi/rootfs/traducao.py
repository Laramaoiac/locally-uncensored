"""O mesmo app, jogo, site ou documento em outra língua.

O `textos` sabe onde está o que uma pessoa lê dentro de cada tipo de arquivo, e o comando `traduzir` passa isso para outra
língua aqui no aparelho. Aqui os dois se juntam: colher tudo, traduzir de uma vez só, gravar, ler de novo para conferir e deixar a
tabela textos/textos.csv para quem quiser corrigir e montar de novo.
"""

import collections
import csv
import functools
import io
import json
import os
import re
import shutil
import struct
import subprocess
import zipfile

import apk
import idioma
import textos
import textos_jogos
from documentos import ABERTO
from identidade import identificar, nomes_da_pasta
from nucleo import Falha, achar, chave, dica_ferramenta, tamanho_legivel, tradutor_aqui

CABECA = ("arquivo", "chave", "original", "tradução", "aviso")
NAO_SAIU = "não saiu uma tradução que preste: ficou o original"
# O que o programa grava enquanto roda, as peças da cópia de um site, e a ficha do app, onde só há o nome dele.
_FORA = re.compile(r"(?:^|/)(?:\.[^/]+|__MACOSX|saves?|logs?|cache|_copia)/|(?:^|/)AndroidManifest\.xml$", re.I)
# O programa acha estes arquivos pelo nome: a versão traduzida sai com o mesmo.
_PELO_NOME = re.compile(r"\.(?:win|droid|unx|ios|locres|arsc|strings|pak|rpy|properties|lang)$", re.I)


_FONTE = re.compile(r"\.(?:ttf|otf|woff2?)$", re.I)


def milhar(n):
    return f"{n:,}".replace(",", ".")


# ─── de onde vêm os textos ──────────────────────────────────────────────────


class Solto:
    """Um arquivo só."""

    def __init__(self, caminho):
        self.caminho, self.nomes = caminho, [os.path.basename(caminho)]

    def arquivo(self, _):
        return self.caminho

    def tamanho(self, n):
        return os.path.getsize(self.arquivo(n))

    def ler(self, n):
        with open(self.arquivo(n), "rb") as f:
            return f.read()


class Pasta(Solto):
    def __init__(self, raiz):
        self.raiz = raiz
        self.nomes = [n for n in nomes_da_pasta(raiz) if os.path.isfile(self.arquivo(n))]  # um atalho pode não levar a nada

    def arquivo(self, n):
        return os.path.join(self.raiz, n)


class Pacote(Solto):
    """Um zip, lido sem descompactar."""

    def __init__(self, caminho, soltar):
        self.caminho, self.z, self.soltar = caminho, zipfile.ZipFile(caminho), soltar
        self.nomes = [i.filename for i in self.z.infolist() if not i.is_dir()]
        if any(i.flag_bits & 1 for i in self.z.infolist()):
            raise Falha("o pacote tem senha")

    def arquivo(self, n):
        """N fora do zip, para quem precisa de um arquivo de verdade."""
        dest = os.path.join(self.soltar("do-zip"), os.path.basename(n))
        with self.z.open(n) as de, open(dest, "wb") as para:
            shutil.copyfileobj(de, para, 1 << 20)
        return dest

    def tamanho(self, n):
        return self.z.getinfo(n).file_size

    def ler(self, n):
        return self.z.read(n)


class Colheita:
    """Os textos de um lugar: o leitor de cada arquivo e o que o próprio programa já traz na língua pedida."""

    def __init__(self, lugar, para, sozinho=False):
        self.lugar, self.para, self.sozinho = lugar, para, sozinho
        self.leitores, self.copias, self.ja, self.ruins = {}, {}, [], []
        self.escolher = {}  # os arquivos que fazem o jogo abrir na língua pedida, quando ele já a traz
        self.servem = idioma.servem(para)
        jogos = [] if sozinho else textos_jogos.achar(lugar, para)
        self.meus = {n for x in jogos for n in x.meus}
        bons = [n for n in lugar.nomes if n not in self.meus and (sozinho or textos.pelo_nome(n) and not _FORA.search(n))]
        juntos, de_outras = textos.conjuntos(bons, para)
        for n in bons:
            x = None if n in de_outras else self.abrir(n)
            if x and idioma.detectar(list(x.itens.values())) in self.servem:
                self.ja.append(n)
            elif x:
                self.leitores[n] = x
        for x in jogos:
            if x.pronta or idioma.detectar(list(x.itens.values())) in self.servem:
                self.ja.append(x.arquivo)
                self.escolher |= x.gravar({}) if x.pronta else {}
            elif x.itens or x.avisos:
                self.leitores[x.arquivo] = x
        for j in juntos:
            x = self.leitores.get(j.fonte)
            if not x:
                continue
            if j.novo:
                self.copias[j.fonte] = j.novo
            y = j.pronta and self.abrir(j.pronta)
            if y and x.por_nome:
                x.prontas[self.servem[0]] = {**x.prontas.get(self.servem[0], {}), **y.itens}
            elif y:  # sem nome em cada texto, não dá para saber qual corresponde a qual
                del self.leitores[j.fonte]
                self.ja.append(j.pronta)

    def abrir(self, n):
        if self.sozinho and n.lower().endswith(textos.DOCUMENTOS):
            x = textos.Zip(self.lugar.caminho)
            return x if x.itens else None
        if self.lugar.tamanho(n) > textos.GRANDE and not n.lower().endswith(textos.GAMEMAKER):
            return None
        return textos.ler(n, self.lugar.ler(n), self.sozinho)

    def quantos(self):
        return sum(len(x.itens) for x in self.leitores.values())

    def lingua(self):
        """A língua em que a maior parte está."""
        return idioma.detectar([t for x in self.leitores.values() for t in x.itens.values()])

    def separar(self):
        """({(arquivo, chave): o que o programa já traz traduzido}, os textos que faltam)."""
        prontos, faltam = {}, {}
        for n, x in self.leitores.items():
            for c, t in x.itens.items():
                p = next((x.prontas[li][c] for li in self.servem if c in x.prontas.get(li, ())), "")
                if p.strip() and (p != t or not textos.frase(t)):
                    prontos[n, c] = p
                else:
                    faltam[t] = None
        return prontos, list(faltam)

    def gravar(self, novos):
        """{nome: bytes} do que muda com NOVOS, {(arquivo, chave): texto}. O que não volta igual ao ser lido fica como era, e entra em `ruins`."""
        r = dict(self.escolher)
        for n, x in self.leitores.items():
            trocas = x.novos({c: novos[n, c] for c in x.itens if (n, c) in novos})
            if not trocas:
                continue
            if isinstance(x, textos_jogos.Jogo):
                r |= x.gravar(trocas)
                continue
            b = x.gravar(trocas, self.para) if isinstance(x, textos.Recursos) else x.gravar(trocas)
            if not self.confere(x, n, b, trocas):
                self.ruins.append(n)
                continue
            r[n] = b
            if n in self.copias:
                r[self.copias[n]] = b
        return r

    @staticmethod
    def confere(x, n, b, trocas):
        def igual(t):
            return " ".join(textos.sem_acento(t).split())
        try:
            ha = {igual(t) for t in type(x)(io.BytesIO(b) if isinstance(x, textos.Zip) else b, n).itens.values()}
        except (ValueError, struct.error, KeyError, IndexError, TypeError, apk.ErroApk, zipfile.BadZipFile):
            return False
        return sum(textos.vale(t) and igual(t) not in ha for t in trocas.values()) * 50 <= len(trocas)


def ler_tabela(caminho):
    """{(arquivo, chave): (original, tradução)} de um textos.csv, do jeito que cada planilha o grava."""
    try:
        with open(caminho, "rb") as f:
            t = textos.decodificar(f.read())[2]
    except (OSError, ValueError) as x:
        raise Falha(f"não consegui ler o textos.csv ({x})") from x
    cab = t.split("\n", 1)[0]
    linhas = list(csv.reader(io.StringIO(t, newline=""), delimiter=max(",;\t", key=cab.count)))
    if not linhas or [x.strip().lower() for x in linhas[0][:2]] != ["arquivo", "chave"] or len(linhas[0]) < 4:
        raise Falha("o textos.csv perdeu a primeira linha (arquivo, chave, original, tradução, aviso)")
    return {(x[0], x[1]): (x[2], x[3]) for x in linhas[1:] if len(x) > 3}


# ─── a parte do motor ───────────────────────────────────────────────────────


class Traducao:
    lingua = None  # em que língua entregar; None: na que está
    tabela = None  # {(arquivo, chave): tradução}, do textos.csv que uma pessoa corrigiu
    traduzidas, linhas = (), ()  # as pastas que já passaram por aqui; as linhas da tabela

    def passar_textos(self, lugar, sozinho=False, pular=None, fontes=None):
        """O que muda em LUGAR para ele falar a língua pedida: {nome: bytes}, vazio se não há o que mudar. None se não deu.

        PULAR recebe a colheita e tira dela o que não se traduz. FONTES, {nome: letras}, são as únicas com que o programa escreve."""
        lingua, r = idioma.nome(self.lingua), {}

        def colher():
            c = r["c"] = Colheita(lugar, self.lingua, sozinho)
            if pular:
                pular(c)
            if not c.quantos():
                return f"o jogo já traz {lingua}: passa a abrir nele" if c.escolher else f"já está em {lingua}" if c.ja else "não há aí texto que a mesa saiba trocar"
            de = c.lingua()
            return f"{milhar(c.quantos())} textos em {len(c.leitores)} arquivos" + (f", em {idioma.nome(de)}" if de else "")
        if not self.interna("textos", "Achar os textos", colher, principal=self.destino == "traduz"):
            return None
        c = r["c"]
        if not c.quantos() and c.escolher:
            self.falando = self.lingua
            return c.escolher
        if not c.quantos():
            self.vazio = self.destino == "traduz"
            self.proximo(f"Os textos já estão em {lingua}: não havia o que traduzir." if c.ja else "Não achei textos que a mesa saiba trocar neste arquivo.")
            return {}
        if self.tabela is None:
            prontos, faltam = c.separar()
            feitos = self.no_tradutor(faltam) if faltam else {}
            if feitos is None:
                return None
            novos = {(n, k): (prontos[n, k], "") if (n, k) in prontos else (feitos.get(t, (t, NAO_SAIU))[0], feitos.get(t, (t, NAO_SAIU))[1] or "")
                     for n, x in c.leitores.items() for k, t in x.itens.items()}
            if prontos:
                self.proximo(f"{milhar(len(prontos))} dos textos já vinham traduzidos no próprio arquivo: usei esses.")
        else:
            novos = {(n, k): (self.tabela.get((n, k)) or t, "") for n, x in c.leitores.items() for k, t in x.itens.items()}
        letras = self.completar_letras(lugar, c, novos)
        sem_jeito = self.so_com_as_letras(c, novos, fontes or {})

        def gravar():
            r["mudou"] = c.gravar({k: t for k, (t, _) in novos.items()})
            if r["mudou"]:
                r["mudou"] |= letras
            self.linhas = (*self.linhas, *((n, k, t, *novos[n, k]) for n, x in c.leitores.items() for k, t in x.itens.items()))
            self.escrever_tabela()
            if c.ruins and not r["mudou"]:
                raise Falha("o arquivo não ficou igual ao que escrevi: deixei o original")
            return f"{milhar(sum(novos[n, k][0] != t for n, x in c.leitores.items() for k, t in x.itens.items()))} textos trocados; lidos de novo, conferem"
        if not self.interna("gravar-textos", "Pôr a tradução no lugar", gravar, saida="textos/textos.csv", principal=self.destino == "traduz"):
            return None
        self.contar_avisos(c, novos, sem_jeito)
        if r["mudou"]:
            self.falando = self.lingua
        self.refazer = {"pasta": "textos", "lingua": self.lingua, "desde": 0}
        return r["mudou"]

    def completar_letras(self, lugar, c, novos):
        """{nome: bytes} das fontes de letra do jogo, do app ou do site com as letras que a tradução usa e elas não têm."""
        def letras(ts):
            return "".join(sorted({x for t in ts for x in idioma.sem_codigos(t) if x > " "}))
        usa, antes = letras(t for t, _ in novos.values()), letras(t for x in c.leitores.values() for t in x.itens.values())
        fontes = {n: functools.partial(lugar.ler, n) for n in lugar.nomes if _FONTE.search(n) and n not in c.meus and not _FORA.search(n) and lugar.tamanho(n) < textos.GRANDE}
        jogos = [x for x in c.leitores.values() if isinstance(x, textos_jogos.Jogo)]
        for x in jogos:
            fontes |= x.letras()
        if c.sozinho or not fontes or set(usa) <= set(antes) or not achar("letras"):
            return {}
        pasta, feitas = self.soltar("letras"), {}
        pares = {n: [os.path.join(pasta, f"{i}{d}", os.path.basename(n)) for d in ("", "-nova")] for i, n in enumerate(fontes)}
        for n, (de, para) in pares.items():
            for p in (de, para):
                os.makedirs(os.path.dirname(p))
            with open(de, "wb") as f:
                f.write(fontes[n]())
        pedido = os.path.join(pasta, "pedido.json")
        with open(pedido, "w", encoding="utf-8") as f:
            json.dump({"usa": usa, "antes": antes, "fontes": list(pares.values())}, f, ensure_ascii=False)

        def prontas():
            return [n for n, (_, para) in pares.items() if os.path.isfile(para)]
        if self.externa("letras", "Completar a letra do jogo", ["letras", pedido], precisa=["letras"], principal=False,
                        resumo_ok=lambda: f"{len(prontas())} fontes ganharam as letras que faltavam" if prontas() else "não faltava nenhuma"):
            for n in prontas():
                with open(pares[n][1], "rb") as f:
                    feitas[n] = f.read()
            for t in self.disse("aviso"):
                self.proximo(t)
        for x in jogos:
            x.completadas = feitas
        return feitas

    def so_com_as_letras(self, c, novos, fontes):
        """Troca em NOVOS as letras que as fontes do jogo não têm, e devolve as que não têm jeito."""
        sem_jeito, faltam = collections.Counter(), {}
        for n, x in c.leitores.items():
            escrevem = textos.que_escrevem(x.fontes or fontes)
            letras = textos.letras_comuns(escrevem)
            for k in x.itens if letras else ():
                t, aviso = novos[n, k]
                t, sem = textos.caber(t, letras)
                novos[n, k] = t, aviso
                sem_jeito.update(sem)
                for f, tem in escrevem.items():
                    faltam.setdefault(f, set()).update(a for a in t if a.isalpha() and ord(a) not in tem)
        if faltam := {f: x for f, x in faltam.items() if x}:
            self.proximo("Letras que o jogo não sabe escrever: " + "; ".join(f"em {f}, {' '.join(sorted(x)[:12])}" for f, x in list(faltam.items())[:4]) + ". Onde ele usar essa fonte, elas somem.")
        return sem_jeito

    def contar_avisos(self, c, novos, sem_jeito):
        """O que quem usa precisa saber da tradução que saiu."""
        for x in c.leitores.values():
            for a in x.avisos:
                self.proximo(a[0].upper() + a[1:] + ".")
        if c.ruins:
            self.manual(f"{len(c.ruins)} arquivos não aceitaram a tradução e ficaram como eram: {', '.join(c.ruins[:5])}.")
        if sem_jeito:
            self.manual(f"A letra do jogo não tem {', '.join(x for x, _ in sem_jeito.most_common(12))}: onde aparecerem, essas letras podem sumir da tela.")
        conferir = collections.Counter(a for _, a in novos.values() if a)
        if conferir:
            self.proximo("Para conferir na tabela: " + "; ".join(f"{milhar(n)} com o aviso \"{a}\"" for a, n in conferir.most_common(3)) + ".")
        self.proximo("Cada texto e a tradução dele estão em textos/textos.csv, que abre em planilha. Corrija o que quiser na coluna tradução e mande montar de novo: "
                     "o que você corrigir fica guardado para os próximos trabalhos.")

    def no_tradutor(self, lista):
        """{texto: (tradução, aviso)} da LISTA, ou None se o tradutor não conseguiu."""
        n = len(self.etapas) + 1
        entrada, saida = (os.path.join(self.saida, "logs", f"{x}-{n}.json") for x in ("textos", "traducao"))
        with open(entrada, "w", encoding="utf-8") as f:
            json.dump(lista, f, ensure_ascii=False)
        lingua = idioma.nome(self.lingua)
        if not self.externa("traduzir", f"Traduzir para o {lingua}", [
                "traduzir", "--lista", entrada, "--saida", saida, "--para", self.lingua, "--modelo", lambda: "leve" if self.esforco.id < "N2" else "auto"],
                precisa=["traduzir"], sucesso=lambda: self.etapas[-1].rc == 0 and os.path.isfile(saida), dica_falha=lambda: " ".join(self.disse("erro")[-1:]),
                resumo_ok=lambda: f"{milhar(len(lista))} textos diferentes", rede=None if tradutor_aqui() else "o tradutor vem do Hugging Face na primeira vez (de 0,3 a 1,4 GB)"):
            return None
        for t in self.disse("aviso"):
            self.proximo(t)
        with open(saida, encoding="utf-8") as f:
            return json.load(f)

    def escrever_tabela(self):
        pasta = self.dir("textos")
        with open(os.path.join(pasta, "textos.csv"), "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows((CABECA, *self.linhas))
        with open(os.path.join(self.saida, "logs", "tabela.json"), "w", encoding="utf-8") as f:
            json.dump([[n, k, t] for n, k, _, t, _ in self.linhas], f, ensure_ascii=False)

    def montar_com_a_tabela(self):
        """Refaz o trabalho com as traduções do textos.csv, e guarda as que uma pessoa mudou."""
        self.lingua = self.refazer["lingua"]

        def ler():
            t = ler_tabela(os.path.join(self.saida, "textos", "textos.csv"))
            with open(os.path.join(self.saida, "logs", "tabela.json"), encoding="utf-8") as f:
                antes = {(n, k): x for n, k, x in json.load(f)}
            mudadas = {o: x for k, (o, x) in t.items() if o and x.strip() and x != antes.get(k, x)}
            if mudadas and achar("traduzir"):
                arq = os.path.join(self.saida, "logs", "corrigidas.json")
                with open(arq, "w", encoding="utf-8") as f:
                    json.dump(mudadas, f, ensure_ascii=False)
                subprocess.run([achar("traduzir"), "--guardar", arq, "--para", self.lingua], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            self.tabela = {k: x for k, (_, x) in t.items()}
            return f"{milhar(len(t))} linhas, {milhar(len(mudadas))} corrigidas por você"
        if not self.interna("tabela", "Ler a tabela de textos", ler, principal=True):
            return self.relatorio()
        self.refazer = None
        return self.rodar()

    # ── cada tipo de trabalho ──

    def traduzir(self):
        """--para traduz: o mesmo arquivo, em outra língua."""
        t, alvo = self.ident["tipo"], self.alvo
        if t in ("apk", "xapk", "apks", "aab", "endereco") or os.path.isdir(alvo):
            return self.receita(alvo, self.ident)
        if t == "comum":
            return self.traduzir_documento(alvo, self.ident)
        if zipfile.is_zipfile(alvo):
            with zipfile.ZipFile(alvo) as z:
                apks = any(n.lower().endswith((".apk", ".xapk", ".apks", ".apkm")) for n in z.namelist())
            return self.receita(alvo, self.ident) if apks else self.traduzir_pacote(alvo)
        if t in ("arquivo", "instalador", "disco"):
            return self.receita(alvo, self.ident)
        return self.traduzir_solto(alvo)

    def apk_traduzido(self, base, partes=()):
        """O APK com os textos na língua pedida, ou o próprio BASE se nada mudou."""
        if len(partes) > 1:
            self.manual(f"O app veio em {len(partes)} partes, e para traduzir elas têm de virar uma só: {dica_ferramenta('juntar-apks')}.")
            return base
        r = {}

        def sem_o_nome(c):
            """O nome do app fica como é."""
            x = c.leitores.get("resources.arsc")
            if not x:
                return
            m, nomes = apk.Manifesto(r["lugar"].ler("AndroidManifest.xml")), x.t.nomes()
            for no in [m.aplicacao, *m.lancadores()]:
                a = no.atr("label") if no else None
                if a is not None and a.tipo == apk.REFERENCIA:
                    rotulo = nomes.get((a.dado >> 24, a.dado >> 16 & 255, a.dado & 65535), f"0x{a.dado:08x}")
                    for k in [k for k in x.itens if re.split("[#@]", k)[0] == rotulo]:
                        del x.itens[k]
        r["lugar"] = Pacote(base, self.soltar)
        mudou = self.passar_textos(r["lugar"], pular=sem_o_nome)
        if not mudou:
            return base
        novo = os.path.join(self.dir("traduzido"), os.path.basename(base))

        def por():
            apk.refazer(base, novo, chave(), por=mudou)
            return f"{len(mudou)} arquivos trocados dentro do APK"
        return novo if self.interna("apk-traduzido", "Montar o APK com os textos novos", por, saida="traduzido") else base

    def pasta_traduzida(self, pasta):
        """PASTA na língua pedida: no lugar, se foi a mesa que a abriu; senão, uma cópia que só ocupa o que mudou."""
        real = os.path.realpath(pasta)
        if not self.lingua or any(real == p or real.startswith(p + os.sep) for p in self.traduzidas):
            return pasta
        mudou = self.passar_textos(Pasta(pasta))
        dest = pasta
        if mudou and not real.startswith(os.path.realpath(self.saida) + os.sep):
            dest = os.path.join(self.soltar("traduzido"), os.path.basename(real))
            for n in nomes_da_pasta(pasta):
                c = os.path.join(dest, n)
                os.makedirs(os.path.dirname(c), exist_ok=True)
                if n not in mudou:
                    os.symlink(os.path.realpath(os.path.join(pasta, n)), c)
        self.traduzidas = (*self.traduzidas, os.path.realpath(dest))
        for n, b in (mudou or {}).items():
            self.trocar(dest, n, b)
        if mudou:
            self.busca_na_lingua(dest)
        return dest

    def busca_na_lingua(self, raiz):
        """A busca da cópia de um site acha pelo texto novo."""
        c = os.path.join(raiz, "_copia", "busca.json")
        if not os.path.isfile(c):
            return

        def visto(t):
            return " ".join(textos.Html.visivel(t).split())
        de = {visto(o): visto(t) for _, _, o, t, _ in self.linhas}
        with open(c, encoding="utf-8") as f:
            lista = [[u, de.get(visto(titulo), titulo), "\n".join(de.get(visto(x), x) for x in t.split("\n"))] for u, titulo, t in json.load(f)]
        self.trocar(raiz, "_copia/busca.json", json.dumps(lista, ensure_ascii=False, separators=(",", ":")).encode())

    def trocar(self, pasta, n, b):
        """Grava B como N. De um site, que não dá para tirar de novo do mesmo jeito, o original fica guardado."""
        c = os.path.join(pasta, n)
        if self.ident["tipo"] == "endereco" and os.path.isfile(c):
            antes = os.path.join(self.saida, "textos", "original", self.rel(c))
            os.makedirs(os.path.dirname(antes), exist_ok=True)
            os.replace(c, antes)
        elif os.path.lexists(c):
            os.remove(c)
        os.makedirs(os.path.dirname(c), exist_ok=True)
        with open(c, "wb") as f:
            f.write(b)

    def voltar_ao_original(self):
        """Desfaz o que `trocar` guardou, para traduzir de novo a partir dali."""
        base = os.path.join(self.saida, "textos", "original")
        for n in nomes_da_pasta(base):
            os.replace(os.path.join(base, n), os.path.join(self.saida, n))

    def traduzir_pasta(self, pasta):
        """--para traduz de uma pasta: só o que mudou, para pôr por cima."""
        mudou = self.passar_textos(Pasta(pasta))
        if mudou:
            self.so_o_que_mudou(mudou)

    def so_o_que_mudou(self, mudou):
        dest = os.path.join(self.dir("pronto"), self.nome_base() + ".zip")
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            for n, b in mudou.items():
                z.writestr(n, b)
        self.saiu("traduz", dest, nome=f"Os {len(mudou)} arquivos traduzidos" if len(mudou) > 1 else "O arquivo traduzido")
        self.proximo("O .zip traz só o que mudou, nas mesmas pastas: descompacte por cima da pasta original, depois de guardar uma cópia dela.")

    def traduzir_pacote(self, alvo):
        """--para traduz de um zip: o mesmo zip, com os textos trocados."""
        r = {}

        def abrir():
            r["lugar"] = Pacote(alvo, self.soltar)
            return f"{milhar(len(r['lugar'].nomes))} arquivos"
        if not self.interna("abrir", "Abrir o pacote", abrir):
            return self.trancado("O pacote não abriu. Se tiver senha, extraia com ela no terminal da Mesa e rode o motor na pasta.")
        mudou = self.passar_textos(r["lugar"])
        if not mudou:
            return None
        ext, tam = os.path.splitext(alvo)[1] or ".zip", os.path.getsize(alvo)
        if tam > apk.LIMITE - (64 << 20) or shutil.disk_usage(self.saida).free < tam * 1.1:
            return self.so_o_que_mudou(mudou)
        dest = os.path.join(self.dir("pronto"), self.nome_base() + ext)

        def montar():
            w = apk.EscritorApk(dest + ".parcial")
            try:
                resta = dict(mudou)
                for i in r["lugar"].z.infolist():
                    # Um .jar assinado com um arquivo trocado não abre: sem a assinatura, abre.
                    if i.is_dir() or i.filename in w.nomes or ext.lower() == ".jar" and apk.ASSINATURA_V1.match(i.filename) and not i.filename.endswith(".MF"):
                        continue
                    if i.filename in resta:
                        w.por(i.filename, resta.pop(i.filename), i.compress_type != 0)
                    else:
                        w.copiar(r["lugar"].z, i)
                for n, b in resta.items():
                    w.por(n, b)
                w.fechar()
            except BaseException:
                w.abortar()
                os.remove(dest + ".parcial")
                raise
            os.replace(dest + ".parcial", dest)
            return f"{len(mudou)} arquivos trocados, e os outros copiados como estavam ({tamanho_legivel(os.path.getsize(dest))})"
        if self.interna("pacote-traduzido", "Montar o pacote com os textos novos", montar, saida=dest):
            self.saiu("traduz", dest)
        return None

    def documento_traduzido(self, alvo, ident):
        """(ALVO, IDENT) na língua pedida, num formato em que dá para trocar o texto; os mesmos se nada mudou."""
        aberto = alvo
        if not alvo.lower().endswith((*textos.DOCUMENTOS, *textos.SOLTOS)):
            aberto = self.levar(alvo, ident, ABERTO[ident["midia"]], pronto=False)
        mudou = aberto and self.passar_textos(Solto(aberto), sozinho=True)
        if not mudou:
            return alvo, ident
        novo = os.path.join(self.soltar("traduzido"), os.path.basename(aberto))
        with open(novo, "wb") as f:
            f.write(mudou[os.path.basename(aberto)])
        return novo, identificar(novo)

    def traduzir_documento(self, alvo, ident):
        if ident.get("midia") not in ABERTO:
            return self.manual(f"Não sei trocar o texto de {ident['nome']}.")
        novo, i = self.documento_traduzido(alvo, ident)
        if novo == alvo:
            return None
        dest = self.um_so([novo], os.path.splitext(novo)[1][1:].lower())
        if ident["midia"] in ("pdf", "paginas"):
            pdf = self.levar(dest, i, "pdf")
            if pdf:
                self.saiu("traduz", pdf)
                self.proximo("O PDF foi aberto como documento para trocar o texto: a ordem e os títulos ficam, o desenho da página muda.")
        return self.saiu("traduz", dest)

    def traduzir_solto(self, alvo):
        mudou = self.passar_textos(Solto(alvo), sozinho=True)
        if not mudou:
            return
        nome, ext = os.path.splitext(os.path.basename(alvo))
        dest = os.path.join(self.dir("pronto"), nome + ext if _PELO_NOME.search(alvo) else self.nome_base() + ext)
        with open(dest, "wb") as f:
            f.write(next(iter(mudou.values())))
        self.saiu("traduz", dest)
