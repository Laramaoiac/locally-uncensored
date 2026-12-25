"""Clona aplicativos de verdade (de código aberto, do F-Droid) e compara o clone com o original num Android ligado por adb.

uso: python3 clones_vivos.py PASTA [N/M | pacote...]     N/M: só a parte N da lista, dividida em M

De cada um: instala o original, clona com o motor, instala o clone AO LADO, abre os dois e compara o que a tela mostra.
Depois dá os mesmos toques sorteados nos dois. Passa o clone que mostra a mesma tela e não fecha onde o original não fecha.
TESTES_FOTOS=1 escreve no log as fotos dos que não passaram, em base64.
"""

import difflib
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import zipfile

import android
from android import adb, gravar_foto, motor, shell, tela

PASTA = os.path.abspath(sys.argv[1])
F = "https://f-droid.org/repo/"
# Cada um traz algo que atrapalha um clone: provedores, contas, permissões próprias, código nativo, outros motores.
APPS = """org.schabi.newpipe de.danoeh.antennapod net.gsantner.markor org.fossify.gallery org.fossify.calendar com.ichi2.anki org.tasks
com.nextcloud.client com.fsck.k9 org.sufficientlysecure.keychain org.wikipedia com.nononsenseapps.feeder org.localsend.localsend_app
com.shatteredpixel.shatteredpixeldungeon io.anuke.mindustry net.minetest.minetest org.videolan.vlc com.kunzisoft.keepass.libre
de.westnordost.streetcomplete com.termux org.breezyweather org.telegram.messenger org.ppsspp.ppsspp org.mozilla.fennec_fdroid""".split()
TOQUES, SEMENTE = 120, 7


def baixar(url, tempo=300):
    for n in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "trecompi-testes"}), timeout=tempo) as r:
                return r.read()
        except OSError:
            if n == 3:
                raise
            time.sleep(3 * 2 ** n)


def indice():
    with zipfile.ZipFile(io.BytesIO(baixar(F + "index-v1.jar"))) as z:
        return json.loads(z.read("index-v1.json"))["packages"]


def escolher(versoes, abis):
    """A versão mais nova que este aparelho roda, de preferência no processador dele."""
    sdk = int(shell("getprop ro.build.version.sdk"))

    def nota(v):
        nat = v.get("nativecode") or []
        return next((i for i, a in enumerate(abis) if a in nat), 0 if not nat else 99)
    servem = [v for v in versoes if nota(v) < 99 and int(v.get("minSdkVersion", 1)) <= sdk <= int(v.get("maxSdkVersion", 999))]
    if not servem:
        return None
    nome = max(v["versionName"] for v in servem if v["versionCode"] == max(x["versionCode"] for x in servem))
    return min((v for v in servem if v["versionName"] == nome), key=lambda v: (nota(v), -v["versionCode"]))


def vivo(pacote):
    return shell(f"pidof {pacote}").strip()


def abrir(pacote):
    """Abre o app e devolve (textos da tela, foto, a queda se fechou), quando a tela para de mudar."""
    adb("logcat", "-b", "all", "-c")
    onde = shell(f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {pacote}").split()
    if not onde or "/" not in onde[-1]:
        return [], tela(), "não tem tela de abrir"
    inicio = shell(f"am start -W -n '{onde[-1]}'", 90)
    if "Status: ok" not in inicio:
        return [], tela(), "não abriu: " + inicio.strip()[-200:]
    antes, iguais, t0 = None, 0, time.time()
    while time.time() - t0 < 40 and iguais < 2:
        time.sleep(2)
        shell("uiautomator dump /sdcard/janela.xml >/dev/null 2>&1", 60)
        x = shell("cat /sdcard/janela.xml")
        dono = pacote in x or "com.android.permissioncontroller" in x
        agora = [t for t in re.findall(r'(?:text|content-desc)="([^"]+)"', x)] if dono else []
        iguais = iguais + 1 if agora == antes and (agora or time.time() - t0 > 14) else 0
        antes = agora
        if not vivo(pacote):
            break
    return antes or [], tela(), queda(pacote)


def queda(pacote):
    """O que derrubou o app, ou ''."""
    t = adb("logcat", "-b", "crash", "-d", "-v", "raw").decode(errors="replace")
    if re.search(r"Process: " + re.escape(pacote) + r"(:\S+)?,|>>> " + re.escape(pacote), t):
        return " / ".join(x.strip() for x in t.splitlines() if x.strip())[:900]
    return "" if vivo(pacote) else "fechou sozinho, sem erro no registro"


def tocar(pacote):
    adb("logcat", "-b", "all", "-c")
    shell(f"monkey -p {pacote} -s {SEMENTE} --throttle 60 --pct-syskeys 0 --pct-appswitch 0 --pct-anyevent 0 --ignore-security-exceptions {TOQUES} >/dev/null 2>&1", 180)
    t = adb("logcat", "-b", "crash", "-d", "-v", "raw").decode(errors="replace")
    return " / ".join(x.strip() for x in t.splitlines() if x.strip())[:900] if re.search(r"Process: " + re.escape(pacote) + r"(:\S+)?,|>>> " + re.escape(pacote), t) else ""


def um(app, versoes, abis):
    v = escolher(versoes, abis)
    if not v:
        return "pulado", "nenhuma versão para este aparelho"
    orig = os.path.join(PASTA, app + ".apk")
    with open(orig, "wb") as f:
        f.write(baixar(F + v["apkName"]))
    t0 = time.time()
    saida = os.path.join(PASTA, "saidas", app)
    rc, texto = motor("clonar", orig, "--saida", saida)
    t = time.time() - t0
    feito = f"{v['versionName']}, {os.path.getsize(orig) / 1e6:.0f} MB, clonado em {t:.0f} s"
    if rc:
        return "ERRO", f"{feito}: o motor saiu com {rc}: {texto[-900:]}"
    with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
        rel = json.load(f)
    clone = os.path.join(saida, rel["pronto"][0]["caminho"])
    m = re.search(r"(\S+) virou (\S+): (\d+) textos", " ".join(e["resumo"] for e in rel["etapas"]))
    velho, novo = m[1], m[2]
    feito += f", {m[3]} textos trocados"
    try:
        for c in (orig, clone):
            r = adb("install", "-g", "-t", c, tempo=300).decode(errors="replace")
            if "Success" not in r:
                return "ERRO", f"{feito}: {'o original' if c == orig else 'o clone'} não instalou: {r.strip()[-400:]}"
        a, fa, qa = abrir(velho)
        b, fb, qb = abrir(novo)
        juntos = bool(vivo(velho)) and bool(vivo(novo))
        igual = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a or b else 1.0
        ta, tb = ("", "") if qa or qb else (tocar(velho), tocar(novo))
        ruim = (f"o clone caiu: {qb}" if qb and not qa else f"o clone caiu com os toques: {tb}" if tb and not ta else
                f"telas diferentes: {a[:12]} e {b[:12]}" if igual < 0.8 else "")
        if ruim:
            gravar_foto(app + "-original", fa)
            gravar_foto(app + "-clone", fb)
        nota = f"mesma tela em {igual:.0%} ({len(a)} textos)" + (", os dois abertos ao mesmo tempo" if juntos else "") + (f"; o original também caiu: {qa or ta}"[:300] if qa or ta else "")
        return ("ERRO" if ruim else "ok"), f"{feito}; {nota}" + (f"; {ruim}" if ruim else "")
    finally:
        for p in (velho, novo):
            adb("uninstall", p)
        os.remove(clone)


def main():
    os.makedirs(os.path.join(PASTA, "saidas"), exist_ok=True)
    os.makedirs(os.path.join(android.PASTA, "fotos"), exist_ok=True)
    abis = shell("getprop ro.product.cpu.abilist").strip().split(",")
    todos, feitos = indice(), []
    print(f"Android {shell('getprop ro.build.version.release').strip()}, {','.join(abis)}", flush=True)
    pedidos = sys.argv[2:]
    if pedidos and re.fullmatch(r"\d+/\d+", pedidos[0]):
        n, m = map(int, pedidos[0].split("/"))
        pedidos = APPS[n - 1::m]
    for app in pedidos or APPS:
        t0 = time.time()
        try:
            estado, porque = um(app, todos.get(app, []), abis)
        except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError, android.Falhou) as x:
            estado, porque = "ERRO", f"{type(x).__name__} {x}"
        feitos.append(estado)
        print(f"{estado:<7}{app:<42}{time.time() - t0:5.0f}s  {porque}", flush=True)
    print(f"{feitos.count('ok')} de {len(feitos) - feitos.count('pulado')} apps com o clone igual ao original, lado a lado")
    return 1 if "ERRO" in feitos else 0


if __name__ == "__main__":
    sys.exit(main())
