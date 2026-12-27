"""O instalador do motor da Unreal (portes/unreal_motor.py), com um motor de mentira: python3 -I unreal_motor.py"""

import hashlib
import http.server
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile

AQUI = os.path.dirname(os.path.realpath(__file__))
PROGRAMA = os.path.join(AQUI, "../rootfs/portes/unreal_motor.py")
UAT = """#!/bin/sh
echo "$@" >"$PEDIDO"
for a in "$@"; do case $a in -archivedirectory=*) d=${a#*=};; -platform=*) p=${a#*=};; -project=*) j=${a#*=};; esac; done
grep -q ERRO "$j" && { echo "Error: projeto com defeito"; exit 6; }
mkdir -p "$d/$p" && { [ -f "$MODELO_APK" ] && cp "$MODELO_APK" "$d/$p/Jogo-arm64.apk" || echo x >"$d/$p/Jogo-arm64.apk"; } && echo x >"$d/$p/AFS_Jogo-arm64.apk"
"""
ELF_PC = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + b"\x3e\0" + b"\0" * 44


def arquivos(v=(5, 6)):
    e = "Engine/"
    return {e + "Build/Build.version": (json.dumps({"MajorVersion": v[0], "MinorVersion": v[1], "PatchVersion": 1}), 0o644), e + "Build/InstalledBuild.txt": ("", 0o644),
            e + "Build/BatchFiles/RunUAT.sh": (UAT, 0o755), e + "Binaries/Linux/UnrealEditor": (ELF_PC, 0o755), e + "Binaries/Linux/libUnreal.so": (ELF_PC, 0o755),
            e + "Binaries/Linux/UnrealEditor.debug": ("simbolos", 0o644), "Templates/T/T.uproject": ("{}", 0o644),
            e + "Config/BaseEngine.ini": ('+InstalledPlatformConfigurations=(PlatformName="Android",Configuration="Shipping")\n(PlatformName="Linux")\n', 0o644)}


def zipar(dest, conteudo, raiz="Linux_Unreal/", atalhos=()):
    with zipfile.ZipFile(dest, "w") as z:
        for n, (b, modo) in conteudo.items():
            i = zipfile.ZipInfo(raiz + n)
            i.external_attr = (stat.S_IFREG | modo) << 16
            z.writestr(i, b)
        for n, alvo in atalhos:
            i = zipfile.ZipInfo(raiz + n)
            i.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(i, alvo)


def main():
    t = tempfile.mkdtemp(prefix="unreal-motor-", dir="/tmp")  # o usuário da Unreal precisa chegar aqui
    os.chmod(t, 0o755)
    casa, sdk = os.path.join(t, "motor"), os.path.join(t, "sdk")
    amb = {**os.environ, "MOTOR_UNREAL": casa, "ANDROID_HOME": sdk, "PEDIDO": os.path.join(t, "pedido")}
    open(amb["PEDIDO"], "w").close()
    os.chmod(amb["PEDIDO"], 0o666)
    os.makedirs(os.path.join(sdk, "ndk/25.1.8937393"))
    open(os.path.join(sdk, "ndk/25.1.8937393/source.properties"), "w").close()
    certos = 0

    def rodar(*a, rc=0, diz=""):
        r = subprocess.run([sys.executable, "-I", PROGRAMA, *a], env=amb, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        assert r.returncode == rc and diz in r.stdout + r.stderr, f"{a}: saiu com {r.returncode}\n{r.stdout}{r.stderr}"
        return r.stdout

    def esta(n):
        return os.path.lexists(os.path.join(casa, n))

    def projeto(nome, versao, **extra):
        os.makedirs(os.path.join(t, nome, "Content"))
        os.makedirs(os.path.join(t, nome, "Saved"))
        with open(os.path.join(t, nome, "Jogo.uproject"), "w") as f:
            json.dump({"EngineAssociation": versao, **extra}, f)
        return os.path.join(t, nome, "Jogo.uproject")

    try:
        rodar("estado", rc=1, diz="ainda não está")
        rodar("compilar", projeto("cedo", "5.6"), rc=1, diz="ainda não está instalado")
        zipar(os.path.join(t, "outro.zip"), {"a.txt": ("a", 0o644)})
        rodar("instalar", os.path.join(t, "outro.zip"), rc=1, diz="não é o motor")
        zipar(os.path.join(t, "win.zip"), {k: v for k, v in arquivos().items() if "/Linux/" not in k})
        rodar("instalar", os.path.join(t, "win.zip"), rc=1, diz="para Linux")
        certos += 4

        zipar(os.path.join(t, "fuga.zip"), {**arquivos(), "../../fora.txt": ("x", 0o644)})
        rodar("instalar", os.path.join(t, "fuga.zip"), rc=1, diz="caminho estranho")
        assert not os.path.exists(os.path.join(t, "fora.txt")) and not os.path.exists(os.path.join(os.path.dirname(t), "fora.txt"))
        assert "pela metade" in rodar("estado")
        certos += 1

        # Por cima do que parou: termina, sem símbolos nem exemplos, com atalhos só para dentro.
        zipar(os.path.join(t, "motor.zip"), arquivos(), atalhos=[("Engine/Binaries/Linux/atalho", "UnrealEditor"), ("Engine/fora", "/etc/passwd"), ("Engine/fora2", "../../../etc")])
        rodar("instalar", os.path.join(t, "motor.zip"), diz="Android: pronto")
        assert esta("Engine/Binaries/Linux/atalho") and not esta("Engine/fora") and not esta("Engine/fora2")
        assert not esta("Engine/Binaries/Linux/UnrealEditor.debug") and not esta("Templates")
        assert os.access(os.path.join(casa, "Engine/Build/BatchFiles/RunUAT.sh"), os.X_OK)
        certos += 1

        p = projeto("jogo", "5.4")
        s = rodar("compilar", p, "--saida", os.path.join(t, "s1"), diz="aberto na 5.6")
        assert "Jogo-arm64.apk" in s and "AFS_" not in s
        with open(amb["PEDIDO"]) as f:
            pedido = f.read()
        for x in ("BuildCookRun", "-platform=Android", "-cookflavor=ASTC", "-installed", "-noP4", "-clientconfig=Shipping", "-package"):
            assert x in pedido, x
        with open(p) as f:
            assert json.load(f)["EngineAssociation"] == "5.4", "mexeu no projeto original"
        assert sorted(os.listdir(os.path.dirname(p))) == ["Content", "Jogo.uproject", "Saved"] and not os.path.exists(os.path.join(t, "s1/.obra"))
        certos += 1
        rodar("compilar", os.path.dirname(p), "--para", "linux", "--saida", os.path.join(t, "s2"), diz="pronto")
        rodar("compilar", p, "--para", "linux-arm64", rc=1, diz="não veio com LinuxArm64")
        rodar("compilar", projeto("novo", "5.7"), rc=1, diz="mais velho não abre")
        rodar("compilar", projeto("ruim", "5.6", Nome="ERRO"), rc=1, diz="saiu com 6")
        certos += 4

        # O motor da mesa, do projeto ao arquivo pronto.
        os.makedirs(os.path.join(t, "bin"))
        with open(os.path.join(t, "bin/unreal-motor"), "w") as f:
            f.write(f'#!/bin/sh\nexec {sys.executable} -I {PROGRAMA} "$@"\n')
        os.chmod(f.name, 0o755)
        amb["PATH"] = os.path.dirname(f.name) + ":" + os.environ["PATH"]
        for para, fim in (*([("apk", "jogo.apk")] if os.path.isfile(amb.get("MODELO_APK", "")) else ()), ("linux", "jogo-linux.zip")):
            s = os.path.join(t, "mesa-" + para)
            r = subprocess.run([sys.executable, "-I", os.path.join(AQUI, "../rootfs/motor.py"), os.path.dirname(p), "--para", para, "--saida", s], env={**amb, "MOTOR_SEM_ENV": "1"},
                               capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
            assert os.path.isfile(os.path.join(s, "pronto", fim)) and "falhou" not in r.stdout, r.stdout + r.stderr
            certos += 1

        # Uma pasta já aberta entra por atalho.
        casa2 = os.path.join(t, "motor2")
        amb["MOTOR_UNREAL"] = casa2
        rodar("instalar", casa, diz="5.6.1")
        assert os.path.islink(casa2)
        rodar("compilar", p, "--saida", os.path.join(t, "jogo/dentro"), diz="Jogo-arm64.apk")  # a saída dentro do projeto não entra na cópia
        certos += 1

        certos += imagem(t)
        certos += box64(t)
    finally:
        shutil.rmtree(t, ignore_errors=True)
    print(f"{certos} certos")


def modulo(casa):
    os.environ["MOTOR_UNREAL"] = casa
    spec = importlib.util.spec_from_file_location("unreal_motor", PROGRAMA)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def imagem(t):
    """A imagem oficial em camadas, servida daqui: queda no meio, retomada, conferência e arquivos apagados por uma camada de cima."""
    def camada(itens):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as z:
            for n, (c, modo) in itens.items():
                i = tarfile.TarInfo(n)
                c = c.encode() if isinstance(c, str) else c
                i.size, i.mode = len(c), modo
                z.addfile(i, io.BytesIO(c))
        return b.getvalue()
    base = "home/ue4/UnrealEngine/"
    camadas = [camada({**{base + n: x for n, x in arquivos((5, 7)).items()}, base + "Engine/velho.txt": ("v", 0o644), "etc/passwd": ("x", 0o644)}),
               camada({base + "Engine/.wh.velho.txt": ("", 0o644), base + "Engine/novo.txt": ("n" * 5000, 0o644)})]
    somas = ["sha256:" + hashlib.sha256(c).hexdigest() for c in camadas]
    quedas = []

    class Servidor(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            c, cod = b"", 200
            if self.path.startswith("/token"):
                c = b'{"token": "f"}' if self.headers["Authorization"].startswith("Basic ") else b"{}"
            elif "/tags/" in self.path:
                c = json.dumps({"tags": ["dev-slim-5.6", "dev-slim-5.7.1", "dev-5.7.1", "runtime"]}).encode()
            elif "/manifests/" in self.path:
                assert self.path.endswith("dev-slim-5.7.1")
                c = json.dumps({"layers": [{"digest": s, "size": len(x)} for s, x in zip(somas, camadas)]}).encode()
            else:
                c = camadas[somas.index(self.path.rsplit("/", 1)[-1])]
                if r := self.headers.get("Range"):
                    c, cod = c[int(r[6:-1]):], 206
                elif not quedas:
                    quedas.append(1)
                    c = c[:len(c) // 2]
            self.send_response(cod)
            self.send_header("Content-Length", str(len(c)))
            self.end_headers()
            self.wfile.write(c)

        def log_message(self, *_):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    m = modulo(os.path.join(t, "motor3"))
    pede = m.pede
    m.pede = lambda u, cab, **k: pede(u.replace("https://ghcr.io", f"http://127.0.0.1:{s.server_port}"), cab, **k)
    m.credencial, m.android, m.dono = lambda: "x", lambda: 0, lambda _: None
    assert m.baixar() in (0, None)
    s.shutdown()
    assert quedas and m.versao() == (5, 7, 1) and m.pronto()
    assert not os.path.exists(os.path.join(m.CASA, "Engine/velho.txt")) and os.path.getsize(os.path.join(m.CASA, "Engine/novo.txt")) == 5000
    assert not os.path.exists(m.CASA + ".baixando")
    return 1


def box64(t):
    """No aparelho, os programas de PC passam pelo Box64 e as bibliotecas ficam como estão; repetir não muda nada."""
    m = modulo(os.path.join(t, "motor4"))
    d = os.path.join(m.CASA, "bin")
    os.makedirs(d)
    for n in ("prog", "lib.so", "lib.so.6"):
        with open(os.path.join(d, n), "wb") as f:
            f.write(ELF_PC)
        os.chmod(os.path.join(d, n), 0o755)
    with open(os.path.join(t, "box64"), "w") as f:
        f.write('#!/bin/sh\necho "box64 $@"\n')
    os.chmod(os.path.join(t, "box64"), 0o755)
    os.environ["PATH"] = t + ":" + os.environ["PATH"]
    assert m.envolver(m.CASA) == 1 and m.envolver(m.CASA) == 0
    r = subprocess.run([os.path.join(d, "prog"), "a b"], capture_output=True, text=True).stdout
    assert r.startswith("box64 ") and r.endswith("prog.x86_64 a b\n"), r
    assert sorted(os.listdir(d)) == ["lib.so", "lib.so.6", "prog", "prog.x86_64"]
    return 1


if __name__ == "__main__":
    main()
