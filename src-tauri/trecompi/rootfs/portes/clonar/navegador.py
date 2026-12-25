"""Um Chromium sem tela, conduzido por um cano: abre a página como uma pessoa, rola, abre abas e menus, e anota tudo o que ela pediu ao servidor."""

import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

NOMES = ("chromium-headless-shell", "chrome-headless-shell", "chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
OPCOES = """--remote-debugging-pipe --no-sandbox --no-zygote --disable-gpu --disable-dev-shm-usage --no-first-run --no-default-browser-check --mute-audio --hide-scrollbars
 --disable-background-networking --disable-component-update --disable-sync --disable-extensions --disable-breakpad --password-store=basic --use-mock-keychain --lang=pt-BR
 --disable-site-isolation-trials --disable-features=IsolateOrigins,site-per-process,Translate,OptimizationHints,MediaRouter,AcceptCHFrame,LocalNetworkAccessChecks""".split()
# O Chromium lê os comandos no arquivo 3 e responde no 4; quem os põe nesses números é este arranque.
ARRANQUE = """import fcntl, os, sys
r, w = (fcntl.fcntl(int(x), fcntl.F_DUPFD, 30) for x in sys.argv[1:3])
os.dup2(r, 3); os.dup2(w, 4); os.close(r); os.close(w)
os.execv(sys.argv[3], sys.argv[3:])"""
DEMORADOS = {"WebSocket", "EventSource", "Media", "Ping", "CSPViolationReport", "Prefetch"}
ROLAR = """async (telas) => {
  const dorme = ms => new Promise(r => setTimeout(r, ms)), d = document.scrollingElement || document.documentElement;
  for (let i = 0, antes = -1; i < telas && d.scrollTop !== antes; i++) { antes = d.scrollTop; scrollBy(0, innerHeight * 0.9); await dorme(120); }
  await dorme(200); scrollTo(0, 0); return d.scrollHeight;
}"""
# Só o que abre e fecha coisas na própria página. Nunca um botão de enviar, comprar, apagar ou entrar.
CLICAR = """async (limite) => {
  const dorme = ms => new Promise(r => setTimeout(r, ms));
  const nunca = new RegExp('compr|buy|pag(ar|amento)|checkout|cart|carrinho|delet|exclu|remov|apag|log ?(in|out|off)|sign|sair|entrar|cadastr|regist|' +
    'assin|subscri|envi|send|submit|post|publi|print|imprim|download|baixar|like|curt|follow|segu', 'i');
  const alvos = '[role=tab],[aria-expanded="false"],summary,[data-toggle],[data-bs-toggle],[aria-haspopup]:not(input):not(select),[aria-controls]:not(input),.accordion-button';
  const mais = /^(\\+|(carregar|ver|mostrar|exibir|load|show|see|view) (mais|more))/i;
  const lista = [...document.querySelectorAll(alvos), ...[...document.querySelectorAll('button')].filter(b => mais.test(b.innerText.trim()))];
  let n = 0, endereco = location.href;
  for (const e of new Set(lista)) {
    if (n >= limite) break;
    const r = e.getBoundingClientRect(), a = e.closest('a[href]'), dito = [e.innerText, e.getAttribute('aria-label'), e.id, e.title].join(' ');
    if (!r.width || !r.height || e.disabled || nunca.test(dito) || (e.type === 'submit' && e.form) || (a && !/^(#|javascript:)/.test(a.getAttribute('href')))) continue;
    e.click(); n++;
    await dorme(60);
    if (location.href.split('#')[0] !== endereco.split('#')[0]) { history.back(); await dorme(300); }
  }
  return n;
}"""
VER = """() => ({
  links: [...new Set([...document.querySelectorAll('a[href],area[href]')].map(a => a.href).filter(x => /^http/.test(x)))],
  titulo: document.title, texto: document.body ? document.body.innerText : '', url: location.href,
  formas: [...document.forms].map(f => ({metodo: f.method, para: f.action && f.action.toString(), senha: !!f.querySelector('input[type=password]'),
    campos: [...f.elements].filter(e => e.name).map(e => e.name).slice(0, 20)})),
  quadros: [...document.querySelectorAll('iframe[src]')].map(q => q.src)
})"""


class Travou(Exception):
    """O navegador não abriu ou parou de responder."""


def achar():
    dito = os.environ.get("CLONAR_NAVEGADOR")
    if dito:
        return dito if os.path.isfile(dito) else None
    junto = os.path.join(os.path.dirname(os.path.realpath(__file__)), "chrome-headless-shell")  # na bancada, ele vem ao lado
    if os.path.isfile(junto):
        return junto
    return next((c for c in (shutil.which(n) for n in NOMES) if c), None)


class Pedido:
    __slots__ = ("url", "metodo", "envio", "tipo", "status", "cab", "mime", "corpo", "dono", "de", "inicio", "erro", "cabpedido")

    def __init__(self, url, metodo, envio, tipo, dono, cabpedido):
        self.url, self.metodo, self.envio, self.tipo, self.dono, self.cabpedido = url, metodo, envio, tipo, dono, cabpedido
        self.status, self.cab, self.mime, self.corpo, self.erro, self.de, self.inicio = 0, {}, "", None, None, [], time.monotonic()


class Navegador:
    def __init__(self, programa=None, opcoes=(), agente=None, versao_minima=0):
        self.programa = programa or achar()
        if not self.programa:
            raise Travou("não há navegador nesta bancada")
        self.perfil = tempfile.mkdtemp(prefix="clonar-")
        ler, escreve = os.pipe()
        self.le, responde = os.pipe()
        self.escreve = escreve
        self.n, self.espera, self.sessoes, self.tranca, self.morto = 0, {}, {}, threading.Lock(), False
        self.erros = open(os.path.join(self.perfil, "erros.log"), "wb")
        cheio = [] if "headless" in os.path.basename(self.programa) else ["--headless=new"]
        self.p = subprocess.Popen([sys.executable, "-I", "-c", ARRANQUE, str(ler), str(responde), self.programa, *OPCOES, *cheio, f"--user-data-dir={self.perfil}/p",
                                   *shlex.split(os.environ.get("CLONAR_NAVEGADOR_OPCOES", "")), *opcoes, "about:blank"],
                                  pass_fds=(ler, responde), stdin=subprocess.DEVNULL, stdout=self.erros, stderr=self.erros, start_new_session=True)
        os.close(ler)
        os.close(responde)
        threading.Thread(target=self._ouvir, daemon=True).start()
        try:
            v = self.cmd("Browser.getVersion", prazo=60)
        except Travou:
            motivo = self.motivo()
            self.fechar()
            raise Travou(motivo) from None
        self.versao = v["product"].split("/")[-1]
        self.agente = agente or v["userAgent"].replace("HeadlessChrome", "Chrome")

    def motivo(self):
        try:
            with open(self.erros.name, "rb") as f:
                t = [x for x in f.read()[-4000:].decode("utf-8", "replace").splitlines() if x.strip()]
        except OSError:
            t = []
        rc = self.p.poll()
        return "o navegador não abriu" + (f" (saída {rc})" if rc is not None else "") + (f": {t[-1][:200]}" if t else "")

    def _ouvir(self):
        resto = b""
        while True:
            try:
                b = os.read(self.le, 1 << 20)
            except OSError:
                b = b""
            if not b:
                break
            partes = (resto + b).split(b"\0")
            resto = partes.pop()
            for x in partes:
                try:
                    self._chegou(json.loads(x))
                except Exception as e:           # um recado estranho não pode calar o navegador
                    self.erros.write(f"recado: {e!r}\n".encode())
        with self.tranca:
            self.morto = True
            espera, self.espera = self.espera, {}
        for cb in espera.values():
            cb(None, "o navegador fechou")

    def _chegou(self, m):
        if "id" in m:
            with self.tranca:
                cb = self.espera.pop(m["id"], None)
            if cb:
                cb(m.get("result"), m["error"].get("message", "?") if "error" in m else None)
        elif m.get("sessionId") in self.sessoes:
            self.sessoes[m["sessionId"]].evento(m["method"], m["params"])

    def pedir(self, metodo, params=None, sessao=None, cb=lambda r, e: None):
        """Manda o comando e não espera; CB(resultado, erro) vem depois."""
        with self.tranca:
            if self.morto:
                raise Travou("o navegador fechou")
            self.n += 1
            m = {"id": self.n, "method": metodo, "params": params or {}}
            if sessao:
                m["sessionId"] = sessao
            self.espera[self.n] = cb
            b, i = json.dumps(m).encode() + b"\0", 0
            try:
                while i < len(b):
                    i += os.write(self.escreve, b[i:i + 65536])
            except OSError:
                self.espera.pop(self.n, None)
                raise Travou("o navegador fechou") from None

    def cmd(self, metodo, params=None, sessao=None, prazo=30):
        pronto, caixa = threading.Event(), []

        def cb(r, e):
            caixa.append((r, e))
            pronto.set()
        self.pedir(metodo, params, sessao, cb)
        if not pronto.wait(prazo):
            raise Travou(f"o navegador não respondeu a {metodo}")
        r, e = caixa[0]
        if e:
            raise Travou(f"{metodo}: {e}")
        return r

    def aba(self, **k):
        alvo = self.cmd("Target.createTarget", {"url": "about:blank"})["targetId"]
        return Aba(self, alvo, self.cmd("Target.attachToTarget", {"targetId": alvo, "flatten": True})["sessionId"], **k)

    def fechar(self):
        try:
            self.cmd("Browser.close", prazo=5)
        except Travou:
            pass
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.p.pid, 9)
            except OSError:
                pass
            self.p.wait()
        for fd in (self.escreve, self.le):
            try:
                os.close(fd)
            except OSError:
                pass
        self.erros.close()
        shutil.rmtree(self.perfil, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.fechar()


class Aba:
    """Uma aba. QUER(pedido) diz se vale a pena trazer o corpo daquela resposta."""

    def __init__(self, nav, alvo, sessao, quer=lambda p: True, barrar=None, teto=30 << 20):
        self.nav, self.alvo, self.sessao, self.quer, self.barrar, self.teto = nav, alvo, sessao, quer, barrar, teto
        self.tranca = threading.RLock()
        self._zerar()
        nav.sessoes[sessao] = self
        self.cmd("Network.enable", {"maxTotalBufferSize": 400 << 20, "maxResourceBufferSize": 100 << 20, "maxPostDataSize": 1 << 20})
        for m, p in (("Page.enable", {}), ("Runtime.enable", {}), ("Network.setBypassServiceWorker", {"bypass": True}), ("Network.setUserAgentOverride", {
                "userAgent": nav.agente, "acceptLanguage": "pt-BR,pt;q=0.9,en;q=0.8"}), ("Browser.setDownloadBehavior", {"behavior": "deny"})):
            try:
                self.cmd(m, p)
            except Travou:
                pass
        if barrar:
            self.cmd("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})

    def _zerar(self):
        self.pedidos, self.feitos, self.ativos, self.falhas, self.console, self.sockets = {}, [], set(), [], [], []
        self.corpos, self.ultimo, self.carregou, self.navegou = 0, time.monotonic(), False, None

    def cmd(self, metodo, params=None, prazo=30):
        return self.nav.cmd(metodo, params, self.sessao, prazo)

    def evento(self, m, p):
        with self.tranca:
            f = getattr(self, "e_" + m.split(".")[1], None)
            if f:
                f(p)

    def e_requestPaused(self, p):
        fora = self.barrar(p["request"]["url"])
        self.nav.pedir("Fetch.failRequest" if fora else "Fetch.continueRequest",
                       {"requestId": p["requestId"], **({"errorReason": "BlockedByClient"} if fora else {})}, self.sessao)

    def e_requestWillBeSent(self, p):
        i, r, velho = p["requestId"], p["request"], self.pedidos.get(p["requestId"])
        if not r["url"].startswith("http"):
            return
        novo = Pedido(r["url"], r["method"], r.get("postData"), p.get("type", ""), p.get("documentURL", ""), r.get("headers", {}))
        if velho and "redirectResponse" in p:
            novo.de = velho.de + [velho.url]
        self.pedidos[i] = novo
        self.ultimo = time.monotonic()
        if novo.tipo not in DEMORADOS:
            self.ativos.add(i)

    def e_responseReceived(self, p):
        x, r = self.pedidos.get(p["requestId"]), p["response"]
        if x:
            x.status, x.mime, x.tipo = r["status"], r.get("mimeType", ""), p.get("type", x.tipo)
            x.cab = {k.lower(): v for k, v in r.get("headers", {}).items()}
            if x.tipo in DEMORADOS or "event-stream" in x.mime:
                self.ativos.discard(p["requestId"])
        self.ultimo = time.monotonic()

    def e_loadingFinished(self, p):
        i = p["requestId"]
        x = self.pedidos.get(i)
        self.ativos.discard(i)
        self.ultimo = time.monotonic()
        if not x or not x.status:
            return
        self.feitos.append(x)
        if x.metodo in ("OPTIONS", "HEAD") or p.get("encodedDataLength", 0) > self.teto or not self.quer(x):
            return
        self.corpos += 1

        def chegou(r, e):
            with self.tranca:
                self.corpos -= 1
                if r:
                    x.corpo = base64.b64decode(r["body"]) if r["base64Encoded"] else r["body"].encode("utf-8", "replace")
        try:
            self.nav.pedir("Network.getResponseBody", {"requestId": i}, self.sessao, chegou)
        except Travou:
            self.corpos -= 1

    def e_loadingFailed(self, p):
        x = self.pedidos.get(p["requestId"])
        self.ativos.discard(p["requestId"])
        self.ultimo = time.monotonic()
        if x and not p.get("canceled"):
            x.erro = p.get("blockedReason") or p.get("errorText", "?")
            self.falhas.append(x)

    def e_webSocketCreated(self, p):
        self.sockets.append(p["url"])

    def e_loadEventFired(self, p):
        self.carregou = True

    def e_frameNavigated(self, p):
        if "parentId" not in p["frame"]:
            self.navegou = p["frame"]["url"]

    def e_javascriptDialogOpening(self, p):
        self.nav.pedir("Page.handleJavaScriptDialog", {"accept": p.get("type") == "beforeunload"}, self.sessao)

    def e_exceptionThrown(self, p):
        d = p["exceptionDetails"]
        self.console.append((d.get("exception", {}).get("description") or d.get("text", "?")).split("\n")[0][:300])

    def tamanho(self, largura, altura, movel=False):
        self.cmd("Emulation.setDeviceMetricsOverride", {"width": largura, "height": altura, "deviceScaleFactor": 1, "mobile": movel})
        self.cmd("Emulation.setTouchEmulationEnabled", {"enabled": movel})

    def fazer(self, funcao, *args, prazo=30):
        """O resultado de uma função JavaScript chamada na página."""
        r = self.cmd("Runtime.evaluate", {"expression": f"({funcao})({', '.join(json.dumps(a) for a in args)})", "awaitPromise": True, "returnByValue": True}, prazo)
        if "exceptionDetails" in r:
            raise Travou(r["exceptionDetails"].get("exception", {}).get("description", "erro na página")[:300])
        return r["result"].get("value")

    def quieta(self, prazo, calma=0.6):
        """Espera a página parar de pedir coisas. Diz se parou."""
        fim = time.monotonic() + prazo
        while time.monotonic() < fim:
            with self.tranca:
                agora = time.monotonic()
                presos = [i for i in self.ativos if agora - self.pedidos[i].inicio < 12]
                if not presos and not self.corpos and agora - self.ultimo > calma:
                    return True
            time.sleep(0.05)
        return False

    def ir(self, url, prazo=45):
        """Abre o endereço. Devolve o motivo se não abriu."""
        with self.tranca:
            self._zerar()
        fim = time.monotonic() + prazo
        r = self.cmd("Page.navigate", {"url": url}, prazo)
        if r.get("errorText"):
            return r["errorText"]
        while not self.carregou and time.monotonic() < fim:
            time.sleep(0.05)
        self.quieta(max(3, fim - time.monotonic()))
        return None

    def ver(self):
        return self.fazer(VER)

    def rolar(self, telas=25):
        self.fazer(ROLAR, telas, prazo=60)
        self.quieta(10)

    def mexer(self, limite=30):
        n = self.fazer(CLICAR, limite, prazo=60)
        self.quieta(8)
        return n

    def foto(self):
        return base64.b64decode(self.cmd("Page.captureScreenshot", {"format": "png"}, 60)["data"])

    def fechar(self):
        self.nav.sessoes.pop(self.sessao, None)
        try:
            self.nav.cmd("Target.closeTarget", {"targetId": self.alvo}, prazo=10)
        except Travou:
            pass


# Quanto duas fotos diferem: cada uma vira uma miniatura e a conta é a média da diferença por ponto, de 0 (igual) a 1.
COMPARAR = """async (a, b) => {
  const pontos = async d => {
    const i = await createImageBitmap(await (await fetch('data:image/png;base64,' + d)).blob()), c = new OffscreenCanvas(64, 64), x = c.getContext('2d');
    x.drawImage(i, 0, 0, 64, 64); return x.getImageData(0, 0, 64, 64).data;
  };
  const p = await pontos(a), q = await pontos(b);
  let s = 0; for (let i = 0; i < p.length; i++) if (i % 4 < 3) s += Math.abs(p[i] - q[i]);
  return s / (64 * 64 * 3 * 255);
}"""


def diferenca(aba, a, b):
    return aba.fazer(COMPARAR, base64.b64encode(a).decode(), base64.b64encode(b).decode())


def mesmo_site(url, casas):
    return urlsplit(url).netloc in casas


BARREIRA = re.compile(rb"<title>\s*(Client Challenge|Just a moment|Checking your browser|Attention Required|DDoS-Guard|Pardon Our Interruption|Access Denied|Vercel Security Checkpoint|"
                      rb"Verify(ing)? you are human|Are you a robot|Robot Check|Security Check|Human Verification)|/_fs-ch-|/cdn-cgi/challenge-platform/h/|_Incapsula_Resource|captcha-delivery\.com|"
                      rb"awsWafCookieDomainList|px-captcha|sgcaptcha", re.I)


def barreira(corpo):
    """A página de espera de um serviço contra robôs, no lugar do site."""
    return len(corpo) < 60000 and bool(BARREIRA.search(corpo))
