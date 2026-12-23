#!/usr/bin/env python3
"""imhex: o editor hexadecimal ImHex no navegador do celular.

  imhex ARQUIVO     abre o arquivo (o endereço aparece no terminal)
  imhex campos ARQ  escreve os campos do arquivo aqui mesmo, sem abrir o editor
  imhex             abre vazio
  imhex parar       desliga

É a versão web do próprio ImHex, servida só dentro deste aparelho. O botão
"Salvar na mesa" grava o que você mudou por cima do arquivo e guarda o
original em ARQUIVO.original.
"""
import http.server
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(AQUI, "web")
PADROES = os.path.join(AQUI, "padroes")
ESTADO = os.path.join(os.environ.get("TMPDIR") or "/tmp", f"imhex-{os.getuid()}.json")
PORTA = int(os.environ.get("IMHEX_PORTA") or 6082)
TETO = 1 << 30  # o navegador não guarda mais que isso na memória

# Entra depois do wasm-config.js: põe no disco de mentira do ImHex o que os
# padrões incluem, espera a janela ficar pronta e entrega o arquivo e o padrão
# como se tivessem sido arrastados para ela. (O argumento --open não segura o
# arquivo aberto na versão web, e a busca automática de padrões a derruba.)
EXTRA = """
;(() => {
  const mesa = %s;
  if (!localStorage.getItem("config"))
    localStorage.setItem("config", JSON.stringify({"hex.builtin.setting.interface": {"hex.builtin.setting.interface.language": "pt-BR"}}));
  const pega = async nome => new Uint8Array(await (await fetch(nome)).arrayBuffer());
  Module.preRun.push(() => {
    addRunDependency("mesa");
    pega("padroes").then(b => {
      let p = 4 + new DataView(b.buffer).getUint32(0, true);
      for (const [nome, tam] of JSON.parse(new TextDecoder().decode(b.subarray(4, p)))) {
        const caminho = "/usr/share/imhex/" + nome;
        FS.mkdirTree(caminho.slice(0, caminho.lastIndexOf("/")));
        FS.writeFile(caminho, b.subarray(p, p + tam));
        p += tam;
      }
    }).catch(e => console.error("padroes", e)).finally(() => removeRunDependency("mesa"));
  });
  const espera = ms => new Promise(r => setTimeout(r, ms));
  const solta = (nome, bytes) => {
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], nome));
    Module.canvas.dispatchEvent(new DragEvent("drop", {dataTransfer: dt, bubbles: true, cancelable: true}));
  };
  if (!mesa.nome) return;
  (async () => {
    const bytes = await pega("arquivo");
    while (!(typeof GLFW !== "undefined" && GLFW.active && GLFW.active.dropFunc)) await espera(100);
    await espera(800);
    solta(mesa.nome, bytes);
    if (mesa.padrao) {
      await espera(1500);
      solta(mesa.padrao, await pega("padrao"));
      await espera(1500);
      // Aplica o padrão: F5, que só vale com o editor de padrões (a metade direita da janela) em foco.
      const c = Module.canvas.getBoundingClientRect();
      const onde = {clientX: c.left + c.width * 0.8, clientY: c.top + c.height * 0.4, bubbles: true};
      for (const t of ["mousemove", "mousedown", "mouseup"]) {
        Module.canvas.dispatchEvent(new MouseEvent(t, onde));
        await espera(150);
      }
      for (const t of ["keydown", "keyup"]) {
        window.dispatchEvent(new KeyboardEvent(t, {key: "F5", code: "F5", keyCode: 116, bubbles: true}));
        await espera(150);
      }
    }
    document.body.append(b);
  })().catch(e => alert("Não abri o arquivo: " + e));
  const b = document.createElement("button");
  b.textContent = "Salvar na mesa";
  b.style.cssText = "position:fixed;right:8px;bottom:36px;z-index:9;padding:10px 14px;border:0;border-radius:8px;" +
    "background:#8b1e1e;color:#fff;font:14px sans-serif;opacity:.85";
  b.onclick = async () => {
    // O ImHex grava na memória da página com Ctrl+S; aqui vai para o aparelho.
    const r = await fetch("arquivo", {method: "PUT", body: FS.readFile("/.glfw_dropped_files/" + mesa.nome)});
    b.textContent = r.ok ? "Salvo" : "Não salvou";
    setTimeout(() => (b.textContent = "Salvar na mesa"), 2000);
  };
})();
"""


def bytes_do_magic(texto):
    """'[ 89 50 ?? 0? ] ou [ "DMA\\x00" ]' em [(valor, máscara)], ou None."""
    saida = []
    for t in re.findall(r'"(?:\\.|[^"\\])*"|[0-9A-Fa-f?]{2}|\S+', texto):
        if t[0] == '"':
            saida += [(b, 0xFF) for b in t[1:-1].encode("latin-1", "replace").decode("unicode_escape").encode("latin-1", "replace")]
        elif re.fullmatch(r"(0x)?[0-9A-Fa-f?]{2}", t):
            t = t[-2:]
            saida.append((int(t.replace("?", "0"), 16), int("".join("0" if c == "?" else "F" for c in t), 16)))
        else:
            return None
    return saida


# Padrões da biblioteca que não dizem por quais bytes o arquivo deles começa.
SEM_MARCA = {"n64.hexpat": b"\x80\x37\x12\x40", "spirv.hexpat": b"\x03\x02\x23\x07", "valve_vpk.hexpat": b"\x34\x12\xaa\x55", "vgm.hexpat": b"Vgm ",
             "chd.hexpat": b"MComprHD", "nsf.hexpat": b"NESM\x1a", "nsfe.hexpat": b"NSFE", "mo.hexpat": b"\xde\x12\x04\x95", "vhdx.hexpat": b"vhdxfile"}
# O nome que o comando "file" dá e o que os padrões usam.
TIPOS = {"application/x-pie-executable": "application/x-executable", "application/java-archive": "application/zip",
         "application/vnd.android.package-archive": "application/zip"}


def achar_padrao(arquivo):
    """O .hexpat que descreve o arquivo: pelos bytes do '#pragma magic' ou pelo tipo do '#pragma MIME'."""
    tam, melhor = os.path.getsize(arquivo), (0, None)
    r = subprocess.run(["file", "-b", "--mime-type", arquivo], capture_output=True, text=True) if shutil.which("file") else None
    tipo = r.stdout.strip() if r else ""
    tipo = TIPOS.get(tipo, tipo)
    with open(arquivo, "rb") as f:
        comeco = f.read(8)
        for nome, marca in SEM_MARCA.items():
            if comeco.startswith(marca) and os.path.exists(os.path.join(PADROES, "patterns", nome)):
                return nome
        for nome in sorted(os.listdir(os.path.join(PADROES, "patterns"))):
            if not nome.endswith(".hexpat"):
                continue
            with open(os.path.join(PADROES, "patterns", nome), encoding="utf-8", errors="replace") as g:
                texto = g.read()
            for m in re.finditer(r"^\s*#pragma\s+magic\s*\[(.*?)\]\s*(?:@\s*(-?\w+))?", texto, re.M):
                marca = bytes_do_magic(m[1])
                try:
                    pos = int(m[2] or "0", 0)
                except ValueError:
                    continue
                if not marca or (pos := pos + tam if pos < 0 else pos) < 0:
                    continue
                f.seek(pos)
                lido = f.read(len(marca))
                peso = sum(mascara == 0xFF for _, mascara in marca)
                if len(lido) == len(marca) and all(b & k == v & k for b, (v, k) in zip(lido, marca)) and peso > melhor[0]:
                    melhor = (peso, nome)
            if tipo not in ("", "text/plain", "application/octet-stream") and melhor[0] < 3:
                if re.search(rf"^\s*#pragma\s+MIME\s+{re.escape(tipo)}\s*$", texto, re.M):
                    melhor = (3, nome)
    return melhor[1]


def pacote_de_padroes():
    """O que os padrões incluem, num pacote só: [tamanho][lista em JSON][arquivos]."""
    lista, corpos = [], []
    for raiz, _, arqs in os.walk(os.path.join(PADROES, "includes")):
        for a in sorted(arqs):
            p = os.path.join(raiz, a)
            with open(p, "rb") as f:
                corpos.append(f.read())
            lista.append([os.path.relpath(p, PADROES), len(corpos[-1])])
    cab = json.dumps(lista).encode()
    return len(cab).to_bytes(4, "little") + cab + b"".join(corpos)


def servir(arquivo, chave):
    raiz, padroes = f"/{chave}/", pacote_de_padroes()
    padrao = achar_padrao(arquivo) if arquivo else None
    extra = (EXTRA % json.dumps({"nome": os.path.basename(arquivo) if arquivo else "", "padrao": padrao or ""})).encode()

    class Pedido(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=WEB)

        def log_message(self, *a):
            pass

        def end_headers(self):
            # O ImHex usa threads: o navegador só as libera com estes dois.
            self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def corpo(self, dados, tipo="application/octet-stream"):
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def caminho(self):
            """O caminho sem a chave, que só quem viu o terminal conhece."""
            p = urllib.parse.urlsplit(self.path).path
            if p.startswith(raiz):
                return p[len(raiz):]
            self.send_error(404)

        def do_GET(self):
            p = self.caminho()
            if p is None:
                return
            if p == "arquivo" and arquivo:
                with open(arquivo, "rb") as f:
                    return self.corpo(f.read())
            if p == "padroes":
                return self.corpo(padroes)
            if p == "padrao" and padrao:
                with open(os.path.join(PADROES, "patterns", padrao), "rb") as f:
                    return self.corpo(f.read())
            if p == "wasm-config.js":
                with open(os.path.join(WEB, p), "rb") as f:
                    return self.corpo(f.read() + extra, "text/javascript")
            self.path = "/" + p
            super().do_GET()

        def do_PUT(self):
            if self.caminho() != "arquivo" or not arquivo:
                return
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{PORTA}") or n > TETO:
                return self.send_error(403)
            novo = arquivo + ".novo"
            with open(novo, "wb") as f:
                while n and (b := self.rfile.read(min(n, 1 << 20))):
                    f.write(b)
                    n -= len(b)
            if n:
                os.unlink(novo)
                return self.send_error(400)
            os.chmod(novo, os.stat(arquivo).st_mode & 0o777)
            if not os.path.exists(arquivo + ".original"):
                os.rename(arquivo, arquivo + ".original")
            os.replace(novo, arquivo)
            self.corpo(b"ok")

    http.server.ThreadingHTTPServer(("127.0.0.1", PORTA), Pedido).serve_forever()


def parar():
    try:
        with open(ESTADO) as f:
            pid = json.load(f)["pid"]
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"imhex.py" in f.read():
                os.kill(pid, signal.SIGTERM)
        os.unlink(ESTADO)
        return True
    except (OSError, ValueError, KeyError):
        return False


def campos(arquivo):
    """Os campos do arquivo em JSON, pelo padrão que combina com ele."""
    if not os.path.isfile(arquivo):
        sys.exit(f"imhex: {arquivo} não existe")
    padrao = achar_padrao(arquivo)
    if not padrao:
        sys.exit("imhex: nenhum padrão combina com este arquivo")
    print(f"# padrão {padrao}", flush=True)
    return subprocess.run(["plcli", "format", "-i", arquivo, "-p", os.path.join(PADROES, "patterns", padrao), "-I", os.path.join(PADROES, "includes")],
                          stdin=subprocess.DEVNULL).returncode


def main():
    a = sys.argv[1:]
    if a[:1] == ["campos"] and len(a) == 2:
        return campos(a[1])
    if a[:1] == ["--servir"]:
        return servir(a[2] if len(a) > 2 else "", a[1])
    if a and a[0] in ("-h", "--help", "ajuda"):
        print(__doc__.strip())
        return 0
    if a == ["parar"]:
        print("desligado" if parar() else "não estava ligado")
        return 0
    arquivo = os.path.abspath(a[0]) if a else ""
    if arquivo and not os.path.isfile(arquivo):
        sys.exit(f"imhex: {arquivo} não existe")
    if arquivo and os.path.getsize(arquivo) > TETO:
        sys.exit("imhex: o navegador não aguenta arquivos de mais de 1 GB")
    parar()
    chave = secrets.token_urlsafe(16)
    p = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "--servir", chave, *([arquivo] if arquivo else [])],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    url = f"http://127.0.0.1:{PORTA}/{chave}/index.html"
    for _ in range(100):
        if p.poll() is not None:
            sys.exit("imhex: não liguei o servidor: " + (p.stderr.read().decode(errors="replace").strip().splitlines() or ["?"])[-1])
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=2).close()
            break
        except OSError:
            time.sleep(0.1)
    with open(ESTADO, "w") as f:
        json.dump({"pid": p.pid, "url": url}, f)
    print(f"Abra no navegador do celular:\n{url}\n(imhex parar desliga)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
