#!/usr/bin/env python3
"""Clona o que estiver num endereço: um site inteiro, um repositório, uma biblioteca ou um arquivo.

  clonar ENDEREÇO [--saida PASTA]     descobre o que é e traz; o resumo fica em PASTA/clone.json
     um site          páginas, imagens, fontes, programas e as respostas do servidor que as páginas pedem, em PASTA/www, que funciona sozinha
     um repositório   GitHub, GitLab, Codeberg… em PASTA/codigo
     uma biblioteca   a página dela no npm, PyPI, crates.io, RubyGems, NuGet, Packagist, pub.dev ou Maven, ou npm:nome, pip:nome, crate:nome,
                      gem:nome, nuget:nome, composer:dono/nome, pub:nome, maven:grupo:nome, em PASTA/arquivo
     um arquivo       em PASTA/arquivo
     --como site      trata como site mesmo que pareça outra coisa
  Para sites:
     --paginas N      no máximo N páginas (150)          --megas N       no máximo N MB (400)
     --navegador N    abre até N páginas no navegador (10); 0 é só pela rede, sem executar os programas da página
     --minutos N      procura páginas por no máximo N minutos (20)
     --so TEXTO       só páginas com TEXTO no endereço    --fora TEXTO    pula as que têm
     --meu-site       o site é meu: copia também o que o robots.txt pede para robôs não lerem
  clonar --servir PASTA [PORTA]       abre uma cópia pronta em http://127.0.0.1:PORTA
  clonar --provar                     clona um site pequeno feito na hora, para saber se o navegador funciona aqui

Código 0: a cópia abriu e confere com o original. 1: não deu. 3: copiou, mas falta alguma coisa (está em clone.json)."""

import collections
import concurrent.futures as cf
import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse as up

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import navegador as nv  # noqa: E402
import paginas as pg  # noqa: E402
import rede as rd  # noqa: E402

AQUI = os.path.dirname(os.path.realpath(__file__))
VERSAO = 1
SO_LIXO = re.compile(r"^(utm_\w+|fbclid|gclid|msclkid|mc_cid|mc_eid|igshid|ref_src|_ga|_gl|yclid)$", re.I)
CABECALHOS = re.compile(r"^(link|content-range|location|x-.*(total|count|pages?|next|cursor|limit|offset).*)$")
FIEIS = {".html", ".css", ".js", ".json", ".svg", ".png", ".jpg", ".gif", ".webp", ".avif", ".ico", ".woff2", ".woff", ".ttf", ".otf", ".wasm", ".pdf", ".xml", ".mp3", ".mp4", ".webm"}
# O que muda a cada pedido sem mudar a resposta (a mesma lista de ponte.js).
VOLATEIS = re.compile(r"(?<=[?&])(_|_rsc|t|ts|time|timestamp|cb|cache|cachebust(er)?|rnd|rand|random|nocache|nonce|requestid|request_id|sid|session|sessionid|visitor|uuid)=[^&]*&?", re.I)
SEM_PAGINA = re.compile(r"\.(png|jpe?g|gif|webp|avif|svg|ico|css|js|mjs|json|xml|pdf|zip|gz|7z|rar|exe|msi|dmg|apk|iso|deb|rpm|whl|tar|tgz|bz2|xz|mp[34]|webm|ogg|wav|mov|avi|mkv|woff2?|ttf|otf|"
                        r"docx?|xlsx?|pptx?|epub|csv|txt)$", re.I)
ARMADILHA = re.compile(r"(logout|sign-?out|sair|delete|remove|excluir|unsubscribe|add-to-cart|addtocart|/cdn-cgi/)", re.I)
VOLTAS, ABAS = 3, 3


def dizer(t):
    print(t, flush=True)


class Pagina:
    __slots__ = ("url", "fundo", "item", "vista", "texto", "titulo", "foto", "formas", "iguais", "congelada", "html", "erros")

    def __init__(self, url, fundo):
        self.url, self.fundo, self.item, self.vista = url, fundo, None, False
        self.texto = self.titulo = self.foto = self.iguais = self.html = None
        self.formas, self.congelada, self.erros = [], False, []


class Clone:
    def __init__(self, inicio, saida, paginas=150, megas=400, navegador=10, minutos=20, so=None, fora=None, meu_site=False, fios=4):
        self.inicio, self.saida, self.maximo, self.teto, self.telas = inicio, saida, paginas, megas << 20, navegador
        self.so, self.fora, self.ate = so, fora, time.time() + minutos * 60
        self.www, self.cru = os.path.join(saida, "www"), os.path.join(saida, ".baixado")
        os.makedirs(self.www, exist_ok=True)
        os.makedirs(self.cru, exist_ok=True)
        de_casa = re.match(r"(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[::1\])", up.urlsplit(inicio).netloc)
        self.rede = rd.Rede(fios, pausa=0 if de_casa else 0.1, respeita=not meu_site, log=lambda t: dizer("  | " + t), diario=os.path.join(saida, "rede.log"))
        self.fios = fios
        self.mapa, self.tranca = pg.Mapa(inicio), threading.RLock()
        self.paginas, self.fila = collections.OrderedDict(), []
        self.pedidos, self.tentados, self.perdidos, self.barradas, self.variantes = {}, set(), {}, set(), collections.Counter()
        self.sockets, self.avisos, self.externos, self.grandes, self.bytes, self.faltas = set(), [], collections.Counter(), [], 0, []
        self.nav, self.navegador_porque, self.deixados, self.barreiras, self.gravadas = None, None, {}, 0, set()
        self.indice = os.path.join(self.cru, "indice.jsonl")
        self.retomar()

    # ── O que já veio ──

    def retomar(self):
        """O que uma vez anterior, interrompida, já tinha trazido."""
        try:
            with open(self.indice) as f:
                linhas = f.read().split("\n")
        except OSError:
            return
        n = 0
        for x in linhas:
            try:
                d = json.loads(x)
            except ValueError:
                continue
            i = self.mapa.guardar(d["url"], d["tipo"], d["status"], d["cab"], d["pedido"], d["final"], d.get("nome", ""))
            if not os.path.isfile(self.lugar(i)):
                self.mapa.itens.pop(d["pedido"] + self.mapa.chave(d["final"]), None)
                continue
            n += 1
            self.bytes += os.path.getsize(self.lugar(i))
        if n:
            dizer(f"Continuo de onde parou: {n} arquivos já estavam aqui")

    def lugar(self, item):
        """Página, estilo e programa ficam como vieram em .baixado, porque a cópia muda alguma coisa dentro; o resto já vai para o lugar."""
        return os.path.join(self.cru if pg.EXT.get(item.tipo) in (".html", ".css", ".js", ".m3u8") else self.www, item.arquivo)

    def guardar(self, url, final, tipo, corpo=None, arquivo=None, status=200, cab=None, pedido="", nome=""):
        with self.tranca:
            ja = self.mapa.esta(final, pedido)
            if ja and os.path.isfile(self.lugar(ja)):
                if self.mapa.chave(url) != self.mapa.chave(final):
                    self.mapa.guardar(url, tipo, status, cab, pedido, final, nome)
                    self.anotar(url, final, ja, nome)
                return ja
            i = self.mapa.guardar(url, tipo, status, cab, pedido, final, nome)
            c = self.lugar(i)
            os.makedirs(os.path.dirname(c), exist_ok=True)
        if arquivo:
            os.replace(arquivo, c)
        else:
            with open(c + ".parte", "wb") as f:
                f.write(corpo)
            os.replace(c + ".parte", c)
        with self.tranca:
            self.bytes += os.path.getsize(c)
            self.anotar(url, final, i, nome)
        return i

    def anotar(self, url, final, i, nome):
        with open(self.indice, "a") as f:
            f.write(json.dumps({"url": url, "final": final, "tipo": i.tipo, "status": i.status, "cab": i.cab, "pedido": i.pedido, "nome": nome}) + "\n")

    def corpo(self, item):
        with open(self.lugar(item), "rb") as f:
            return f.read()

    def html(self, item):
        return pg.ler_html(self.corpo(item), item.cab.get("charset", ""))

    def cheio(self):
        return self.bytes >= self.teto

    # ── As páginas ──

    def limpa(self, url):
        """O endereço de uma página sem o que só serve para contar visitas."""
        u = up.urlsplit(url)
        if u.query:
            q = "&".join(p for p in u.query.split("&") if not SO_LIXO.match(p.split("=")[0]))
            url = up.urlunsplit((u.scheme, u.netloc, u.path, q, ""))
        return url

    def quero(self, url):
        if not self.mapa.meu(url) or ARMADILHA.search(url) or SEM_PAGINA.search(up.urlsplit(url).path):
            return False
        return not (self.so and self.so not in url) and not (self.fora and self.fora in url)

    def achei(self, url, fundo):
        """Um link para uma página deste site: entra na fila, se ainda não estava."""
        url = self.limpa(url)
        k = self.mapa.chave(url)
        with self.tranca:
            if k in self.paginas or not self.quero(url):
                return
            u = up.urlsplit(url)
            if u.query:
                self.variantes[u.path] += 1
                if self.variantes[u.path] > 12:      # calendário, filtros e ordens: um caminho sem fim
                    return
            self.paginas[k] = p = Pagina(url, fundo)
            self.fila.append(p)

    def proximas(self, n):
        """As próximas páginas da fila: primeiro as da pasta em que o endereço dado está, depois as mais perto do começo."""
        base = up.urlsplit(self.inicio).path.rsplit("/", 1)[0] + "/"
        with self.tranca:
            self.fila.sort(key=lambda p: (not up.urlsplit(p.url).path.startswith(base), p.fundo, bool(up.urlsplit(p.url).query)))
            r, self.fila = self.fila[:n], self.fila[n:]
        return r

    def feitas(self):
        return [p for p in self.paginas.values() if p.item]

    def ler_pagina(self, p):
        """Pela rede, sem executar nada."""
        ja = self.mapa.esta(p.url)
        if ja and ja.pagina and os.path.isfile(self.lugar(ja)):
            p.item = ja
            return self.vasculhar(p)
        if not self.rede.pode(p.url):
            self.barradas.add(p.url)
            return
        try:
            r = self.rede.pegar(p.url, self.inicio, limite=20 << 20, aceita=self.vale)
        except (OSError, rd.Parou) as x:
            self.perdidos[p.url] = str(x)
            return
        if r.status != 200 or not r.corpo:
            self.perdidos[p.url] = f"o servidor respondeu {r.status}"
            return
        final = pg.norma(r.final) or p.url
        if r.cortado or not self.mapa.meu(final):
            self.deixados[self.mapa.chave(p.url)] = p.url       # um programa para baixar, ou um desvio para outro site
            return
        if nv.barreira(r.corpo):
            self.barreiras += 1
            self.perdidos[p.url] = "o site tem uma barreira contra robôs"
            return
        if pg.EXT.get(r.tipo) != ".html":
            self.guardar(p.url, final, r.tipo, r.corpo)
            return
        p.item = self.guardar(p.url, final, "text/html", r.corpo, cab=self.cab_html(r.cab))
        self.vasculhar(p)

    def vale(self, cab, final):
        """Vale trazer o que um link deste site abriu? Páginas e documentos, sim; programas e pacotes para baixar ficam no original."""
        tipo, tamanho = pg.tipo_de(cab.get("content-type")), cab.get("content-length", "")
        if not self.mapa.meu(final) or "attachment" in cab.get("content-disposition", "") and tipo != "application/pdf":
            return False
        return pg.EXT.get(tipo) == ".html" or (tipo.startswith(("text/", "image/")) or tipo == "application/pdf") and int(tamanho if tamanho.isdigit() else 0) < 8 << 20

    def cab_html(self, cab):
        m = re.search(r"charset\s*=\s*[\"']?([\w.:-]+)", cab.get("content-type", ""), re.I)
        return {"charset": "charset=" + m[1]} if m and m[1].lower() not in ("utf-8", "utf8") else {}

    def vasculhar(self, p):
        """O que esta página usa e para onde ela leva."""
        t = self.html(p.item)
        p.html = p.titulo or pg.titulo_de(t)
        if p.texto is None:
            p.texto = pg.texto_de(t)
        base = [p.item.url]

        def ver(u, papel, tag):
            if papel == "base":
                base[0] = pg.norma(u, p.item.url) or base[0]
                return None
            if papel == "lista":
                for x in pg.escolher(u):
                    self.peco(pg.norma(x, base[0]), "imagem", p.item.url)
                return None
            a = pg.norma(u, base[0])
            if not a:
                return None
            if papel in ("pagina", "quadro"):
                if self.mapa.meu(a) and SEM_PAGINA.search(up.urlsplit(a).path) and re.search(r"\.(pdf|png|jpe?g|gif|webp|svg)$", up.urlsplit(a).path, re.I):
                    self.peco(a, "recurso", p.item.url)
                else:
                    self.achei(a, p.fundo + (papel == "pagina"))
                    if not self.mapa.meu(a):
                        self.externos[up.urlsplit(a).netloc] += 1
            elif papel not in ("envio", "da_lista"):
                self.peco(a, papel, p.item.url)
            return None
        pg.varrer_html(t, ver)
        for x in pg.soltos(t):
            self.peco(pg.norma(x, base[0]), "solto", p.item.url)

    # ── Os arquivos que as páginas usam ──

    def peco(self, url, papel, de):
        if not url or pg.RASTREIO.search(up.urlsplit(url).hostname or ""):
            return
        k = self.mapa.chave(url)
        with self.tranca:
            if k not in self.pedidos and k not in self.tentados:
                self.pedidos[k] = (url, papel, de)

    def trazer(self, url, papel, de):
        """Um arquivo. Devolve o item, ou None se não veio."""
        ja = self.mapa.esta(url)
        if ja and os.path.isfile(self.lugar(ja)):
            self.dentro(ja)
            return ja
        if self.cheio():
            self.perdidos[url] = "passou do tamanho máximo"
            return None
        tmp = os.path.join(self.cru, "tmp-" + pg.resumo(url, 16))
        try:
            r = self.rede.pegar(url, de, limite=min(80 << 20, self.teto), arquivo=tmp, tentativas=2 if papel == "solto" else 3)
        except (OSError, rd.Parou) as x:
            if papel != "solto":
                self.perdidos[url] = str(x)
            return None
        if r.cortado:
            self.grandes.append(url)
            return None
        if r.status != 200 or not r.arquivo:
            if papel != "solto":
                self.perdidos[url] = f"o servidor respondeu {r.status}"
            return None
        final, tipo = pg.norma(r.final) or url, r.tipo or "application/octet-stream"
        if pg.EXT.get(tipo) == ".html" and papel not in ("quadro", "recurso"):
            os.remove(tmp)                          # pediu imagem ou programa e veio uma página de erro
            if papel != "solto":
                self.perdidos[url] = "veio uma página no lugar do arquivo"
            return None
        if papel == "estilo" and pg.EXT.get(tipo) != ".css":
            tipo = "text/css"
        if papel == "script" and pg.EXT.get(tipo) not in (".js", ".json", ".wasm"):
            tipo = "text/javascript"
        i = self.guardar(url, final, tipo, arquivo=tmp)
        self.dentro(i)
        return i

    def dentro(self, i):
        """O que um estilo, um programa em pedaços ou uma lista de vídeo ainda pede."""
        ext = pg.EXT.get(i.tipo)
        if ext not in (".css", ".js", ".m3u8", ".webmanifest"):
            return
        t = self.corpo(i).decode("utf-8", "replace")

        def ver(u, papel):
            a = pg.norma(u, i.url)
            if a:
                self.peco(a, papel, i.url)
        if ext == ".css":
            pg.varrer_css(t, ver)
        elif ext == ".js" and re.search(r"\b(import|export)\b", t[:200000]):
            pg.varrer_js(t, ver)
        elif ext == ".m3u8":
            pg.varrer_m3u8(t, ver)
        elif ext == ".webmanifest":
            try:
                for x in json.loads(t).get("icons", []):
                    ver(x.get("src", ""), "imagem")
            except (ValueError, AttributeError, TypeError):
                pass

    def baixar(self):
        """Traz o que foi pedido, e o que esses arquivos pedirem, até não faltar nada."""
        total = 0
        with cf.ThreadPoolExecutor(self.fios) as pool:
            while self.pedidos:
                with self.tranca:
                    lote, self.pedidos = list(self.pedidos.items()), {}
                    self.tentados.update(k for k, _ in lote)
                total += sum(1 for x in pool.map(lambda x: self.trazer(*x[1]), lote) if x)
                dizer(f"  | {total} arquivos conferidos, {self.bytes / 1e6:.1f} MB")
        return total

    # ── O navegador ──

    def abrir_navegador(self):
        if self.nav or self.navegador_porque or not self.telas:
            return self.nav
        try:
            self.nav = nv.Navegador()
            m = re.match(r"\d+", self.nav.versao)
            self.nav.agente = self.rede.agente = rd.AGENTE.format(m[0] if m else 140)
        except nv.Travou as x:
            self.navegador_porque = str(x)
            dizer(f"Sem navegador ({x}): copio pela rede, sem executar os programas das páginas")
        return self.nav

    def visitar(self, p, movel=False):
        """Abre a página de verdade, mexe nela e guarda tudo o que ela pediu ao servidor."""
        if not self.rede.pode(p.url):
            self.barradas.add(p.url)
            return False
        aba = self.nav.aba(barrar=lambda u: bool(pg.RASTREIO.search(up.urlsplit(u).hostname or "")))
        try:
            aba.quer = lambda x: self.serve(x)
            aba.tamanho(412, 915, True) if movel else aba.tamanho(1280, 900)
            erro = aba.ir(p.url)
            if erro:
                self.perdidos[p.url] = erro
                return False
            doc = next((x for x in aba.feitos if x.tipo == "Document" and x.metodo == "GET" and not x.erro), None)
            if doc and nv.barreira(doc.corpo or b""):
                self.barreiras += 1
                self.perdidos[p.url] = "o site tem uma barreira contra robôs"
                return False
            if not movel:
                v = aba.ver()
                p.texto, p.titulo, p.formas, p.vista = v["texto"], v["titulo"], v["formas"], True
                p.foto = aba.foto()
                for u in v["links"]:
                    self.achei(pg.norma(u) or "", p.fundo + 1)
                for u in v["quadros"]:
                    self.achei(pg.norma(u) or "", p.fundo)
            aba.rolar()
            aba.mexer()
            if not movel:
                for u in aba.ver()["links"]:
                    self.achei(pg.norma(u) or "", p.fundo + 1)
            p.erros = list(aba.console)
            self.sockets.update(aba.sockets)
            for x in list(aba.feitos):
                self.gravar(p, x, doc)
            return True
        except nv.Travou as x:
            self.perdidos[p.url] = str(x)
            return False
        finally:
            aba.fechar()

    def serve(self, x):
        dono = up.urlsplit(x.dono).netloc
        return (not dono or dono in self.mapa.casas or x.tipo == "Document") and not (x.metodo == "GET" and self.mapa.esta(x.url))

    def gravar(self, p, x, doc):
        """Uma resposta vista no navegador vira parte da cópia."""
        url = pg.norma(x.url)
        if not url or x.corpo is None or x.status in (0, 206, 304) or x.metodo not in ("GET", "POST", "PUT", "PATCH", "QUERY"):
            return
        tipo = pg.tipo_de(x.cab.get("content-type")) or x.mime
        if x is doc:
            if x.status >= 400 and pg.EXT.get(tipo) == ".html" and len(p.texto or "") < 400:
                self.perdidos[p.url] = f"o servidor respondeu {x.status}"
                return
            for u in x.de + [url]:
                self.mapa.casa(u) if u == url or self.mapa.meu(u) else None
            p.item = self.guardar(p.url, url, "text/html", x.corpo, cab=self.cab_html(x.cab))
            self.vasculhar(p)
            return
        if x.tipo == "Document":
            return
        programa = x.tipo in ("XHR", "Fetch") or x.metodo != "GET"
        if not programa and x.status != 200:
            return
        if x.tipo == "Stylesheet":
            tipo = "text/css"
        elif x.tipo == "Script" and pg.EXT.get(tipo) not in (".js", ".json"):
            tipo = "text/javascript"
        pedido, nome = "", ""
        if x.metodo != "GET":
            envio = envio_limpo(x.envio or "", x.cabpedido)
            pedido = f"{x.metodo}#{pg.soma(envio)} "
            m = re.search(r'"operationName"\s*:\s*"([^"]+)"', envio)
            nome = f"{m[1] if m else ''}|{pg.soma(re.sub('[0-9]+', '0', envio))}"
        cab = {k: v for k, v in x.cab.items() if CABECALHOS.match(k)} if programa else {}
        if programa and (pg.EXT.get(tipo) not in FIEIS or pg.EXT.get(tipo) == ".html"):
            cab["content-type"] = x.cab.get("content-type", tipo)
            tipo = tipo if pg.EXT.get(tipo) not in (".html",) else "text/plain"
        i = self.guardar(url, url, tipo, x.corpo, status=x.status, cab=cab, pedido=pedido, nome=nome)
        if programa and pg.EXT.get(tipo) not in (".js", ".css"):
            self.gravadas.add(pedido + VOLATEIS.sub("", url).rstrip("?&"))
        for u in x.de:
            u = pg.norma(u)
            if u and not pedido:
                self.guardar(u, url, tipo)
        self.dentro(i)

    # ── A volta pelo site ──

    def molde(self, p):
        """(se a página vem vazia, o molde dela). Páginas com os mesmos programas costumam ser a mesma página com outros dados."""
        t = self.html(p.item)
        soltos = [m[2] for m in re.finditer(r"<script(?=[\s>])([^>]*)>(.*?)</script", t, re.S | re.I) if m[2].strip() and not re.search(r"\bjson\b", m[1], re.I)]
        ligados = sorted({x.split("?")[0].rsplit("/", 1)[-1] for x in re.findall(r"<script[^>]+src\s*=\s*[\"']?([^\"'\s>]+)", t, re.I) if not pg.RASTREIO.search(up.urlsplit(x).hostname or "")})
        # O que muda de uma página para outra dentro do programa (números, textos entre aspas) não faz dela outro molde.
        programas = sorted({pg.resumo(re.sub(r"\d+|\"[^\"]*\"|'[^']*'", "", x)) for x in soltos})
        return bool((soltos or ligados) and len(pg.texto_de(t)) < 200), (tuple(ligados), tuple(programas))

    def formato(self, p):
        """O formato do endereço: /produto/12 e /produto/34 são o mesmo."""
        partes = up.urlsplit(p.url).path.strip("/").split("/")
        return (partes[0] if len(partes) > 1 else "", len(partes) if partes[0] else 0, bool(up.urlsplit(p.url).query))

    def percorrer(self):
        p = Pagina(self.inicio, 0)
        self.paginas[self.mapa.chave(self.inicio)] = p
        no_navegador = False
        if self.abrir_navegador():
            dizer(f"Navegador {self.nav.versao}: {p.url}")
            if self.visitar(p):
                cru = len(pg.texto_de(self.html(p.item))) if p.item else 0
                no_navegador = cru < 0.5 * len(p.texto or "")   # a página vem vazia e é montada no aparelho
        if not p.item:
            self.ler_pagina(p)
        if not p.item:
            if self.barreiras:
                raise OSError("o site tem uma barreira contra robôs, e eu não passo por cima dela. Se ele é seu, clone pelo código: o endereço do repositório ou a pasta do projeto")
            raise OSError(self.perdidos.get(p.url) or ("o robots.txt do site pede para robôs não copiarem (se o site é seu, use --meu-site)" if p.url in self.barradas else "a página não veio"))
        self.mapa.casa(p.item.url)
        for u in self.mapa_do_site():
            self.achei(u, 2)
        moldes, formatos = {self.molde(p)[1]}, {self.formato(p)}
        if no_navegador:
            dizer("As páginas deste site são montadas no aparelho: abro cada uma no navegador")
            self.no_navegador(lambda n: self.proximas(n) if not self.cheio() and time.time() < self.ate else [], min(self.maximo, max(self.telas * 4, 1)) - 1)
        telas = self.telas - 1 if not no_navegador else 0
        for _ in range(VOLTAS):
            with cf.ThreadPoolExecutor(self.fios) as pool:
                while self.fila and len(self.feitas()) < self.maximo and not self.cheio() and self.barreiras < 4 and time.time() < self.ate:
                    lote = self.proximas(min(4 * self.fios, self.maximo - len(self.feitas())))
                    list(pool.map(self.ler_pagina, lote))
                    dizer(f"  | {len(self.feitas())} páginas, {len(self.fila)} na fila")
            if not self.nav or telas <= 0:
                break
            # Primeiro as que vêm vazias, depois uma de cada molde: aí aparece o que só existe com o programa rodando.
            escolha = []
            for q in sorted((q for q in self.feitas() if not q.vista), key=lambda q: (not self.molde(q)[0], q.fundo)):
                vazia, m = self.molde(q)
                if vazia or m not in moldes:
                    moldes.add(m)
                    formatos.add(self.formato(q))
                    escolha.append(q)
            for q in sorted((q for q in self.feitas() if not q.vista and q not in escolha), key=lambda q: q.fundo):
                if len(escolha) < telas and self.formato(q) not in formatos:
                    formatos.add(self.formato(q))
                    escolha.append(q)
            if not escolha:
                break
            telas -= min(telas, len(escolha))
            self.no_navegador(lambda n: [escolha.pop(0) for _ in range(min(n, len(escolha)))], telas + len(escolha))
        if self.nav:
            self.visitar(p, movel=True)

    def no_navegador(self, proximas, limite):
        """Abre páginas no navegador, algumas ao mesmo tempo, até acabar ou chegar ao LIMITE."""
        feitas, abertas = 0, {}
        with cf.ThreadPoolExecutor(ABAS) as pool:
            while True:
                for q in proximas(min(ABAS - len(abertas), limite - feitas)) if feitas < limite and len(abertas) < ABAS else []:
                    feitas += 1
                    dizer(f"  | no navegador, {feitas}: {q.url}")
                    abertas[pool.submit(self.visitar, q)] = q
                if not abertas:
                    return
                for x in cf.wait(abertas, return_when=cf.FIRST_COMPLETED)[0]:
                    abertas.pop(x)
                    x.result()

    def mapa_do_site(self):
        """As páginas que o próprio site lista em sitemap.xml."""
        raiz, r, fila = up.urljoin(self.inicio, "/sitemap.xml"), [], None
        fila = [raiz]
        while fila and len(r) < self.maximo * 3 and len(fila) < 30:
            try:
                x = self.rede.pegar(fila.pop(0), limite=10 << 20, prazo=20, tentativas=1)
            except (OSError, rd.Parou):
                break
            if x.status != 200 or b"<loc" not in x.corpo[:200000]:
                break
            achados = [pg.norma(re.sub(r"<!\[CDATA\[|\]\]>", "", m).replace("&amp;", "&")) for m in re.findall(r"<loc>\s*(.*?)\s*</loc>", x.corpo.decode("utf-8", "replace"), re.S)]
            if b"<sitemapindex" in x.corpo[:4000]:
                fila += [a for a in achados if a and self.mapa.meu(a) and not a.endswith(".gz")][:8]
            else:
                r += [a for a in achados if a]
        return r

    # ── Escrever a cópia ──

    def troca(self, item, solta=False):
        """A função que diz como a cópia chama cada endereço escrito dentro de ITEM; SOLTA se ele vai responder em qualquer pasta."""
        base, base_copia = item.url, up.urljoin("http://x", self.mapa.endereco(item))
        if item.pagina:
            base_copia = "http://x/" + (item.arquivo if not solta else "_/_/_/_")

        def f(u, papel, tag=None):
            nonlocal base
            if papel == "lista":
                return None
            a = pg.norma(u, base)
            if not a:
                return None
            host = up.urlsplit(a).hostname or ""
            if papel == "base":
                base = a
                return False
            if pg.RASTREIO.search(host) and papel not in ("pagina", "envio"):
                return "/_copia/vazio.js" if papel == "script" else False
            if papel == "pagina" and self.mapa.chave(self.limpa(a)) in self.deixados:
                return a + pedaco(u)
            novo = self.mapa.novo(self.limpa(a) if papel in ("pagina", "quadro") else a)
            if papel == "da_lista" and not (self.mapa.esta(a) and novo):
                return False
            if novo is None:
                return None if re.match(r"\s*https?:", u, re.I) else a + pedaco(u)
            if up.urljoin(base_copia, u.strip()).split("#")[0] == "http://x" + novo:
                return None
            return novo + pedaco(u)
        return f

    def escrever(self):
        """Cada página, estilo e programa, com os endereços da cópia."""
        for i in list(self.mapa.itens.values()):
            ext = pg.EXT.get(i.tipo)
            if self.lugar(i).startswith(self.www + os.sep):
                continue
            b, f = self.corpo(i), self.troca(i)
            if i.pagina:
                b = self.vestir(i, self.html(i), f)
            elif ext in (".css", ".js", ".m3u8") and not i.pedido:
                try:
                    t = b.decode("utf-8")
                    n = {".css": pg.varrer_css, ".js": pg.varrer_js, ".m3u8": pg.varrer_m3u8}[ext](t, f)
                    b = n.encode() if n != t else b
                except UnicodeDecodeError:
                    pass
            self.por(i.arquivo, b)
        self.apoio()

    def vestir(self, i, t, f, solta=False):
        """A página com os endereços trocados e a ponte no começo."""
        u = up.urlsplit(i.url)
        p = "" if solta else (u.path + ("?" + u.query if u.query else "")).replace("&", "&amp;").replace('"', "%22")
        return pg.gravar_html(pg.varrer_html(t, f), f'<script src="/_copia/mapa.js"></script><script src="/_copia/ponte.js" data-p="{p}"></script>')

    def casca(self):
        """A página que o servidor devolve para qualquer endereço, quando o site é um aplicativo que se monta no aparelho."""
        vistos = collections.defaultdict(list)
        for p in self.feitas():
            if self.molde(p)[0]:
                vistos[pg.resumo(self.corpo(p.item))].append(p.item)
        maior = max(vistos.values(), key=len, default=[])
        return maior[0] if len(maior) > 1 and len(maior) > len(self.feitas()) * 0.6 else None

    def por(self, rel, b):
        c = os.path.join(self.www, rel)
        os.makedirs(os.path.dirname(c), exist_ok=True)
        with open(c, "wb") as f:
            f.write(b if isinstance(b, bytes) else b.encode())

    def apoio(self):
        """A ponte, a busca e a página de quem não veio."""
        inicio = self.paginas[self.mapa.chave(self.inicio)].item
        original = inicio.url
        fora = sorted({up.urlsplit(i.url).netloc for i in self.mapa.itens.values() if not self.mapa.meu(i.url)})
        d = {"original": original, "casas": self.mapa.casas, "rastreio": pg.RASTREIO.pattern, "fora": dict.fromkeys(fora, 1), "r": self.mapa.tabela()}
        self.por("_copia/mapa.js", "window.__mapa=" + json.dumps(d, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";\n")
        shutil.copyfile(os.path.join(AQUI, "ponte.js"), os.path.join(self.www, "_copia", "ponte.js"))
        self.por("_copia/vazio.js", "")
        self.por("_copia/falta.json", "{}")
        lista = [[self.mapa.endereco(p.item), p.titulo or p.html or p.item.url, (p.texto or "")[:3000]] for p in self.feitas()]
        self.por("_copia/busca.json", json.dumps(lista, ensure_ascii=False, separators=(",", ":")))
        self.por("_copia/busca.html", BUSCA)
        casca = self.casca()
        self.por("404.html", self.vestir(casca, self.html(casca), self.troca(casca, True), True) if casca else
                 NAO_VEIO.replace("{original}", original.replace("&", "&amp;").replace('"', "%22").replace("<", "%3C")))
        if not os.path.isfile(os.path.join(self.www, "index.html")):
            para = self.mapa.endereco(inicio)
            self.por("index.html", f'<!doctype html><meta charset="utf-8"><title>{(up.urlsplit(original).netloc)}</title><meta http-equiv="refresh" content="0;url={para}"><a href="{para}">{para}</a>\n')

    # ── A prova: abrir a cópia com a internet fechada ──

    def provar(self):
        if not self.nav:
            return
        vistas = [p for p in self.feitas() if p.vista]
        servidor = Servidor(self.www)
        try:
            for volta in range(VOLTAS):
                with cf.ThreadPoolExecutor(ABAS) as pool:
                    novos = sum(pool.map(lambda p: self.conferir(p, servidor), [p for p in vistas if p.iguais is None or p.iguais[2]]))
                if not novos:
                    break
                dizer(f"  | a cópia sentiu falta de {novos} arquivos: trago e confiro de novo")
                self.baixar()
                self.escrever()
            for p in vistas:
                if p.iguais and p.iguais[0] < 0.6 and len(p.texto or "") > 80:
                    self.congelar(p, servidor)
        except nv.Travou as x:
            self.avisos.append(f"A prova parou no meio: {x}.")
        finally:
            servidor.parar()

    def abrir_copia(self, p, servidor):
        aba = self.nav.aba(barrar=lambda u: not u.startswith((servidor.raiz, "data:", "blob:")))
        aba.quer = lambda x: False
        aba.tamanho(1280, 900)
        aba.ir(servidor.raiz + self.mapa.endereco(p.item), 30)
        return aba

    def conferir(self, p, servidor):
        """Compara a cópia da página com a original. Devolve quantos arquivos que faltavam vale a pena buscar."""
        aba = self.abrir_copia(p, servidor)
        try:
            v = aba.ver()
            foto = nv.diferenca(aba, p.foto, aba.foto()) if p.foto else None
            aba.rolar(12)
            aba.mexer(15)
            pedidos = aba.fazer("() => (window.__copia || {faltas: []}).faltas.slice(0, 200)")
            faltou, novos = set(), 0
            for x in aba.falhas:                    # pediu direto a outro servidor
                faltou.add(x.url)
            for x in aba.feitos:
                if x.status == 404 and x.url.startswith(servidor.raiz):
                    faltou.add(up.urljoin(self.inicio, x.url[len(servidor.raiz):]))
            for metodo, u, corpo in pedidos:
                if metodo in ("GET", "HEAD"):
                    faltou.add(u.replace(servidor.raiz, up.urljoin(self.inicio, "/").rstrip("/")))
                elif metodo not in ("WebSocket", "EventSource"):
                    self.faltas.append(f"{metodo} {up.urlsplit(u).path}")
            for u in faltou:
                a = pg.norma(u)
                if not a or pg.RASTREIO.search(up.urlsplit(a).hostname or "") or self.mapa.chave(a) in self.tentados or (self.mapa.meu(a) and not self.rede.pode(a)):
                    continue
                self.peco(a, "recurso", p.item.url)
                novos += 1
            p.iguais = (parecidos(p.texto, v["texto"]), foto, novos)
            novos_erros = [e for e in aba.console if e not in p.erros]
            dizer(f"  | {self.mapa.endereco(p.item)}: texto {p.iguais[0]:.0%} igual" + (f", tela {1 - foto:.0%}" if foto is not None else "") + (f"; {novos_erros[0][:120]}" if novos_erros else ""))
            return novos
        finally:
            aba.fechar()

    def congelar(self, p, servidor):
        """O programa da página não se entende com a cópia: fica a página como ela apareceu, sem o programa que a apagava."""
        aba = self.nav.aba(barrar=lambda u: bool(pg.RASTREIO.search(up.urlsplit(u).hostname or "")))
        aba.quer = lambda x: False
        try:
            aba.tamanho(1280, 900)
            if aba.ir(p.url):
                return
            t = aba.fazer(CONGELAR)
        except nv.Travou:
            return
        finally:
            aba.fechar()
        f = self.troca(p.item)
        antes = os.path.join(self.www, p.item.arquivo)
        with open(antes, "rb") as g:
            velho = g.read()
        pg.varrer_html(t, lambda u, papel, tag: self.peco(pg.norma(u, p.item.url), "imagem", p.item.url) if papel in ("imagem", "estilo", "recurso") else None)
        self.baixar()
        self.por(p.item.arquivo, self.vestir(p.item, t, f))
        aba = self.abrir_copia(p, servidor)
        try:
            agora = parecidos(p.texto, aba.ver()["texto"])
        finally:
            aba.fechar()
        if agora > p.iguais[0] + 0.1:
            p.iguais, p.congelada = (agora, None, 0), True
            dizer(f"  | {self.mapa.endereco(p.item)}: ficou a página pronta, sem o programa dela ({agora:.0%} do texto)")
        else:
            with open(antes, "wb") as g:
                g.write(velho)

    # ── Tudo ──

    def fazer(self):
        t0 = time.time()
        try:
            dizer(f"Clonar {self.inicio}")
            self.percorrer()
            dizer(f"{len(self.feitas())} páginas. Agora os arquivos que elas usam")
            self.baixar()
            self.escrever()
            if self.nav:
                dizer("Abro a cópia com a internet fechada e comparo com o original")
                self.provar()
            r = self.resumo(time.time() - t0)
        finally:
            if self.nav:
                self.nav.fechar()
        shutil.rmtree(self.cru, ignore_errors=True)
        return r

    def melhor_icone(self):
        """A imagem quadrada que o site usa como ícone de aplicativo."""
        inicio = self.paginas[self.mapa.chave(self.inicio)].item
        achados = []

        def ver(m):
            a = pg.atributos(m[3])
            if re.search(r"icon", a.get("rel", ""), re.I) and a.get("href"):
                n = max([int(x) for x in re.findall(r"(\d+)x\d+", a.get("sizes", ""))] + [180 if "apple" in a["rel"].lower() else 16])
                achados.append((n, a["href"]))
        for m in pg.TAG.finditer(self.html(inicio)):
            if (m[2] or "").lower() == "link":
                ver(m)
        for _, u in sorted(achados, reverse=True) + [(0, "/favicon.ico")]:
            i = self.mapa.esta(pg.norma(u, inicio.url) or "")
            if i and i.tipo in ("image/png", "image/webp", "image/jpeg", "image/x-icon", "image/vnd.microsoft.icon"):
                return i.arquivo
        return None

    def resumo(self, segundos):
        feitas, itens = self.feitas(), list(self.mapa.itens.values())
        inicio = self.paginas[self.mapa.chave(self.inicio)]
        vistas = [p for p in feitas if p.iguais]
        formas = {(f["metodo"], f["senha"], f["para"]) for p in feitas for f in p.formas if self.mapa.meu(pg.norma(str(f["para"])) or "")}
        nao_deu = {u: m for u, m in self.perdidos.items() if not self.mapa.esta(u)}
        so_no_servidor = []
        if any(s for _, s, _ in formas):
            so_no_servidor.append("entrar na conta (o cadastro das pessoas fica no servidor)")
        if any(m.lower() == "post" and not s for m, s, _ in formas):
            so_no_servidor.append("enviar formulários (na cópia, o envio fica guardado só no aparelho)")
        if self.sockets:
            so_no_servidor.append("a parte ao vivo (mensagens, cotações, notificações)")
        if self.faltas:
            so_no_servidor.append("o que o servidor calcula na hora: " + ", ".join(sorted(set(self.faltas))[:5]))
        tamanho = sum(os.path.getsize(os.path.join(d, a)) for d, _, nomes in os.walk(self.www) for a in nomes)
        return {"versao": VERSAO, "site": inicio.item.url, "titulo": (inicio.titulo or inicio.html or up.urlsplit(self.inicio).netloc)[:120],
                "quando": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "segundos": round(segundos), "inicio": self.mapa.endereco(inicio.item), "icone": self.melhor_icone(),
                "paginas": len(feitas), "na_fila": len(self.fila), "arquivos": len(itens) - len(feitas), "bytes": tamanho, "respostas_gravadas": len(self.gravadas),
                "formularios": len(formas), "programa": bool(self.nav), "sem_navegador": self.navegador_porque,
                "provadas": [{"pagina": self.mapa.endereco(p.item), "texto": round(p.iguais[0], 3), "tela": round(1 - p.iguais[1], 3) if p.iguais[1] is not None else None,
                              "congelada": p.congelada} for p in vistas],
                "barreiras": self.barreiras, "ficaram_no_original": len(self.deixados), "barradas_pelo_robots": len(self.barradas), "nao_vieram": dict(list(nao_deu.items())[:60]), "n_nao_vieram": len(nao_deu),
                "grandes": self.grandes[:20],
                "outros_sites": dict(self.externos.most_common(15)), "fica_no_servidor": so_no_servidor, "avisos": self.avisos}


# ── Repositórios, bibliotecas e arquivos ──

REPOSITORIO = re.compile(r"https?://(?:www\.)?(github\.com|gitlab\.com|bitbucket\.org|codeberg\.org|gitee\.com)/([^/?#]+)/([^/?#]+?)(?:\.git)?/?(?:(?:-/)?(?:tree|blob|src/branch)/([^/?#]+)[^?#]*|(?:issues|pulls?|wiki|actions|releases)/?)?(?:[?#].*)?$")
NAO_E_DONO = {"features", "topics", "orgs", "marketplace", "sponsors", "settings", "explore", "collections", "trending", "search", "login", "about", "pricing", "enterprise", "apps", "users", "help"}


def _nuget(n, d):
    v = ([x for x in d["versions"] if "-" not in x] or d["versions"])[-1]
    return v, f"https://api.nuget.org/v3-flatcontainer/{n.lower()}/{v}/{n.lower()}.{v}.nupkg", None


def _pip(n, d):
    a = sorted(d["urls"], key=lambda x: x["packagetype"] != "sdist")
    links = d["info"].get("project_urls") or {}
    return d["info"]["version"], a[0]["url"], next((u for k, u in links.items() if re.search(r"source|repo|code|github", k, re.I)), None)


MAVEN = ("https://repo1.maven.org/maven2/", "https://maven-central.storage-download.googleapis.com/maven2/")     # o principal e o espelho dele


def _maven(n, t):
    g, a = n.split(":")[:2]
    v = re.search(r"<release>([^<]+)", t)[1] if "<release>" in t else re.findall(r"<version>([^<]+)", t)[-1]
    return v, f"{MAVEN[0]}{g.replace('.', '/')}/{a}/{v}/{a}-{v}.jar", None


# De cada loja: a página dela, onde perguntar, e como tirar da resposta (versão, arquivo, repositório).
LOJAS = {
    "npm": (r"npmjs\.com/package/((?:@[^/?#]+/)?[^/?#]+)", "https://registry.npmjs.org/{}/latest",
            lambda n, d: (d["version"], d["dist"]["tarball"], (d.get("repository") or {}).get("url") if isinstance(d.get("repository"), dict) else None)),
    "pip": (r"pypi\.org/project/([^/?#]+)", "https://pypi.org/pypi/{}/json", _pip),
    "crate": (r"crates\.io/crates/([^/?#]+)", "https://crates.io/api/v1/crates/{}",
              lambda n, d: (d["crate"]["max_stable_version"] or d["crate"]["newest_version"],
                            f"https://static.crates.io/crates/{n}/{n}-{d['crate']['max_stable_version'] or d['crate']['newest_version']}.crate", d["crate"].get("repository"))),
    "gem": (r"rubygems\.org/gems/([^/?#]+)", "https://rubygems.org/api/v1/gems/{}.json", lambda n, d: (d["version"], d["gem_uri"], d.get("source_code_uri"))),
    "nuget": (r"nuget\.org/packages/([^/?#]+)", "https://api.nuget.org/v3-flatcontainer/{}/index.json", _nuget),
    "composer": (r"packagist\.org/packages/([^/?#]+/[^/?#]+)", "https://repo.packagist.org/p2/{}.json",
                 lambda n, d: (lambda x: (x["version"], x["dist"]["url"], x["source"]["url"]))(d["packages"][n.lower()][0])),
    "pub": (r"pub\.dev/packages/([^/?#]+)", "https://pub.dev/api/packages/{}",
            lambda n, d: (d["latest"]["version"], d["latest"]["archive_url"], d["latest"]["pubspec"].get("repository") or d["latest"]["pubspec"].get("homepage"))),
    "maven": (r"(?:mvnrepository\.com/artifact|central\.sonatype\.com/artifact)/([^/?#]+/[^/?#]+)", MAVEN[0] + "{}/maven-metadata.xml", _maven),
}


def biblioteca(alvo):
    """(loja, nome) se o que a pessoa escreveu é uma biblioteca."""
    m = re.match(r"(npm|pip|pypi|crate|cargo|gem|nuget|composer|pub|maven):(?!//)(.+)$", alvo.strip())
    if m:
        return {"pypi": "pip", "cargo": "crate"}.get(m[1], m[1]), m[2].strip()
    for loja, (pagina, _, _) in LOJAS.items():
        m = re.search(r"^(?:https?://)?(?:www\.)?" + pagina, alvo.strip())
        if m:
            return loja, m[1].replace("/", ":") if loja == "maven" else up.unquote(m[1])
    return None


def pedir_a(rede, url, **k):
    """Do Maven, se o principal recusar, o espelho responde."""
    if not url.startswith(MAVEN[0]):
        return rede.pegar(url, **k)
    try:
        r = rede.pegar(url, tentativas=1, **k)
        if r.status == 200:
            return r
    except (OSError, rd.Parou):
        pass
    return rede.pegar(url.replace(MAVEN[0], MAVEN[1]), **k)


def trazer_biblioteca(rede, loja, nome, saida):
    _, onde, ler = LOJAS[loja]
    caminho = nome.split(":")[0].replace(".", "/") + "/" + nome.split(":")[1] if loja == "maven" else nome.lower() if loja in ("nuget", "composer") else nome.replace("/", "%2F") if loja == "npm" else nome
    r = pedir_a(rede, onde.format(caminho), limite=100 << 20)
    if r.status != 200:
        raise OSError(f"não achei a biblioteca {nome} em {loja} (o servidor respondeu {r.status})")
    texto = r.corpo.decode("utf-8", "replace")
    versao, url, repositorio = ler(nome, texto if loja == "maven" else json.loads(texto))
    d = trazer_arquivo(rede, url, saida)
    if repositorio:
        repositorio = re.sub(r"^(git\+)?(ssh|git|https?)://(git@)?", "https://", repositorio).removesuffix(".git")
        dizer(f"O código-fonte inteiro dela está em {repositorio}")
    return {**d, "especie": "biblioteca", "titulo": f"{nome} {versao}", "loja": loja, "versao_dela": versao, "repositorio": repositorio}


def trazer_arquivo(rede, url, saida):
    pasta = os.path.join(saida, "arquivo")
    os.makedirs(pasta, exist_ok=True)
    tmp = os.path.join(pasta, "baixando")
    rede.avisa = lambda n, total: dizer(f"  | {n / 1e6:.0f} MB" + (f" de {total / 1e6:.0f} MB ({n * 100 // total}%)" if total else ""))
    r = pedir_a(rede, url, limite=16 << 30, arquivo=tmp, prazo=120)
    if r.status != 200 or not r.arquivo:
        raise OSError(f"o servidor respondeu {r.status}")
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", r.cab.get("content-disposition", ""), re.I)
    nome = up.unquote(m[1]) if m else up.unquote(up.urlsplit(r.final).path.rstrip("/").rsplit("/", 1)[-1])
    nome = re.sub(r'[\x00-\x1f<>:"/|?*\\]', "_", nome).strip(". ") or "arquivo"
    if "." not in nome and pg.EXT.get(r.tipo):
        nome += pg.EXT[r.tipo]
    dest = os.path.join(pasta, nome[-150:])
    os.replace(tmp, dest)
    return {"especie": "arquivo", "titulo": nome, "site": url, "caminho": dest, "bytes": os.path.getsize(dest)}


def trazer_repositorio(url, saida, ramo=None):
    dest = os.path.join(saida, "codigo")
    dizer(f"Repositório {url}")
    shutil.rmtree(dest, ignore_errors=True)
    r = subprocess.run(["git", "clone", "--progress", "--depth", "1", "--recurse-submodules", "--shallow-submodules", *(["-b", up.unquote(ramo)] if ramo else []), url, dest],
                       stdin=subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"})
    if r.returncode or not os.path.isdir(dest):
        raise OSError("o repositório não existe, é privado ou a internet caiu")
    tamanho = sum(os.path.getsize(os.path.join(d, a)) for d, _, nomes in os.walk(dest) if ".git" not in d.split(os.sep) for a in nomes if not os.path.islink(os.path.join(d, a)))
    return {"especie": "repositorio", "titulo": url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git"), "site": url, "caminho": dest, "bytes": tamanho}


def trazer(alvo, url, saida, como=None, **op):
    """Descobre o que há no endereço e traz."""
    casa = lambda: rd.Rede(2, respeita=False, log=dizer)  # noqa: E731
    achada = biblioteca(alvo) if como != "site" else None
    if achada:
        dizer(f"Biblioteca {achada[1]} ({achada[0]})")
        return trazer_biblioteca(casa(), *achada, saida)
    m = REPOSITORIO.match(url)
    if como != "site" and (url.endswith(".git") or m and m[2] not in NAO_E_DONO):
        return trazer_repositorio(f"https://{m[1]}/{m[2]}/{m[3]}" if m else url, saida, m[4] if m else None)
    if como != "site":
        r = casa().pegar(url, aceita=lambda c, f: False)
        if r.status == 200 and pg.EXT.get(r.tipo) != ".html":
            dizer(f"Arquivo {url}")
            return trazer_arquivo(casa(), url, saida)
    return {"especie": "site", "caminho": os.path.join(saida, "www"), **Clone(url, saida, **op).fazer()}


def pedaco(u):
    return u[u.index("#"):] if "#" in u else ""


def envio_limpo(t, cab):
    """O que foi enviado, sem o separador sorteado de um formulário com arquivos."""
    tipo = next((v for k, v in cab.items() if k.lower() == "content-type"), "")
    m = re.search(r"boundary=\"?([^\";]+)", tipo)
    if not m:
        return t
    r = []
    for parte in t.split("--" + m[1])[1:-1]:
        cabeca, _, corpo = parte.partition("\r\n\r\n")
        n = re.search(r'name="([^"]*)"', cabeca)
        r.append(f"{n[1] if n else ''}={'' if 'filename=' in cabeca else corpo.removesuffix(chr(13) + chr(10))}")
    return "\n".join(r)


def parecidos(a, b):
    """Que parte das palavras da página original aparece na cópia."""
    x, y = collections.Counter(re.findall(r"\w+", (a or "").lower())), collections.Counter(re.findall(r"\w+", (b or "").lower()))
    n = sum(x.values())
    return sum((x & y).values()) / n if n else 1.0


CONGELAR = """() => {
  const c = document.documentElement.cloneNode(true);
  c.querySelectorAll('script,noscript,template,link[rel=preload],link[rel=modulepreload]').forEach(e => e.remove());
  const ja = [...document.styleSheets].filter(s => s.ownerNode && s.ownerNode.tagName === 'STYLE' && !s.ownerNode.textContent.trim());
  ja.forEach(s => { try { const e = document.createElement('style'); e.textContent = [...s.cssRules].map(r => r.cssText).join('\\n'); c.querySelector('head').append(e); } catch (x) { } });
  return '<!DOCTYPE html>\\n' + c.outerHTML;
}"""
BUSCA = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Busca</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:720px;margin:0 auto;padding:16px;color-scheme:light dark}input{font:inherit;width:100%;padding:10px;box-sizing:border-box}
a{display:block;font-weight:600;margin-top:18px}p{margin:2px 0;opacity:.8}</style></head>
<body><form><input name="q" type="search" autofocus></form><div id="r"></div>
<script>
var q = new URLSearchParams(location.search).get('q') || '', limpo = function (t) { return t.normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase(); };
document.querySelector('input').value = q;
if (q) fetch('/_copia/busca.json').then(function (r) { return r.json(); }).then(function (l) {
  var termos = limpo(q).split(/\\s+/).filter(Boolean), r = document.getElementById('r'), n = 0;
  l.map(function (p) {
    var t = limpo(p[1]), x = limpo(p[2]), v = 0;
    var todos = termos.every(function (w) { var a = t.indexOf(w) >= 0, b = x.indexOf(w) >= 0; v += a * 5 + b; return a || b; });
    return [todos ? v : 0, p, x.indexOf(termos[0])];
  }).filter(function (a) { return a[0]; }).sort(function (a, b) { return b[0] - a[0]; }).slice(0, 100).forEach(function (a) {
    var e = document.createElement('a'), p = document.createElement('p'), i = Math.max(0, a[2] - 60);
    e.href = a[1][0]; e.textContent = a[1][1]; p.textContent = (i ? '…' : '') + a[1][2].slice(i, i + 200) + '…';
    r.append(e, p); n++;
  });
  if (!n) r.textContent = /^pt/.test(navigator.language) ? 'Nada na cópia com essas palavras.' : 'Nothing in this copy matches.';
});
</script></body></html>
"""
NAO_VEIO = """<!doctype html>
<html><head><script src="/_copia/mapa.js"></script><script src="/_copia/ponte.js" data-p=""></script>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>404</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:560px;margin:12vh auto;padding:16px;color-scheme:light dark}</style></head>
<body><h1>Esta página não veio na cópia</h1><p><a id="o" href="{original}" rel="noopener">Abrir no site original</a></p><p><a href="/">Voltar ao começo</a></p>
<script>document.getElementById('o').href = new URL(location.pathname + location.search, "{original}").href;</script></body></html>
"""


class Servidor:
    """A cópia como um servidor de arquivos comum a entrega, na própria máquina."""

    def __init__(self, pasta, porta=0):
        class H(http.server.SimpleHTTPRequestHandler):
            extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm", ".webp": "image/webp",
                              ".avif": "image/avif", ".woff2": "font/woff2", ".woff": "font/woff", ".webmanifest": "application/manifest+json", ".m3u8": "application/vnd.apple.mpegurl",
                              ".html": "text/html; charset=utf-8"}

            def send_error(self, code, message=None, explain=None):
                if code != 404:
                    return super().send_error(code, message, explain)
                try:
                    with open(os.path.join(pasta, "404.html"), "rb") as f:
                        b = f.read()
                except OSError:
                    b = b"404"
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(b)

            def list_directory(self, path):
                return self.send_error(404)

            def log_message(self, *a):
                pass
        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", porta), functools.partial(H, directory=pasta))
        self.s.daemon_threads = True
        self.raiz = f"http://127.0.0.1:{self.s.server_port}"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def parar(self):
        self.s.shutdown()
        self.s.server_close()


# Um site de duas páginas em que a lista só aparece com o programa rodando e o servidor respondendo.
SITE_DE_PROVA = {
    "index.html": """<!doctype html><html><head><meta charset="utf-8"><title>Prova</title><link rel="stylesheet" href="/e.css"></head><body><h1>Prova do clonar</h1>
<ul id="l"></ul><p><a href="/sobre/">Sobre</a></p><script src="/p.js"></script></body></html>""",
    "e.css": "body{font:18px sans-serif;background:#eef}li{color:#264}",
    "p.js": """fetch('/api/lista.json?_=' + Date.now()).then(r => r.json()).then(d => {
  document.getElementById('l').innerHTML = d.map(x => '<li>' + x + '</li>').join('');
});""",
    "api/lista.json": '["maçã que veio do servidor", "pera que veio do servidor"]',
    "sobre/index.html": '<!doctype html><html><head><meta charset="utf-8"><title>Sobre</title></head><body><p>A segunda página. <a href="/">Voltar</a></p></body></html>',
}


def provar():
    pasta = tempfile.mkdtemp(prefix="clonar-prova-")
    for nome, texto in SITE_DE_PROVA.items():
        c = os.path.join(pasta, "site", nome)
        os.makedirs(os.path.dirname(c), exist_ok=True)
        with open(c, "w") as f:
            f.write(texto)
    s = Servidor(os.path.join(pasta, "site"))
    try:
        r = Clone(s.raiz + "/", os.path.join(pasta, "copia"), navegador=2).fazer()
    finally:
        s.parar()
        shutil.rmtree(pasta, ignore_errors=True)
    falta = [m for m, certo in (
        (r["sem_navegador"] or "o navegador não abriu", r["programa"]), ("não vieram as duas páginas", r["paginas"] == 2),
        ("a resposta do servidor não ficou na cópia", r["respostas_gravadas"] == 1), ("a cópia não abriu igual", r["provadas"] and all(x["texto"] == 1 for x in r["provadas"]))) if not certo]
    dizer(f"erro: {'; '.join(falta)}" if falta else "Funciona: a cópia abriu com a internet fechada, com a lista que só o servidor sabia")
    return 1 if falta else 0


def endereco(t):
    """O endereço completo do que a pessoa escreveu."""
    t = t.strip()
    if not re.match(r"[a-z][a-z0-9+.-]*://", t, re.I):
        t = "https://" + t
    return pg.norma(t)


def falar(r):
    if r["especie"] != "site":
        return dizer(f"{r['titulo']}: {r['bytes'] / 1e6:.1f} MB em {r['caminho']}")
    dizer(f"{r['titulo']}: {r['paginas']} páginas e {r['arquivos']} arquivos, {r['bytes'] / 1e6:.1f} MB, em {r['segundos']} s")
    if r["provadas"]:
        dizer(f"Conferidas com a internet fechada: {len(r['provadas'])} páginas, {sum(x['texto'] for x in r['provadas']) / len(r['provadas']):.0%} do texto igual ao original")
    if r["na_fila"]:
        dizer(f"Ficaram {r['na_fila']} páginas na fila: aumente com --paginas")
    if r["barradas_pelo_robots"]:
        dizer(f"{r['barradas_pelo_robots']} páginas ficaram de fora porque o robots.txt do site pede (se o site é seu, --meu-site)")
    if r["n_nao_vieram"]:
        dizer(f"{r['n_nao_vieram']} arquivos não vieram")
    if r["barreiras"]:
        dizer(f"O site tem uma barreira contra robôs e ela apareceu em {r['barreiras']} páginas. Eu não passo por cima dela: o que veio é o que ele deixou")
    if r["ficaram_no_original"]:
        dizer(f"{r['ficaram_no_original']} links são de coisas para baixar: na cópia, eles continuam apontando para o original")
    for x in r["fica_no_servidor"]:
        dizer(f"Fica no servidor do original: {x}")


def main(args):
    op, alvo, i = {}, None, 0
    numeros, textos = {"--paginas": "paginas", "--megas": "megas", "--navegador": "navegador", "--minutos": "minutos"}, {"--so": "so", "--fora": "fora"}
    saida = como = None
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        if a == "--provar":
            return provar()
        if a == "--meu-site":
            op["meu_site"] = True
        elif a in numeros or a in textos or a in ("--saida", "--como"):
            i += 1
            if i >= len(args):
                print(f"erro: falta o valor de {a}")
                return 2
            if a == "--saida":
                saida = args[i]
            elif a == "--como":
                como = args[i]
            elif a in textos:
                op[textos[a]] = args[i]
            elif args[i].isdigit():
                op[numeros[a]] = int(args[i])
            else:
                print(f"erro: {a} pede um número")
                return 2
        elif a == "--servir":
            s = Servidor(os.path.abspath(args[i + 1]), int(args[i + 2]) if len(args) > i + 2 else 8080)
            print(f"A cópia está em {s.raiz} (Ctrl+C para)", flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                return 0
        elif a.startswith("--"):
            print(f"erro: não conheço {a}")
            return 2
        else:
            alvo = a
        i += 1
    url = endereco(alvo) if alvo and not re.match(r"(npm|pip|pypi|crate|cargo|gem|nuget|composer|pub|maven):(?!//)", alvo) else alvo
    if not url:
        print(__doc__ if not alvo else f"erro: {alvo} não é um endereço de site")
        return 2
    saida = os.path.abspath(saida or re.sub(r"[^\w.-]+", "_", up.urlsplit(url).netloc or url) + "-clone")
    os.makedirs(saida, exist_ok=True)
    try:
        r = trazer(alvo, url, saida, como, **op)
        with open(os.path.join(saida, "clone.json"), "w") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
    except (OSError, rd.Parou, nv.Travou, KeyError, IndexError, ValueError) as x:
        print(f"erro: {x or x.__class__.__name__}")
        return 1
    falar(r)
    if r["especie"] != "site":
        return 0
    ruim = [x for x in r["provadas"] if x["texto"] < 0.6]
    return 3 if ruim or r["n_nao_vieram"] > max(5, r["arquivos"] // 5) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
