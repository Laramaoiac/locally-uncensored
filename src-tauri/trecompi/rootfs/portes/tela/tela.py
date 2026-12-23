#!/usr/bin/env python3
"""tela: abre um programa com janelas no navegador do celular.

  tela PROGRAMA [ARGUMENTOS]   abre o programa (fechar a janela ou Ctrl+C encerra)
  tela                         só liga a tela, com um terminal dentro
  tela parar                   desliga
  tela estado                  mostra o endereço, se estiver ligada
  tela --tamanho 1280x720 …    tamanho da tela (padrão: o navegador decide)

Um servidor de vídeo (Xvnc) desenha as janelas e o noVNC as mostra em
http://127.0.0.1:6080, só dentro deste aparelho e com senha. O OpenGL roda no
processador: serve para ferramentas e jogos 2D, não para jogos 3D pesados.
"""
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time

PASTA = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"tela-{os.getuid()}")
ESTADO = os.path.join(PASTA, "estado.json")
WEB = next((d for d in ("/usr/share/novnc", "/opt/bench/novnc") if os.path.isfile(d + "/vnc.html")), None)
PRECISA = {"Xvnc": "Xvnc", "websockify": "websockify", "openbox": "openbox"}


def vivo(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def responde(porta):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", porta)) == 0


def livre(primeira):
    for porta in range(primeira, primeira + 40):
        if not responde(porta):
            return porta
    sys.exit("tela: nenhuma porta livre")


def ligada():
    try:
        with open(ESTADO) as f:
            e = json.load(f)
    except (OSError, ValueError):
        return None
    return e if all(vivo(p) for p in e["pids"][:2]) and responde(e["porta"]) else None


def solta(args, log, env=None):
    """Um programa que continua depois que este termina."""
    with open(os.path.join(PASTA, log), "ab") as f:
        return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=f, stderr=f, env=env, start_new_session=True).pid


def espera(teste, oque, log):
    for _ in range(100):
        if teste():
            return
        time.sleep(0.1)
    try:
        with open(os.path.join(PASTA, log), errors="replace") as f:
            fim = f.read()[-800:]
    except OSError:
        fim = ""
    sys.exit(f"tela: {oque} não abriu\n{fim}")


def ligar(tamanho):
    falta = [n for n, c in PRECISA.items() if not shutil.which(c)]
    if falta or not WEB:
        sys.exit(f"tela: falta {', '.join(falta) or 'o noVNC'} (Linux → Baixar complementos)")
    os.makedirs(PASTA, mode=0o700, exist_ok=True)
    num = next(n for n in range(7, 60) if not os.path.exists(f"/tmp/.X{n}-lock") and not responde(5900 + n))
    vnc, porta = 5900 + num, livre(6080)
    senha = secrets.token_urlsafe(6)[:8]
    arq = os.path.join(PASTA, "senha")
    with open(os.open(arq, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(subprocess.run(["vncpasswd", "-f"], input=senha.encode() + b"\n", stdout=subprocess.PIPE, check=True).stdout)
    os.makedirs("/tmp/.X11-unix", mode=0o1777, exist_ok=True)
    pids = [solta(["Xvnc", f":{num}", "-rfbport", str(vnc), "-interface", "127.0.0.1", "-localhost=1",
                   "-SecurityTypes", "VncAuth", "-PasswordFile", arq, "-geometry", tamanho or "1280x720", "-depth", "24",
                   "-AlwaysShared=1", "-nolisten", "tcp", "-extension", "MIT-SHM", "-desktop", "Trecompi"], "xvnc.log")]
    espera(lambda: responde(vnc), "o servidor de vídeo", "xvnc.log")
    pids.append(solta(["websockify", "--web", WEB, f"127.0.0.1:{porta}", f"127.0.0.1:{vnc}"], "novnc.log"))
    espera(lambda: responde(porta), "o noVNC", "novnc.log")
    rc = os.path.join(os.path.dirname(os.path.abspath(__file__)), "openbox.xml")
    pids.append(solta(["openbox", *(["--config-file", rc] if os.path.isfile(rc) else [])], "openbox.log", ambiente(num)))
    e = {"pids": pids, "porta": porta, "tela": num,
         "url": f"http://127.0.0.1:{porta}/vnc.html#autoconnect=1&resize={'scale' if tamanho else 'remote'}&password={senha}"}
    with open(os.open(ESTADO, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(e, f)
    return e


def ambiente(num):
    env = dict(os.environ, DISPLAY=f":{num}", LIBGL_ALWAYS_SOFTWARE="1", QT_X11_NO_MITSHM="1", _X11_NO_MITSHM="1",
               QT_QPA_PLATFORM="xcb", GDK_BACKEND="x11", SDL_VIDEODRIVER="x11", SDL_VIDEO_DRIVER="x11", NO_AT_BRIDGE="1",
               MOZ_FORCE_DISABLE_E10S="1")
    env.pop("WAYLAND_DISPLAY", None)
    # Sem isto o Qt recusa abrir a janela de quem roda como root.
    env.setdefault("XDG_RUNTIME_DIR", PASTA)
    return env


def parar():
    e = ligada()
    for p in reversed(e["pids"] if e else []):
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    shutil.rmtree(PASTA, ignore_errors=True)
    print("tela desligada" if e else "a tela já estava desligada")


def main():
    args = sys.argv[1:]
    if args[:1] in (["-h"], ["--help"], ["ajuda"]):
        print(__doc__.strip())
        return 0
    if args == ["parar"]:
        parar()
        return 0
    if args == ["estado"]:
        e = ligada()
        print(e["url"] if e else "desligada")
        return 0 if e else 1
    tamanho = None
    if args[:1] == ["--tamanho"]:
        if len(args) < 2 or not all(n.isdigit() for n in args[1].split("x")) or args[1].count("x") != 1:
            sys.exit("tela: --tamanho LARGURAxALTURA")
        tamanho, args = args[1], args[2:]
    programa = args or ["xterm", "-fa", "Monospace", "-fs", "12"]
    if not shutil.which(programa[0]):
        sys.exit(f"tela: {programa[0]} não existe")
    e = ligada() or ligar(tamanho)
    print(f"Abra no navegador deste aparelho:\n\n  {e['url']}\n", flush=True)
    try:
        return subprocess.call(programa, env=ambiente(e["tela"]))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
