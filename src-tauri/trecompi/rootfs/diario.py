"""O diário de um trabalho: o que cada comando já fez, para continuar de onde parou.

Enquanto o trabalho não termina, <saída>/.andamento guarda o pedido e, para cada comando que acabou, com o que ele
rodou, como saiu e que arquivos fez. Para continuar, a receita roda de novo desde o começo, mas o comando que já tinha
terminado não: os arquivos dele voltam para o lugar na vez dele. Nada fica à vista antes da hora, então a receita
encontra a pasta como encontraria sem a interrupção.
"""

import json
import os
import re
import shutil

PASTA = ".andamento"


def _ler(arq):
    try:
        with open(arq, encoding="utf-8", errors="surrogateescape") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def pedido_de(saida):
    """O que foi pedido no trabalho interrompido desta pasta, ou None."""
    return _ler(os.path.join(saida, PASTA, "trabalho.json"))


def _mover(de, para, vai, pastas):
    """Leva os arquivos VAI de uma pasta para outra. A pasta em que vai tudo muda de lugar de uma vez: um jogo aberto
    tem dezenas de milhares de arquivos."""
    nossas = set()
    for a in [*vai, *pastas]:
        while (a := os.path.dirname(a)) and a not in nossas:
            nossas.add(a)
    nossas.update(pastas)
    inteiras = {}

    def ver(rel):
        """REL só tem coisa que vai?"""
        inteira = True
        with os.scandir(os.path.join(de, rel)) as d:
            for e in d:
                r = os.path.join(rel, e.name)
                # sem parar na primeira que não vai: as de dentro precisam ser vistas também
                inteira &= (r in nossas and ver(r)) if e.is_dir(follow_symlinks=False) else r in vai
        inteiras[rel] = inteira
        return inteira

    def levar(rel):
        os.makedirs(os.path.join(para, rel), exist_ok=True)
        with os.scandir(os.path.join(de, rel)) as d:
            itens = [(os.path.join(rel, e.name), e.is_dir(follow_symlinks=False)) for e in d]
        for r, pasta in itens:
            if not pasta:
                if r in vai:
                    os.replace(os.path.join(de, r), os.path.join(para, r))
            elif r in nossas:
                if inteiras[r]:
                    try:
                        os.rename(os.path.join(de, r), os.path.join(para, r))
                        continue
                    except OSError:  # já há uma pasta com coisas lá
                        pass
                levar(r)
    if vai:
        ver("")
        levar("")


class Diario:
    def __init__(self, saida, continuar=False):
        self.saida, self.pasta = saida, os.path.join(saida, PASTA)
        self.n = 0  # comandos que já passaram nesta rodada
        self.fila = []  # os que a rodada interrompida terminou
        self.reusados = 0
        self.quedas = 0  # quantas vezes o próximo comando novo já derrubou o motor, sem ninguém pedir para parar
        self.pedido = None  # None: sem diário
        self.ultimo = None
        # Numa pasta que já tinha outras coisas não há diário: não daria para saber o que é nosso.
        self.vazia = not os.path.isdir(saida) or not os.listdir(saida)
        if continuar:
            self._abrir(pedido_de(saida))

    # ── o trabalho ──

    def comecar_trabalho(self, **pedido):
        if self.vazia and self.pedido is None:
            os.makedirs(self.pasta)
            self.pedido = pedido
            self._gravar("trabalho", pedido)

    def acabar(self, cancelado=False):
        if self.pedido is None:
            return
        if cancelado:
            self._gravar("trabalho", {**self.pedido, "cancelado": True})
        else:
            os.remove(self._arquivo("trabalho"))  # primeiro: sem ele o resto é só sobra
            shutil.rmtree(self.pasta, ignore_errors=True)

    # ── um comando ──

    def chave(self, *partes):
        """O que identifica um comando. Os números soltos e o -Xmx mudam com a RAM livre, e ficam de fora."""
        t = json.dumps(partes, ensure_ascii=False, sort_keys=True)
        t = t.replace(json.dumps(self.saida, ensure_ascii=False)[1:-1], "@")
        return re.sub(r'(?<=-Xmx)\d+|(?<=")\d+(?=M?")', "#", t)

    def novo(self):
        """O próximo comando vai rodar de verdade?"""
        return not self.fila

    def repetir(self, chave):
        """Se a rodada interrompida já fez isto, põe os arquivos no lugar e devolve com quanto o comando saiu."""
        if not self.fila:
            return None
        r = self.fila.pop(0)
        if chave != r["chave"]:  # o trabalho tomou outro rumo: o que estava guardado não serve mais
            self.fila = []
            self._apagar_desde(self.n + 1)
            return None
        for a in r["apagados"]:
            p = os.path.join(self.saida, a)
            if os.path.lexists(p):
                os.remove(p)
        guardado = self._guardado(r["n"])
        if os.path.isdir(guardado):
            _mover(guardado, self.saida, {a for a, _, _ in r["arquivos"]}, r["pastas"])
            shutil.rmtree(guardado, ignore_errors=True)
        for d in r["pastas"]:
            os.makedirs(os.path.join(self.saida, d), exist_ok=True)
        self.n, self.reusados = r["n"], self.reusados + 1
        return r["rc"]

    def comecar(self, chave):
        """Marca o comando que vai rodar: se o motor cair no meio dele, isto fica escrito."""
        if self.pedido is None:
            return
        self.n += 1
        self.antes = {(a, pasta) for a, pasta, _ in self._andar(lambda _: False)}
        self.aberto = {"n": self.n, "chave": chave, "rc": None, "quedas": self.quedas}
        self._gravar(self.n, self.aberto)
        self.quedas = 0
        self.t0 = os.stat(self._arquivo(self.n)).st_ctime_ns

    def terminar(self, rc):
        if self.pedido is None:
            return
        # Medir arquivo por arquivo custa caro dentro do PRoot. Quem mexe num arquivo que já existia precisa ter
        # recebido o caminho, então só se medem os novos e os das pastas que o comando cita.
        chave = self.aberto["chave"].replace('], "@", {', "")  # a pasta em que quase todo comando roda não conta
        cita = {}

        def medir(rel):
            topo = rel.partition("/")[0]
            if topo not in cita:
                cita[topo] = '"@"' in chave or '"."' in chave or json.dumps(topo, ensure_ascii=False)[1:-1] in chave
            return cita[topo] or (rel, False) not in self.antes
        arquivos, pastas, agora = [], [], set()
        for a, pasta, s in self._andar(medir):
            agora.add((a, pasta))
            if pasta:
                if (a, True) not in self.antes:
                    pastas.append(a)
            elif s and (s.st_ctime_ns >= self.t0 or (a, False) not in self.antes):
                arquivos.append([a, s.st_size, s.st_mtime_ns])
        apagados = [a for a, pasta in self.antes - agora if not pasta]
        self.ultimo = {**self.aberto, "rc": rc, "arquivos": arquivos, "pastas": pastas, "apagados": apagados}
        self._gravar(self.n, self.ultimo)
        self.antes = None

    def veredito(self, ok):
        """O comando que deu certo só vale de novo com todos os arquivos dele; o que falhou, vale pela falha."""
        if self.ultimo:
            self._gravar(self.ultimo["n"], {**self.ultimo, "ok": bool(ok)})
            self.ultimo = None

    # ── por dentro ──

    def _arquivo(self, nome):
        return os.path.join(self.pasta, f"{nome:03d}.json" if isinstance(nome, int) else f"{nome}.json")

    def _guardado(self, n):
        return os.path.join(self.pasta, "guardado", f"{n:03d}")

    def _gravar(self, nome, dados):
        dest = self._arquivo(nome)
        with open(dest + ".tmp", "w", encoding="utf-8", errors="surrogateescape") as f:
            json.dump(dados, f, ensure_ascii=False)
        os.replace(dest + ".tmp", dest)

    def _andar(self, medir):
        """(caminho, é pasta, stat) de tudo o que há na saída, menos o diário; o stat, só do que MEDIR quiser."""
        fila = [""]
        while fila:
            base = fila.pop()
            with os.scandir(os.path.join(self.saida, base)) as d:
                for e in d:
                    rel = os.path.join(base, e.name)
                    if e.is_dir(follow_symlinks=False):
                        if rel != PASTA:
                            fila.append(rel)
                            yield rel, True, None
                        continue
                    try:
                        yield rel, False, e.stat(follow_symlinks=False) if medir(rel) else None
                    except FileNotFoundError:  # sumiu enquanto eu olhava
                        pass

    def _abrir(self, pedido):
        """Lê o que a rodada interrompida deixou, guarda os arquivos dos comandos prontos e limpa o resto."""
        cancelado, prontos, self.pedido = pedido.pop("cancelado", False), [], pedido
        while r := _ler(self._arquivo(len(prontos) + 1)):
            if "arquivos" not in r:
                self.quedas = r["quedas"] + (not cancelado)
                break
            onde = {a[0]: self._achar(r["n"], *a) for a in r["arquivos"]}
            if r.get("ok", True) and not all(onde.values()):
                break
            r["mover"] = {a for a, p in onde.items() if p == os.path.join(self.saida, a)}
            prontos.append(r)
        for r in prontos:
            _mover(self.saida, self._guardado(r["n"]), r.pop("mover"), r["pastas"])
        for e in os.listdir(self.saida):
            if e != PASTA:
                p = os.path.join(self.saida, e)
                shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
        self.fila = prontos
        self._apagar_desde(len(prontos) + 1)
        self._gravar("trabalho", self.pedido)

    def _achar(self, n, arquivo, tam, quando):
        """Onde está o arquivo que o comando N fez, se ninguém mexeu nele: já guardado ou ainda na saída."""
        for p in (os.path.join(self._guardado(n), arquivo), os.path.join(self.saida, arquivo)):
            try:
                s = os.lstat(p)
            except OSError:
                continue
            if (s.st_size, s.st_mtime_ns) == (tam, quando):
                return p
        return None

    def _apagar_desde(self, n):
        while os.path.exists(self._arquivo(n)):
            os.remove(self._arquivo(n))
            shutil.rmtree(self._guardado(n), ignore_errors=True)
            n += 1
