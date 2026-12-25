"""O APK que leva um jogo de Windows, num Android ARM64 de verdade: abre, aceita o toque, guarda e devolve o jogo salvo.

uso: python3 jogos_windows.py montar PASTA             num PC com o mingw: o joguinho de teste e os APKs dele
     python3 jogos_windows.py testar PASTA [filtro...]  com um aparelho ARM64 no adb

O joguinho (joguinho_windows/) escreve num registro tudo o que acontece com ele, e o teste lê esse registro.
Variáveis: MOTOR_MODELOS (pasta com o windows-*.apk), RAIZ (comando que roda uma linha como root no aparelho),
VISUAL (o vc_redist.x64.exe da Microsoft, para ir com o joguinho como vai com um jogo de verdade),
MODO=opengl (o joguinho desenha pelo OpenGL) ou MODO=vulkan (pelo DirectX, com o driver das placas Adreno),
PLACA (pasta com o Vulkan da Mesa que desenha pelo processador: entra no lugar do driver das Adreno, que o aparelho do teste não tem),
TESTES_FOTOS=1 (escreve as fotos no log, em base64).
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [AQUI, os.path.join(os.path.dirname(AQUI), "rootfs")]
PASTA = os.path.abspath(sys.argv[2])
APKS = os.path.join(PASTA, "apks")
RAIZ_DO_LINUX = "/data/data/{}/files/rootfs"
DISCO_C = RAIZ_DO_LINUX + "/home/xuser/.wine/drive_c"
REGISTRO = DISCO_C + "/users/xuser/AppData/Local/Joguinho/Saved/Logs/Joguinho.log"
PLACA = os.environ.get("PLACA")
AMARELO, VERMELHO = (255, 204, 25), (204, 25, 25)


# ── no PC ──


def montar():
    import jogos
    import windows
    shutil.rmtree(PASTA, ignore_errors=True)
    os.makedirs(APKS)
    jogo = os.path.join(PASTA, "Joguinho")
    subprocess.run(["sh", os.path.join(AQUI, "joguinho_windows", "monta.sh"), jogo], check=True)
    pacote = os.path.join(APKS, "Joguinho.zip")
    with zipfile.ZipFile(pacote, "w", zipfile.ZIP_DEFLATED) as z:
        for raiz, _, arqs in os.walk(jogo):
            for a in arqs:
                z.write(os.path.join(raiz, a), os.path.relpath(os.path.join(raiz, a), PASTA))
    import receitas
    os.environ["MOTOR_CHAVE"] = os.path.join(PASTA, "chave.json")
    chave = receitas.chave()

    def apk(nome, **muda):
        j = jogos.de_windows(windows.achar(jogo), "Joguinho.zip")
        if os.environ.get("MODO") == "opengl":
            j.perfil["modos"] = [{"nome": f"OpenGL ({n})", "driver": n.lower(), "argumentos": "-opengl"} for n in ("Gladio", "VirGL")]
        if os.environ.get("MODO") == "vulkan":
            j.perfil["modos"] = [{"nome": "DirectX pelo Vulkan", "dxwrapper": "dxvk", "driver": "turnip,gladio", "argumentos": "-dx11"}, *j.perfil["modos"]]
        j.perfil.update(muda)
        jogos.montar(j, os.path.join(APKS, nome + ".apk"), chave, lambda n: None)
        with open(os.path.join(APKS, "pacote.json"), "w") as f:
            json.dump({"pacote": j.pacote, "modos": j.perfil["modos"], "visual": visual}, f)
    visual = ""  # a versão do Visual C++ que o jogo tem de encontrar
    if os.environ.get("VISUAL"):
        with tempfile.TemporaryDirectory() as solto:
            visual = windows.ficha(windows.do_visual(windows.achar(jogo), solto)["system32/msvcp140.dll"])["ProductVersion"]
    apk("principal")
    apk("quebra", argumentos="Joguinho -quebrar")
    apk("fora", dentro=False)
    with open(os.path.join(jogo, "Joguinho/Content/Paks/Joguinho-Windows.ucas"), "ab") as f:
        f.write(b"uma versao nova do jogo")
    apk("atualizado")
    for n in sorted(os.listdir(APKS)):
        print(f"{os.path.getsize(os.path.join(APKS, n)) / 1e6:8.1f} MB  {n}")


# ── no aparelho ──


def testar(filtros):
    import android
    global adb, shell, exigir
    android.PASTA = PASTA
    adb, shell, exigir = android.adb, android.shell, android.exigir
    os.makedirs(os.path.join(PASTA, "fotos"), exist_ok=True)
    with open(os.path.join(APKS, "pacote.json")) as f:
        p = json.load(f)
    ap = Aparelho(android, p["pacote"], p["visual"])
    shell("settings put secure immersive_mode_confirmations confirmed")  # o balão "tela cheia" do Android, que cobre o jogo
    certos, errados = 0, 0
    for nome in [n for x in filtros for n in CASOS if x in n] or CASOS:  # um filtro repetido repete o caso
        caso, t0 = CASOS[nome], time.time()
        print(f"::group::{nome}", flush=True)
        try:
            visto, ok = caso(ap), True
        except (android.Falhou, subprocess.TimeoutExpired, OSError) as e:
            visto, ok = str(e), False
            ap.contar_tudo()
        ap.foto(nome)
        print("::endgroup::")
        certos, errados = certos + ok, errados + (not ok)
        print(f"{'CERTO ' if ok else 'ERRADO'} {nome} ({time.time() - t0:.0f} s): {visto}", flush=True)
        if not ok and caso is primeira_vez:
            print("o jogo não abriu: os outros casos dependem deste")
            break
    print(f"{certos} certos, {errados} errados")
    return errados


class Aparelho:
    def __init__(self, android, pacote, visual):
        self.a, self.pacote, self.visual, self.do_app = android, pacote, visual, f"/data/data/{pacote}/files/registro.txt"
        self.barra = ""  # onde o caso "toque" a deixou
        self.como_raiz = shlex.split(os.environ.get("RAIZ", "docker exec redroid /system/bin/sh -c"))

    def raiz(self, cmd):
        r = subprocess.run([*self.como_raiz, cmd], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60)
        return r.stdout.decode(errors="replace").replace("\r", "")

    def instalar(self, nome):
        r = adb("install", "-r", "-g", os.path.join(APKS, nome + ".apk"), tempo=300).decode(errors="replace")
        exigir("Success" in r, "não instalou: " + r.strip()[-300:])

    def tirar(self):
        adb("uninstall", self.pacote)

    def limpar(self):
        """Como num aparelho que nunca viu o jogo."""
        self.tirar()
        shell("rm -rf /sdcard/Documents/Joguinho /sdcard/Download/Joguinho*")

    def abrir(self):
        adb("logcat", "-b", "all", "-c")
        tela = shell(f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {self.pacote}").split()[-1]
        self.raiz("rm -f " + self.do_app)
        self.vezes = self.registro().count("abriu ")
        self.quando = time.time()
        r = shell(f"am start -W -n {tela}", 90)
        exigir("Status: ok" in r, "não abriu: " + r.strip()[-300:])
        return tela

    def registro(self):
        return self.raiz("cat " + REGISTRO.format(self.pacote))

    def partida(self):
        """O que o jogo escreveu desde que este `abrir` começou."""
        return "abriu ".join(["", *self.registro().split("abriu ")[self.vezes + 1:]])

    def vivo(self):
        return bool(shell(f"pidof {self.pacote}").strip())

    def esperar(self, certo, prazo, porque):
        """Espera CERTO() devolver algo que conte, enquanto o app continua aberto."""
        fim = time.time() + prazo
        while time.time() < fim:
            r = certo()
            if r:
                return r
            time.sleep(1)
        exigir(False, f"{porque} (esperei {prazo} s)")

    def esperar_jogo(self, texto, prazo=60):
        return self.esperar(lambda: re.search(texto, self.partida()), prazo, f"o jogo não escreveu {texto!r}; ele disse: {self.partida()[-700:]!r}")

    def jogando(self, prazo=240):
        """Espera a partida começar. Devolve (segundos até abrir, a linha de abertura, quadros por segundo)."""
        if PLACA:
            self.trocar_a_placa(prazo)
        def abriu():
            if "abriu " in self.partida():
                return True
            fim = self.raiz(f"grep '^durou ' {self.do_app}").strip()
            exigir(not fim, f"o jogo fechou antes de abrir ({fim})")
        self.esperar(abriu, prazo, "o jogo não abriu")
        levou = time.time() - self.quando
        q = self.esperar_jogo(r"quadros por segundo ([\d.]+)", 90)
        return levou, re.search(r"abriu (.*)", self.partida())[1], float(q[1])

    def trocar_a_placa(self, prazo):
        """No Windows recém-instalado, fecha o app já na primeira partida, põe a PLACA no lugar do driver das Adreno e abre de novo."""
        libs, tmp = RAIZ_DO_LINUX.format(self.pacote) + "/usr/lib", "/data/local/tmp/placa"
        if not self.raiz(f"ls {tmp}/libvulkan_freedreno.so"):
            adb("push", PLACA, tmp, tempo=200)
            self.raiz(f"mv {tmp}/libvulkan_lvp.so {tmp}/libvulkan_freedreno.so")
        self.esperar(lambda: self.raiz(f"[ -s {libs}/libvulkan_freedreno.so ] && [ -s {libs}/libGL.so.1.7.0 ] && echo sim"), prazo, "os drivers de vídeo não foram instalados")
        igual = f"cmp -s {tmp}/libvulkan_freedreno.so {libs}/libvulkan_freedreno.so && echo igual"
        if self.raiz(igual):
            return
        time.sleep(4)
        shell(f"am force-stop {self.pacote}")
        self.raiz(f"cd {tmp} && rm {libs}/libvulkan_freedreno.so && dono=$(stat -c %u {libs}) && "
                  f"for f in *; do [ -e {libs}/$f ] || {{ cp $f {libs}/$f; chown $dono:$dono {libs}/$f; chmod 755 {libs}/$f; }}; done")
        exigir(self.raiz(igual), "o driver não foi trocado")
        self.abrir()

    def ver(self, *pontos):
        """Espera a tela mostrar as cores certas em cada ponto."""
        def certo():
            larg, _, d = self.a.tela()
            return all(all(abs(d[(y * larg + x) * 4 + i] - c[i]) < 30 for i in range(3)) for x, y, c in pontos)
        self.esperar(certo, 30, f"a tela não mostrou as cores do jogo em {[p[:2] for p in pontos]}")

    def tocar(self, x, y):
        shell(f"input tap {x} {y}")

    def sair(self):
        """Toca no quadrado vermelho do jogo: o app tem de fechar junto."""
        self.tocar(1240, 40)
        self.esperar_jogo("saiu ", 30)
        self.esperar(lambda: not self.vivo(), 40, "o jogo fechou e o app continuou aberto")

    def texto(self, certo, prazo=60):
        return self.esperar(lambda: certo in self.a.texto_da_tela(), prazo, f"a tela não mostrou {certo!r}")

    def foto(self, nome):
        try:
            self.a.gravar_foto(re.sub(r"\W+", "-", nome), self.a.tela())
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as e:
            print(f"sem foto: {e}")

    def contar_tudo(self):
        """O que ajuda a achar por que um caso falhou."""
        print("--- registro do app ---\n" + self.raiz("tail -c 6000 " + self.do_app))
        print("--- registro do jogo ---\n" + self.registro()[-1500:])
        print("--- na tela ---\n" + self.a.texto_da_tela()[:600])
        t = "\n".join(x[:240] for x in adb("logcat", "-b", "main,system,crash,events", "-d", "-v", "time").decode(errors="replace").splitlines()
                      if re.search(r"FATAL|DEBUG|winlator|vortek|" + re.escape(self.pacote), x, re.I) and "SwiftShader" not in x)
        print("--- logcat ---\n" + (t if len(t) < 9000 else t[:5000] + "\n[...]\n" + t[-4000:]))
        print("--- programas ---\n" + self.raiz("ps -A -o PID,RSS,PCPU,ARGS | grep -v '\\[' | sort -k3 -nr | head -14"))
        for p in subprocess.run(["pgrep", "-f", "^Joguinho-Win64-Shipping"], capture_output=True, text=True).stdout.split() if shutil.which("gdb") else ():
            r = subprocess.run(["sudo", "gdb", "-batch", "-p", p, "-ex", f"set sysroot /proc/{p}/root", "-ex", "thread apply all bt 14"],
                               capture_output=True, text=True, errors="replace", timeout=120)
            print(f"--- onde o jogo está parado ({p}) ---\n" + "\n".join(x[:200] for x in r.stdout.splitlines() if x.startswith(("#", "Thread")))[:9000])


# ── os casos, na ordem ──


def primeira_vez(ap):
    ap.limpar()
    ap.instalar("principal")
    tela = ap.abrir()
    exigir(tela.endswith("jogo.JogoActivity"), f"o ícone abre {tela}")
    ap.foto("preparando")
    levou, linha, q = ap.jogando(400)
    exigir("moedas=0" in linha and "1280x720" in linha and ("-dx11" in linha or "-opengl" in linha), f"abriu diferente: {linha}")
    ap.ver((640, 300, AMARELO), (1240, 40, VERMELHO))
    v = re.search(r"visual c\+\+ ([\d.]+) mutex 0 0", ap.partida())
    exigir(v and (not ap.visual or ap.visual.startswith(v[1])), f"o Visual C++ que veio com o jogo é {ap.visual}, e ele encontrou {v and v[1]}")
    return f"o jogo abriu em {levou:.0f} s, {q:.0f} quadros por segundo, {re.search('placa .*', ap.partida())[0]}, {v[0]}"


def toque(ap):
    ap.tocar(640, 360)
    ap.esperar_jogo("moedas 1$|moedas 1\n", 20)
    ap.tocar(640, 360)
    ap.esperar_jogo("moedas 2", 20)
    c = re.findall(r"clique (\d+) (\d+)", ap.partida())
    exigir(all(abs(int(x) - 640) < 6 and abs(int(y) - 360) < 6 for x, y in c), f"o toque caiu fora do lugar: {c}")
    shell("input swipe 640 660 860 660 900")
    b = ap.esperar_jogo(r"barra (\d+)", 20)
    exigir(74 <= int(b[1]) <= 76, f"arrastei a barra até 75 e ela parou em {b[1]}")
    ap.barra = f"barra={b[1]}"
    return f"dois toques na moeda contaram 2, e a barra arrastada parou em {b[1]}"


def segundo_plano(ap):
    shell("input keyevent KEYCODE_HOME")
    time.sleep(6)
    exigir(ap.vivo(), "o app fechou ao sair para a tela inicial")
    antes = len(ap.partida())
    ap.a.shell(f"am start -W -n {ap.pacote}/com.winlator.jogo.JogoActivity", 60)
    ap.esperar(lambda: len(ap.partida()) > antes, 40, "o jogo não voltou a andar")
    exigir(ap.partida().count("abriu ") == 1, "o jogo abriu de novo em vez de continuar")
    ap.ver((640, 300, AMARELO))
    ap.tocar(640, 360)
    ap.esperar_jogo("moedas 3", 20)
    return "sair para a tela inicial e voltar continua a mesma partida"


def sair_e_guardar(ap):
    ap.sair()
    t = shell("ls -la /sdcard/Documents/Joguinho; unzip -l /sdcard/Documents/Joguinho/jogos-salvos.zip")
    exigir("SaveGames/jogo.sav" in t, "a cópia dos jogos salvos não está em Documentos: " + t[-400:])
    return "o app fechou com o jogo, e a cópia do jogo salvo está em Documentos/Joguinho"


def segunda_vez(ap):
    ap.abrir()
    levou, linha, q = ap.jogando(200)
    exigir("moedas=3" in linha and ap.barra in linha, f"o jogo salvo não voltou: {linha}")
    ap.sair()
    return f"direto no jogo em {levou:.0f} s, sem tela nenhuma antes, com o jogo salvo ({linha.split(' linha')[0]})"


def desinstalar_e_voltar(ap):
    ap.tirar()
    ap.instalar("principal")
    ap.abrir()
    levou, linha, _ = ap.jogando(400)
    exigir("moedas=3" in linha, f"o jogo salvo não voltou depois de reinstalar: {linha}")
    ap.sair()
    return f"desinstalado e instalado de novo, o jogo salvo voltou sozinho ({linha.split(' linha')[0]})"


def versao_nova(ap):
    ap.instalar("atualizado")
    ap.abrir()
    _, linha, _ = ap.jogando(300)
    exigir("moedas=3" in linha, f"a versão nova perdeu o jogo salvo: {linha}")
    fim = ap.raiz(f"tail -c 23 {DISCO_C.format(ap.pacote)}/Jogo/Joguinho/Content/Paks/Joguinho-Windows.ucas")
    exigir(fim == "uma versao nova do jogo", f"os arquivos novos do jogo não entraram: {fim!r}")
    ap.sair()
    return "um APK novo por cima troca os arquivos do jogo e mantém o jogo salvo"


def quebra(ap):
    ap.instalar("quebra")
    ap.abrir()
    ap.texto("O jogo fechou sozinho", 120)
    t = ap.a.texto_da_tela()
    ap.foto("fechou-sozinho")
    exigir("Tentar com" in t and "Abrir de novo" in t, "a tela não oferece saída: " + t[:300])
    shell(f"am force-stop {ap.pacote}")
    return "quando o jogo morre sozinho, o app avisa e oferece outro modo"


def jogo_fora_do_apk(ap):
    ap.limpar()
    ap.instalar("fora")
    ap.abrir()
    ap.texto("Faltam os arquivos do jogo", 200)
    ap.foto("faltam-arquivos")
    adb("push", os.path.join(APKS, "Joguinho.zip"), "/sdcard/Download/Joguinho.zip", tempo=120)
    ap.a.toca("Procurar em Download")
    ap.texto("O jogo já está no app", 120)
    ap.a.toca("APAGAR")
    _, linha, _ = ap.jogando(200)
    exigir("Joguinho.zip" not in shell("ls /sdcard/Download"), "o .zip continuou em Download")
    ap.sair()
    ap.abrir()
    levou, linha, _ = ap.jogando(200)
    ap.sair()
    return f"pede o .zip só na primeira vez; na segunda abre direto em {levou:.0f} s"


CASOS = {"primeira vez": primeira_vez, "toque": toque, "segundo plano": segundo_plano, "sair e guardar": sair_e_guardar, "segunda vez": segunda_vez,
         "desinstalar e voltar": desinstalar_e_voltar, "versão nova": versao_nova, "fechou sozinho": quebra, "jogo fora do APK": jogo_fora_do_apk}

if __name__ == "__main__":
    if sys.argv[1] == "montar":
        montar()
    else:
        sys.exit(1 if testar(sys.argv[3:]) else 0)
