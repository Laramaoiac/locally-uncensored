"""Abre no navegador um filme do Director/Shockwave (DirPlayer) ou um jogo NScripter (OnscripterYuri).

uso: dirplayer FILME.dcr|PASTA [PORTA]
     onscripter PASTA [PORTA]
"""

import http.server
import os
import sys

AQUI = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.environ.get("MOTOR", "/opt/bench/motor"))


def main(a):
    if not a or a[0] in ("-h", "--help") or not os.path.exists(a[0]):
        print(__doc__.strip())
        return 0 if a[:1] in ([], ["-h"], ["--help"]) else 2
    import jogos
    jogos.DIRPLAYER = jogos.ONSCRIPTER = AQUI
    j = jogos.achar_jogo(os.path.abspath(a[0]), None)
    if not j or j.motor not in ("director", "onscripter"):
        print("dirplayer: não achei um filme do Director nem um jogo NScripter aí", file=sys.stderr)
        return 1
    lista = jogos.arquivos_web(j)[0]

    class Pedido(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            nome = self.translate_path(self.path)[len(os.getcwd()):].strip("/") or ("index.html" if j.motor == "director" else j.inicio)
            dado = lista.get(nome) or lista.get(next((n for n in lista if n.lower() == nome.lower()), None))
            if dado is None:
                return self.send_error(404)
            if isinstance(dado, str):
                with open(dado, "rb") as f:
                    dado = f.read()
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(nome))
            self.send_header("Content-Length", str(len(dado)))
            self.end_headers()
            self.wfile.write(dado)
    porta = int(a[1]) if len(a) > 1 else 8000
    print(f"abra http://localhost:{porta}/ (Ctrl+C para)", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", porta), Pedido).serve_forever()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
