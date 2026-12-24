"""Busca arquivos de um site com educação: poucos pedidos por vez, respeitando o robots.txt e os pedidos de espera do servidor."""

import gzip
import http.cookiejar
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
import zlib
from urllib.parse import urlsplit

NOME = "TrecompiClone"
AGENTE = f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{{}}.0.0.0 Safari/537.36 {NOME}/1.0"
ESPERA_MAX, CALMA = 60, 1         # segundos: o que o servidor manda esperar, e o que se espera entre dois pedidos num site que pede calma


class Parou(Exception):
    """O site pediu para parar, ou a internet caiu: não adianta insistir."""


class Resposta:
    def __init__(self, url, final, status, cab, corpo, arquivo=None, cortado=False):
        self.url, self.final, self.status, self.cab, self.corpo, self.arquivo, self.cortado = url, final, status, cab, corpo, arquivo, cortado

    @property
    def tipo(self):
        return self.cab.get("content-type", "").split(";")[0].strip().lower()

    @property
    def tamanho(self):
        return os.path.getsize(self.arquivo) if self.arquivo else len(self.corpo)


class Rede:
    def __init__(self, fios=4, pausa=0.1, respeita=True, versao=140, log=print, diario=None):
        self.pausa, self.respeita, self.log, self.diario = pausa, respeita, log, diario
        self.agente = AGENTE.format(versao)
        self.vagas, self.tranca = threading.Semaphore(fios), threading.Lock()
        self.vez, self.robos, self.recusas = {}, {}, {}
        self.biscoitos = http.cookiejar.CookieJar()
        contexto = ssl.create_default_context()
        self.abre = urllib.request.build_opener(urllib.request.HTTPSHandler(context=contexto), urllib.request.HTTPCookieProcessor(self.biscoitos))
        self.baixados, self.avisa = 0, None

    def pode(self, url):
        """O robots.txt do site deixa um robô ler este endereço?"""
        if not self.respeita:
            return True
        u = urlsplit(url)
        raiz = f"{u.scheme}://{u.netloc}"
        with self.tranca:
            r = self.robos.get(raiz)
        if r is None:
            r = urllib.robotparser.RobotFileParser()
            try:
                x = self._pedir(raiz + "/robots.txt", {}, 512 << 10, None, 15)
                r.parse(x.corpo.decode("utf-8", "replace").splitlines() if x.status == 200 and b"<html" not in x.corpo[:2000].lower() else [])
            except (OSError, ValueError, Parou):
                r.parse([])
            with self.tranca:
                self.robos[raiz] = r
            if r.crawl_delay(NOME):
                self.log(f"{u.netloc} pede calma aos robôs: faço um pedido por segundo")
        return r.can_fetch(NOME, url)

    def _esperar(self, host, robo=None):
        with self.tranca:
            agora = time.monotonic()
            quando = max(agora, self.vez.get(host, 0))
            self.vez[host] = quando + max(self.pausa, min(robo or 0, CALMA))
        if quando > agora:
            time.sleep(quando - agora)

    def _pedir(self, url, cab, limite, arquivo, prazo, aceita=None):
        u = urlsplit(url)
        robo = self.robos.get(f"{u.scheme}://{u.netloc}")
        self._esperar(u.netloc, robo.crawl_delay(NOME) if robo and self.respeita else None)
        t0 = time.monotonic()
        pedido = urllib.request.Request(url, headers={"User-Agent": self.agente, "Accept": "*/*", "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
                                                      "Accept-Encoding": "gzip, deflate", **cab})
        try:
            r = self.abre.open(pedido, timeout=prazo)
        except urllib.error.HTTPError as x:
            r = x
        with r:
            c = {k.lower(): v for k, v in r.headers.items()}
            solta = {"gzip": lambda: zlib.decompressobj(31), "x-gzip": lambda: zlib.decompressobj(31), "deflate": lambda: zlib.decompressobj()}.get(
                c.get("content-encoding", "").lower(), lambda: None)()
            total, partes, avisos = 0, [], 0
            cortado = bool(aceita and not aceita(c, r.geturl()))      # nem começa a trazer o que não interessa
            saida = open(arquivo + ".parte", "wb") if arquivo and r.status == 200 else None
            try:
                while not cortado:
                    b = r.read(1 << 16)
                    if not b:
                        break
                    if solta:
                        try:
                            b = solta.decompress(b)
                        except zlib.error:                   # "deflate" sem o cabeçalho do zlib
                            solta = zlib.decompressobj(-15)
                            b = solta.decompress(b)
                    total += len(b)
                    if self.avisa and time.monotonic() - t0 > 3 + 3 * avisos:
                        avisos += 1
                        self.avisa(total, int(c.get("content-length") or 0) if not solta else 0)
                    if total > limite:
                        cortado = True
                        break
                    saida.write(b) if saida else partes.append(b)
            finally:
                if saida:
                    saida.close()
            if saida:
                os.replace(arquivo + ".parte", arquivo) if not cortado else os.remove(arquivo + ".parte")
            with self.tranca:
                self.baixados += total
                if self.diario:
                    with open(self.diario, "a") as d:
                        d.write(f"{time.strftime('%H:%M:%S')} {r.status} {total} {time.monotonic() - t0:.1f}s{' cortado' if cortado else ''} {url}\n")
            return Resposta(url, r.geturl(), r.status, c, b"".join(partes), arquivo if saida and not cortado else None, cortado)

    def pegar(self, url, referencia=None, limite=50 << 20, arquivo=None, prazo=30, tentativas=3, aceita=None):
        """A resposta do endereço. ACEITA(cabeçalhos, endereço final) diz se vale trazer o corpo. OSError se não deu; Parou se o site mandou parar."""
        host = urlsplit(url).netloc
        cab = {"Referer": referencia} if referencia else {}
        erro = None
        for vez in range(tentativas):
            if self.recusas.get(host, 0) >= 4:
                raise Parou(f"{host} pediu para parar")
            with self.vagas:
                try:
                    r = self._pedir(url, cab, limite, arquivo, prazo, aceita)
                except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError, EOFError) as x:
                    erro = x
                    r = None
                except (ValueError, UnicodeError, zlib.error, gzip.BadGzipFile) as x:
                    raise OSError(f"resposta que não dá para ler: {x}") from None
            if r is None:
                time.sleep(1.5 * 2 ** vez)
                continue
            if r.status in (429, 503):
                m = re.match(r"\d+$", r.cab.get("retry-after", ""))
                quanto = min(int(m[0]) if m else 4 * 2 ** vez, ESPERA_MAX)
                with self.tranca:
                    self.recusas[host] = self.recusas.get(host, 0) + 1
                    self.pausa = min(self.pausa * 2 + 0.1, 3)
                    self.vez[host] = time.monotonic() + quanto
                self.log(f"{host} pediu para esperar {quanto} s")
                continue
            with self.tranca:
                self.recusas[host] = 0
            return r
        raise erro if isinstance(erro, OSError) else OSError(f"{url}: não respondeu")
