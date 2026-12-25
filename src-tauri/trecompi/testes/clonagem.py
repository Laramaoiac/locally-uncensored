#!/usr/bin/env python3
"""Testes do clonar (rootfs/portes/clonar) e do que o motor faz com a cópia, com o site inventado de site_falso.py: nada sai da máquina.

uso: python3 -I clonagem.py      (o rodar.py também roda isto, com o filtro "clonar")"""
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

AQUI = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, AQUI)
import site_falso  # noqa: E402

MOTOR = os.path.join(os.path.dirname(AQUI), "rootfs", "motor.py")
PECA = "/opt/bench/clonar"  # onde a bancada o instala, com o navegador ao lado
CASA = {**{k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}, "CLONAR_NAVEGADOR_OPCOES": ""}


if shutil.which("clonar") and os.path.isdir(PECA):
    CASA["CLONAR_PASTA"] = PECA


def comando():
    achado = shutil.which("clonar")
    return [achado] if achado else [sys.executable, "-I", os.path.join(os.path.dirname(AQUI), "rootfs", "portes", "clonar", "clonar.py")]


def roda(argv, prazo=300, **amb):
    r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env={**CASA, **amb}, timeout=prazo)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def exige(certo, visto):
    if not certo:
        raise AssertionError(str(visto)[-1500:])


def tem_navegador(_):
    rc, t = roda([*comando(), "--provar"])
    exige(rc == 0, t)


def site_inteiro(pasta):
    """O site inventado: a cópia tem de abrir igual e os mecanismos dela têm de funcionar com a internet fechada."""
    a, _, pedidos, parar = site_falso.servidor()
    try:
        rc, t = roda([*comando(), a, "--saida", pasta])
    finally:
        parar()
    exige(rc == 0, t)
    with open(os.path.join(pasta, "clone.json")) as f:
        r = json.load(f)
    exige(r["programa"] and len(r["provadas"]) >= 5 and all(x["texto"] > 0.99 for x in r["provadas"]), r)
    exige(not [p for p in pedidos if "sair" in p[2] or "privado" in p[2]], "leu o que não devia")
    rc, t = roda([sys.executable, os.path.join(AQUI, "clone_vivo.py"), os.path.join(pasta, "www")])
    exige(rc == 0 and t.count("certo ") >= 24, t)


def so_pela_rede(pasta):
    """Sem navegador, as páginas que não dependem dele vêm do mesmo jeito."""
    a, _, _, parar = site_falso.servidor()
    try:
        rc, t = roda([*comando(), a, "--saida", pasta, "--navegador", "0"])
    finally:
        parar()
    exige(rc in (0, 3), t)
    with open(os.path.join(pasta, "clone.json")) as f:
        r = json.load(f)
    exige(r["paginas"] > 20 and not r["programa"], r)


def programa(pasta, *linhas):
    """PASTA na frente do PATH, com um "clonar" que é este script."""
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, "clonar"), "w") as f:
        f.write("\n".join(("#!/bin/sh", *linhas)) + "\n")
    os.chmod(f.name, 0o755)
    return pasta + os.pathsep + os.environ["PATH"]


def motor(casa, alvo, nome, caminho, *mais, espera="automatico"):
    """(relatório, pasta) do motor em ALVO. CAMINHO é o PATH, com o clonar que ele deve achar."""
    saida = os.path.join(casa, nome)
    rc, t = roda([sys.executable, "-I", MOTOR, alvo, *mais, "--saida", saida], PATH=caminho, HOME=casa, MOTOR_CEREBRO=os.path.join(casa, nome + "-memoria"), MOTOR_CHAVE=os.path.join(casa, "chave.json"),
                 MOTOR_SEM_ENV="1")
    exige(rc == 0 and not os.path.exists(os.path.join(saida, "logs", "motor-erro.log")), t)
    with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
        r = json.load(f)
    exige(r["resultado"] == espera, t)
    return r, saida


def prontos(r, saida):
    return {p["tipo"]: zipfile.ZipFile(os.path.join(saida, p["caminho"])) for p in r["pronto"]}


def motor_no_site(pasta):
    """Do endereço aos produtos: o APK com a cópia, o que abre o site ao vivo, a página e o pacote para Linux, que tem de responder como o site."""
    caminho = os.environ["PATH"] if shutil.which("clonar") else programa(os.path.join(pasta, "bin"), "exec " + " ".join(comando()) + ' "$@"')
    a, _, _, parar = site_falso.servidor()
    try:
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            geral, linux = ex.submit(motor, pasta, a, "geral", caminho), ex.submit(motor, pasta, a, "linux", caminho, "--para", "linux")
            geral, linux = prontos(*geral.result()), prontos(*linux.result())
    finally:
        parar()
    exige(set(geral) == {"apk", "aovivo", "web"} and set(linux) == {"linux"}, (geral, linux))
    copia, vivo = (geral[k].read("assets/trecompi.properties").decode() for k in ("apk", "aovivo"))
    exige("site=1\n" in copia and "aovivo" not in copia and f"aovivo={a}" in vivo, copia + vivo)
    exige(all("assets/www/404.html" in geral[k].namelist() and "assets/www/sobre/index.html" in geral[k].namelist() for k in ("apk", "aovivo")), geral["apk"].namelist())
    exige(geral["apk"].read("AndroidManifest.xml") != geral["aovivo"].read("AndroidManifest.xml"), "os dois APKs têm o mesmo pacote")
    d = os.path.join(pasta, "abrir")
    linux["linux"].extractall(d)
    s = subprocess.Popen([sys.executable, os.path.join(d, "servidor.py"), "18765"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def pede(c):
            for _ in range(50):
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:18765" + c, timeout=5) as r:
                        return r.status, r.headers["Content-Type"], r.read().decode("utf-8", "replace")
                except urllib.error.HTTPError as x:
                    return x.code, x.headers["Content-Type"], x.read().decode("utf-8", "replace")
                except urllib.error.URLError:
                    time.sleep(0.1)
            raise AssertionError("o servidor do pacote para Linux não respondeu")
        exige(pede("/sobre/")[::2][0] == 200 and "Sobre a casa" in pede("/sobre/")[2], pede("/sobre/"))
        exige(pede("/nao/veio")[0] == 404 and "não veio na cópia" in pede("/nao/veio")[2], pede("/nao/veio"))
        exige(pede("/_copia/")[0] == 404, "mostrou a lista de uma pasta")
    finally:
        s.kill()
        s.wait()


# Um clonar de mentira: cada endereço traz uma coisa, e o que se confere é o que o motor faz com ela.
TRAZ = r"""
while [ "$1" ]; do case "$1" in --saida) shift; s=$1 ;; http*|npm:*|gem:*) u=$1 ;; esac; shift; done
mkdir -p "$s/arquivo" "$s/codigo"
ficha() { printf '{"especie": "%s", "titulo": "%s", "caminho": "%s", "bytes": 1000, "loja": "%s", "repositorio": "https://exemplo.invalid/r"}' "$1" "$2" "$s/$3" "$4" >"$s/clone.json"; }
case "$u" in
  */repo) echo 'int main(void){return 0;}' >"$s/codigo/a.c"; echo '<!doctype html><title>Pagina</title><p>oi</p>' >"$s/codigo/index.html"; ficha repositorio repo codigo ;;
  npm:*) mkdir -p "$s/t/package"; echo 'module.exports = 1' >"$s/t/package/index.js"; tar -czf "$s/arquivo/x.tgz" -C "$s/t" package; ficha biblioteca "x 1.0" arquivo/x.tgz npm ;;
  gem:*) mkdir -p "$s/t/lib"; echo 'puts 1' >"$s/t/lib/x.rb"; tar -czf "$s/t/data.tar.gz" -C "$s/t" lib; tar -cf "$s/arquivo/x.gem" -C "$s/t" data.tar.gz; ficha biblioteca "x 1.0" arquivo/x.gem gem ;;
  *.zip) mkdir -p "$s/t"; echo '<!doctype html><title>Do zip</title><p>oi</p>' >"$s/t/index.html"; (cd "$s/t" && python3 -m zipfile -c "$s/arquivo/j.zip" index.html); ficha arquivo j.zip arquivo/j.zip ;;
  *) echo 'erro: o servidor não conhece esse nome'; exit 1 ;;
esac
"""


def motor_no_resto(pasta):
    """Repositório, biblioteca, arquivo e endereço que não existe."""
    caminho = programa(os.path.join(pasta, "bin"), TRAZ)

    def um(alvo, nome, *mais, espera="automatico"):
        r, saida = motor(pasta, alvo, nome, caminho, *mais, espera=espera)
        return r, saida, prontos(r, saida)
    r, _, p = um("https://github.com/alguem/repo", "repo", "--para", "codigo")
    exige([n for n in p["codigo"].namelist() if n.endswith("a.c")], r)
    r, _, p = um("https://github.com/alguem/repo", "repo-apk", "--para", "apk")
    exige("assets/www/index.html" in p["apk"].namelist(), r)
    r, _, p = um("npm:x", "npm", "--para", "codigo")
    exige([n for n in p["codigo"].namelist() if n.endswith("package/index.js")] and any("exemplo.invalid/r" in x["texto"] for x in r["proximos"]), r)
    r, _, p = um("gem:x", "gem", "--para", "codigo")
    exige([n for n in p["codigo"].namelist() if n.endswith("lib/x.rb")], r)
    r, _, p = um("https://exemplo.invalid/baixa/j.zip", "zip", "--para", "apk")
    exige("assets/www/index.html" in p["apk"].namelist(), r)
    r, _, _ = um("https://nao-existe.invalid/", "nada", espera="manual")
    exige("O servidor não conhece esse nome" in json.dumps(r, ensure_ascii=False), r)


def tudo():
    base = tempfile.mkdtemp(prefix="clonagem-")

    def um(nome, f):
        t0 = time.time()
        try:
            f(os.path.join(base, nome))
            return f"clonar {nome}", "ok", "", time.time() - t0
        except Exception as x:
            return f"clonar {nome}", "ERRO", f"{type(x).__name__} {x}", time.time() - t0
    try:
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            return list(ex.map(um, *zip(("prova", tem_navegador), ("site", site_inteiro), ("rede", so_pela_rede), ("motor", motor_no_site), ("motor-resto", motor_no_resto))))
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    feitos = tudo()
    for nome, estado, porque, s in feitos:
        print(f"{estado:<5} {nome} ({s:.0f} s) {porque}")
    sys.exit(any(e != "ok" for _, e, _, _ in feitos))
