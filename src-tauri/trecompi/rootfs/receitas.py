"""As receitas: o que fazer com cada tipo de arquivo, e por que caminhos.

Cada operação que pode falhar é um conjunto de rotas (Nucleo.resolver). O cérebro escolhe a primeira, lê o log do
que falhou e escolhe a próxima; o que deu certo fica na memória do aparelho.
"""

import gzip
import hashlib
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import apk
import clone
import destinos
import formatos
import jogos
import modulos
import porte
import provas
import windows
from documentos import MIDIA, Documentos
from abridores import Abridores, e_instalador
from fontes import Fontes
from formatos import HERMES_MAGIC, seguro
from identidade import FORA_FONTE, MOTORES, PECAS_JUNTAS, analisar_pasta, identificar, macho_cifrado, nomes_da_pasta, prioridade_abi
from nucleo import (DUMPER7, HERMES_DEC, Falha, Nucleo, Pulada, Rota, achar, chave, contar_arquivos, dica_ferramenta, extrair_tar_seguro,
                    extrair_zip_seguro, ler_cabeca, nome_arquivo, pasta_do_aparelho, porta_livre, python3, tamanho_legivel, tem_arquivos)
from limpa import Limpa
from pacotes import Pacotes
from traducao import Traducao

AQUI = os.path.dirname(os.path.realpath(__file__))
SEM_COMPLETO = 'Com "Completo" ligado o motor também '
# Módulos que saíram da biblioteca do Python (do 2 e do 3) e os de instalação, que o PyInstaller costuma arrastar.
FORA_DO_PROGRAMA = frozenset("""aifc asynchat asyncore audioop binhex _bootlocale cgi cgitb chunk crypt distutils dummy_threading
formatter imghdr imp lib2to3 macpath macurl2path mailcap msilib nis nntplib ossaudiodev parser pipes smtpd sndhdr spwd sunau symbol
telnetlib uu xdrlib BaseHTTPServer CGIHTTPServer ConfigParser Cookie HTMLParser Queue SimpleHTTPServer SocketServer StringIO Tkinter
UserDict UserList UserString __builtin__ bsddb cPickle cStringIO commands compiler cookielib copy_reg dircache dumbdbm exceptions fpformat
future_builtins gdbm hotshot htmlentitydefs htmllib httplib ihooks imputil md5 mhlib mimetools mimify multifile mutex new os2emxpath
popen2 posixfile repr rfc822 robotparser sets sgmllib sha sre statvfs stringold strop thread tkFileDialog tkMessageBox toaiff ttk urllib2
urlparse user xmlrpclib setuptools pkg_resources _distutils_hack pip wheel""".split())
CORRIGIR = "Veja no log da etapa o arquivo e a linha que o apktool recusou, corrija em apktool/ e recompile de novo."


def gravar(pasta, nome, dados):
    dest = seguro(pasta, nome)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(dados)
    return dest


def ler(caminho):
    with open(caminho, "rb") as f:
        return f.read()


def achar_todos(pasta, *sufixos):
    return sorted(os.path.join(r, a) for r, _, fs in os.walk(pasta) for a in fs if a.lower().endswith(sufixos))


class Motor(Fontes, Documentos, Pacotes, Abridores, Limpa, Traducao, Nucleo):
    MOTORES = MOTORES
    aberta, tentou_windows = None, False  # a pasta que a receita abriu; o APK de Windows é tentado uma vez só

    def rodar(self):
        self.evento("inicio", revisao=self.REVISAO, arquivo=self.alvo, saida=self.saida, completo=self.completo, destino=self.destino,
                    pid=os.getpid())
        self.dizer(f"Motor da bancada (revisão {self.REVISAO}): {self.alvo}")
        if self.cerebro:
            self.digital = self.cerebro.digital(self.alvo)
        self.conhecer(identificar(self.alvo, self.cerebro))
        if self.pedido:
            destinos.escolheu(self.cerebro, self.ident, self.alvo, self.destino)
        if (self.destino or "").startswith("modulo:"):
            self.modulo(*self.destino.split(":")[1:])
        elif self.destino == "limpa" and self.ident["tipo"] != "endereco":
            self.do_zero()
        elif self.destino == "legenda":
            self.legendas()
        elif self.destino == "traduz":
            self.traduzir()
        elif not (self.destino == "apk" and self.ident["tipo"] in ("pe", "clickteam") and self.windows_em_apk(self.alvo)):
            self.receita(self.alvo, self.ident)
            self.windows_em_apk(self.aberta or self.alvo)
            self.notas()
        return self.relatorio()

    def retomar(self, r, etapas):
        """Continua o trabalho do relatório R, feito antes nesta mesma pasta."""
        self.ident = {k: r[k] for k in ("tipo", "nome", "motor_jogo", "motor_nome", "evidencias")}
        self.refazer = r["refazer"]
        self.etapas = etapas[:self.refazer["desde"]]
        self.decisoes = [d for d in r["decisoes"] if d["n"] < self.refazer["desde"]]
        if self.refazer["pasta"] == "textos":
            return  # tudo é refeito
        for p in r["proximos"]:
            if p["texto"] != CORRIGIR:
                self.proximo(p["texto"], p["manual"])
        for p in r["pronto"]:
            if p["tipo"] != "apk":
                self.saiu(p["tipo"], os.path.join(self.saida, p["caminho"]))

    def recompilar(self):
        """Remonta o APK com o que foi mudado em apktool/, ou refaz a tradução com o que foi mudado em textos/textos.csv."""
        self.evento("inicio", revisao=self.REVISAO, arquivo=self.alvo, saida=self.saida, completo=self.completo, destino=self.destino, pid=os.getpid())
        self.conhecer(self.ident)
        if self.refazer["pasta"] == "textos":
            return self.montar_com_a_tabela()
        self.montar_apk(editado=True)
        return self.relatorio()

    def modulo(self, nome, rota, maquina, principal=True):
        """Converte com um módulo de quem usa a Mesa e confere o produto dele."""
        dest, sha = os.path.join(self.dir("pronto"), f"{self.nome_base()}-{rota}.zip"), provas.sha256(self.alvo)

        def conferir():
            return "; ".join(modulos.conferir(dest, maquina, sha, lambda b: hashlib.sha256(b).hexdigest()))
        if self.externa("modulo", f"Converter com o módulo {nome}", modulos.comando(nome, rota, maquina, self.alvo, dest, sha), principal=principal,
                        sucesso=lambda: self.etapas[-1].rc == 0 and os.path.isfile(dest)) and \
                self.interna("modulo-conferir", "Conferir o que o módulo entregou", conferir):
            self.saiu(self.destino or "recursos", dest)
            return True
        return False

    def conhecer(self, ident, dentro=None):
        """Assume IDENT como o que está sendo trabalhado e avisa a tela."""
        if dentro:
            ident = {**ident, "nome": f"{ident['nome']} ({dentro})"}
        self.ident = ident
        nome = ident.get("motor_nome") or MOTORES.get(ident["motor_jogo"])
        self.evento("tipo", tipo=ident["tipo"], nome=ident["nome"], motor_jogo=ident["motor_jogo"], motor_nome=nome, evidencias=ident["evidencias"])
        self.dizer(f"Tipo: {ident['nome']}{f' · {nome}' if nome else ''} ({'; '.join(ident['evidencias'])})")

    def receita(self, alvo, ident, prof=0):
        getattr(self, "r_" + ident["tipo"], self.r_desconhecido)(alvo, ident, prof)

    # ── APK ──

    def r_apk(self, alvo, ident, prof):
        motor = ident["motor_jogo"]
        partes, base = ([alvo], alvo) if ident["tipo"] == "apk" else self.separar(alvo)
        if not base:
            return
        pac = Pacote(partes)
        self.interna("info", "Ler o APK", lambda: self.info_apk(pac, base, ident), saida="info.txt")
        if self.lingua:
            novo = self.apk_traduzido(base, partes)
            base, partes = novo, [novo if p == base else p for p in partes]
        if self.destino == "clone":
            self.clonar_app(base, partes)
            return
        if self.destino == "traduz":
            if self.falando:
                self.assinado(base, "traduz")
            return
        self.sem_codigo = not any(re.fullmatch(r"classes\d*\.dex", n) for n in pac.todos())
        inteiro = ident["tipo"] != "apk" and len(partes) == 1  # veio dividido e agora é um só
        inteiro |= bool(self.falando)  # os textos já foram trocados no próprio APK, que foi assinado
        aberto = self.quer("recursos") or (self.quer("apk") and self.reemp and not (self.destino and inteiro))
        if aberto and self.abrir_apk(base) and os.path.isfile(os.path.join(self.saida, "apktool", "apktool.yml")):
            self.refazer = {"pasta": "apktool", "nome": os.path.splitext(os.path.basename(base))[0], "base": base, "partes": [p for p in partes if p != base]}
        if self.quer("codigo") and not self.sem_codigo:
            self.java(base, principal=motor in (None, "nativo") or self.destino == "codigo")
        passo = getattr(self, "apk_" + (motor or "nativo"), None)
        if passo:
            passo(pac, alvo, base)
        if self.refazer:
            self.refazer["desde"] = len(self.etapas)
        if not self.quer("apk"):
            return
        if self.destino and inteiro:
            self.so_assinar(base)
        elif self.reemp:
            self.reempacotar(base, partes)
        else:
            self.proximo("Reempacotar foi desligado (--sem-reempacotar).")

    r_xapk = r_apks = r_apk

    def separar(self, alvo):
        """Os APKs de um XAPK/APKS. Com o juntador na bancada, viram um só. Devolve (partes, base)."""
        pasta = self.dir("apks")

        def tirar():
            n = extrair_zip_seguro(alvo, pasta, lambda n: n.lower().endswith((".apk", ".obb")),
                                   lambda n: ("obb/" if n.lower().endswith(".obb") else "") + os.path.basename(n))
            return f"{n} arquivos (APKs e OBBs) em apks/"
        self.interna("separar", "Separar os APKs do pacote", tirar, saida="apks", principal=True)
        partes = [os.path.join(pasta, a) for a in sorted(os.listdir(pasta)) if a.lower().endswith(".apk")]
        if not partes:
            return [], None
        if os.path.isdir(os.path.join(pasta, "obb")):
            self.proximo("O pacote traz OBB: copie apks/obb/*.obb para Android/obb/<nome do pacote>/ no celular.")
        if len(partes) == 1:
            return partes, partes[0]
        junto = os.path.join(self.dir("apk-junto"), self.nome_base() + ".apk")
        if self.externa("juntar", "Juntar os APKs num só", ["juntar-apks", pasta, junto], precisa=["juntar-apks"], principal=False,
                        sucesso=lambda: zipfile.is_zipfile(junto), resumo_ok=lambda: f"{len(partes)} APKs num só, em apk-junto/"):
            return [junto], junto
        return partes, escolher_base(partes)

    def info_apk(self, pac, base, ident):
        abis = sorted({n.split("/")[1] for n in pac.todos() if n.startswith("lib/") and n.count("/") >= 2})
        dex = len([n for n in pac.todos() if re.fullmatch(r"classes\d*\.dex", n)])
        linhas = [f"Arquivo: {self.alvo}", f"Tipo: {ident['nome']}", f"Motor/linguagem: {MOTORES.get(ident['motor_jogo'], '?')}",
                  "Evidências: " + "; ".join(ident["evidencias"]), f"APK base: {os.path.basename(base)}",
                  "Partes: " + ", ".join(f"{os.path.basename(p)} ({tamanho_legivel(os.path.getsize(p))})" for p in pac.zips),
                  "ABIs: " + (", ".join(abis) or "nenhuma (só Java/Kotlin)"), f"Arquivos .dex: {dex}"]
        if abis and "arm64-v8a" not in abis:
            linhas.append("Aviso: sem arm64-v8a; num celular de 64 bits só roda se ele aceitar 32 bits.")
        with open(os.path.join(self.saida, "info.txt"), "w") as f:
            f.write("\n".join(linhas) + "\n")
        return f"ABIs: {', '.join(abis) or 'nenhuma'}; {dex} dex"

    def apk_limpo(self, base):
        """BASE regravado com um zip comum (sem senha falsa nem método inventado), ou None."""
        novo = os.path.join(self.soltar("limpo"), os.path.basename(base))
        ok = self.interna("limpar", "Regravar o zip do APK", lambda: f"{apk.limpar(base, novo)} entradas estavam disfarçadas")
        return novo if ok else None

    def abrir_apk(self, base, pasta="apktool", principal=True):
        out = os.path.join(self.saida, pasta)

        def resumo():
            with open(os.path.join(out, "AndroidManifest.xml"), "rb") as f:
                m = re.search(rb'package="([^"]+)"', f.read(8192))
            return "pacote " + m[1].decode() if m else "aberto, com o manifesto ainda em binário"

        def abrir(*extra, de=base, nome="apktool"):
            shutil.rmtree(out, ignore_errors=True)
            return bool(de) and self.externa(nome, "Abrir o APK e os recursos (apktool)", ["apktool", "d", "-f", "-o", out, *extra, de],
                                             precisa=["apktool"], cwd=self.saida, saida=out, principal=principal, resumo_ok=resumo,
                                             sucesso=lambda: os.path.isfile(os.path.join(out, "AndroidManifest.xml")))
        r = self.resolver("abrir-apk", [
            Rota("normal", "abrir tudo", abrir, 2),
            Rota("tolerante", "aceitar recursos quebrados, com um framework novo",
                 lambda: abrir("--keep-broken-res", "--frame-path", self.soltar("framework"), nome="apktool-tolerante"), -0.5,
                 {"framework": 1, "recurso_invalido": 1, "recurso_corrompido": 0.8, "permissao": 0.8}),
            Rota("limpo", "regravar o zip antes de abrir", lambda: abrir(de=self.apk_limpo(base), nome="apktool-limpo"),
                 1 if apk.disfarcado(base) else -0.5, {"zip_ruim": 1, "senha": 1, "entrada": 0.5}),
            Rota("sem-recursos", "não decodificar os recursos", lambda: abrir("--no-res", nome="apktool-sem-res"), -1,
                 {"recurso_corrompido": 0.7, "framework": 0.6, "memoria": 0.6, "recurso_invalido": 0.5, "protegido": 0.4}, ultimo=True),
            Rota("cru", "abrir sem decodificar nada", lambda: abrir("--no-res", "--no-src", nome="apktool-cru"), -2,
                 {"smali": 1, "limite_metodos": 0.6, "protegido": 0.8, "memoria": 0.5}, ultimo=True),
        ])
        if r:
            self.rendeu("recursos", *[f"{pasta}/{x}" for x in ("res", "assets", "unknown") if os.path.isdir(os.path.join(out, x))])
        return r

    def java(self, alvo, titulo="Código Java/Kotlin (jadx)", principal=True, recursos=False):
        out = self.dir("java")
        res = [] if recursos else ["--no-res"]

        def resumo():
            texto = f"{contar_arquivos(out, '.java')} arquivos .java"
            with open(os.path.join(self.saida, self.etapas[-1].log), errors="replace") as f:
                m = re.search(r"finished with errors, count:\s*(\d+)", f.read()[-4000:])
            return texto + (f"; {m[1]} classes ou métodos não descompilaram (normal; ficam como comentário)" if m else "")

        def jadx(*extra, de=alvo, nome="jadx", ambiente=None):
            return bool(de) and self.externa(nome, titulo, ["jadx", *res, *extra, "-d", out, de], precisa=["jadx"], saida=out,
                                             principal=principal, aceita_rc=True, resumo_ok=resumo, ambiente=ambiente,
                                             sucesso=lambda: tem_arquivos(out, ".java"))
        calma = {"JAVA_OPTS": lambda: f"-Xmx{self.esforco.heap()}m"}
        r = self.resolver("java", [
            Rota("normal", "descompilar tudo", lambda: jadx("-j", self.fios), 2),
            Rota("calma", "uma tarefa por vez, com mais memória", lambda: jadx("-j", 1, nome="jadx-calma", ambiente=calma), -0.5,
                 {"memoria": 1, "tempo": 0.6}),
            Rota("simples", "código menos arrumado, que falha menos", lambda: jadx("-j", 1, "-m", "simple", nome="jadx-simples"), -1,
                 {"interno": 0.8, "tempo": 0.6, "protegido": 0.6}, ultimo=True),
            Rota("limpo", "regravar o zip antes", lambda: jadx("-j", self.fios, de=self.apk_limpo(alvo), nome="jadx-limpo"), -1,
                 {"zip_ruim": 1, "senha": 1}, serve=zipfile.is_zipfile(alvo)),
        ])
        if not r and alvo.lower().endswith((".jar", ".class")) and self.externa(
                "vineflower", "Código Java (Vineflower)", ["vineflower", "--silent", alvo, out], precisa=["vineflower"], saida=out, principal=principal, aceita_rc=True,
                sucesso=lambda: tem_arquivos(out, ".java"), resumo_ok=lambda: f"{contar_arquivos(out, '.java')} arquivos .java"):
            r = True
        if r:
            self.rendeu("codigo", "java")
        return r

    # ── o que muda por motor de jogo ou de app ──

    def apk_nativo(self, pac, alvo, base):
        if self.destino == "codigo" or self.completo:
            libs = [x for x in pac.achar(lambda n: n.startswith("lib/") and n.endswith(".so"))
                    if not re.search(r"/lib(c\+\+_shared|crashlytics|gnustl|flutter|realm|sqlite)", x[1])]
            if libs:
                abi = libs[0][1].split("/")[1]
                z, n = max((x for x in libs if f"/{abi}/" in x[1]), key=lambda x: pac.tamanho(*x))
                lib = os.path.join(self.dir("nativo"), os.path.basename(n))
                if self.interna("lib", f"Tirar a biblioteca nativa {os.path.basename(n)}", lambda: pac.extrair(z, n, lib)):
                    self.nativo_em_c(lib, principal=False)

    def apk_unity_il2cpp(self, pac, alvo, base):
        libs = pac.achar(lambda n: n.startswith("lib/") and n.endswith("/libil2cpp.so"))
        metas = pac.achar(lambda n: n.endswith("Metadata/global-metadata.dat"))
        if self.quer("codigo"):
            if not libs or not metas:
                self.manual("O APK não traz a libil2cpp.so ou o global-metadata.dat (podem estar num OBB, num pacote de "
                            "assets ou cifrados). Com o jogo aberto, tire os dois da memória e rode o motor na pasta com eles.")
            else:
                pasta = self.dir("unity")
                meta, bins = os.path.join(pasta, "global-metadata.dat"), []

                def tirar():
                    pac.extrair(*metas[0], meta)
                    for z, n in libs[:2]:
                        bins.append(os.path.join(pasta, "" if not bins else n.split("/")[1], "libil2cpp.so"))
                        pac.extrair(z, n, bins[-1])
                    return f"{libs[0][1]} e o metadata em unity/"
                if self.interna("unity-arquivos", "Tirar a libil2cpp.so e o global-metadata.dat", tirar, saida="unity"):
                    self.il2cpp(bins, meta, self.dir("unity/il2cpp"), alvo)
        self.unity_projeto(alvo)

    def apk_unity_mono(self, pac, alvo, base):
        if self.quer("codigo"):
            pasta = self.dir("unity/Managed")
            dlls = pac.achar(lambda n: n.startswith("assets/bin/Data/Managed/") and n.endswith(".dll"))

            def tirar():
                for z, n in dlls:
                    pac.extrair(z, n, seguro(pasta, os.path.basename(n)))
                return f"{len(dlls)} DLLs em unity/Managed/"
            if self.interna("unity-dlls", "Tirar as DLLs do jogo", tirar, saida="unity/Managed"):
                self.ilspy_jogo(pasta)
        self.unity_projeto(alvo)

    def apk_unity(self, pac, alvo, base):
        if self.quer("codigo"):
            self.manual("Jogo Unity sem as DLLs nem o IL2CPP no APK: o código deve estar num OBB ou baixado depois. "
                        "Se tiver o OBB (Android/obb/<pacote>), rode o motor numa pasta com o APK e o OBB.")
        self.unity_projeto(alvo)

    def unity_projeto(self, alvo):
        if self.completo or self.destino in ("projeto", "recursos"):
            self.assetripper(alvo, self.dir("unity/projeto"), principal=self.destino in ("projeto", "recursos"))
        elif self.destino is None:
            self.proximo(SEM_COMPLETO + "roda o AssetRipper (projeto Unity com cenas, imagens, sons e modelos). "
                         "Pode demorar e usar bastante memória.")

    def apk_flutter(self, pac, alvo, base):
        pasta = self.dir("flutter")
        libs = os.path.join(pasta, "lib")

        def tirar():
            app = pac.achar(lambda n: n.startswith("lib/") and n.endswith("/libapp.so"))
            if not app:
                raise Falha("sem libapp.so (o código Dart compilado)")
            abi = app[0][1].split("/")[1]
            pac.extrair(*app[0], os.path.join(libs, "libapp.so"))
            for z, n in pac.achar(lambda n: n == f"lib/{abi}/libflutter.so")[:1]:
                pac.extrair(z, n, os.path.join(libs, "libflutter.so"))
            n = pac.extrair_prefixo("assets/flutter_assets/", os.path.join(pasta, "flutter_assets"))
            return f"libapp.so ({abi}) e {n} arquivos de flutter_assets/"
        ok = self.interna("flutter-arquivos", "Tirar o código Dart compilado e os assets", tirar, saida="flutter", principal=True)
        self.rendeu("recursos", "flutter/flutter_assets")
        if ok and (self.completo or self.destino == "codigo"):
            out = self.dir("flutter/blutter")
            if self.externa("blutter", "Recuperar classes e funções Dart (blutter)", ["blutter", libs, out], precisa=["blutter"], saida=out,
                            rede="o blutter baixa o Dart da versão do app",
                            sucesso=lambda: tem_arquivos(out),
                            dica_falha="Na primeira vez o blutter baixa e compila o Dart da versão do app: precisa de internet."):
                self.rendeu("codigo", "flutter/blutter")
        elif ok and self.destino is None:
            self.proximo(SEM_COMPLETO + "roda o blutter (classes, funções e um script do Frida). Na primeira vez para cada "
                         "versão do Dart ele baixa e compila o Dart: precisa de internet e demora.")

    def apk_hermes(self, pac, alvo, base):
        if not self.quer("codigo"):
            return
        pasta = self.dir("react-native")
        bundle = os.path.join(pasta, "index.android.bundle")
        achado = pac.achar(lambda n: n == "assets/index.android.bundle")
        if self.interna("rn-bundle", "Tirar o bundle do React Native", lambda: pac.extrair(*achado[0], bundle), saida="react-native"):
            self.hermes(bundle, pasta)

    def apk_react_native(self, pac, alvo, base):
        if not self.quer("codigo"):
            return
        pasta = self.dir("react-native")
        achado = pac.achar(lambda n: n == "assets/index.android.bundle")

        def tirar():
            pac.extrair(*achado[0], os.path.join(pasta, "index.android.bundle"))
            return "JavaScript legível em react-native/index.android.bundle"
        if self.interna("rn-bundle", "Tirar o JavaScript do React Native", tirar, saida="react-native", principal=True):
            self.rendeu("codigo", "react-native")

    def apk_godot(self, pac, alvo, base):
        if self.quer("codigo", "recursos", "projeto"):
            self.godot(base)

    def apk_gamemaker(self, pac, alvo, base):
        if not self.quer("codigo", "recursos"):
            return
        dest = os.path.join(self.dir("gamemaker"), "game.droid")
        achado = pac.achar(lambda n: n == "assets/game.droid")
        if self.interna("gm-dados", "Tirar o game.droid", lambda: pac.extrair(*achado[0], dest), saida="gamemaker"):
            self.gamemaker(dest)

    def apk_clickteam(self, pac, alvo, base):
        if self.quer("codigo", "recursos", "projeto"):
            self.clickteam(base, "apk")

    def apk_renpy(self, pac, alvo, base):
        if not self.quer("codigo", "recursos", "projeto"):
            return
        pasta = self.dir("renpy")

        def tirar():
            def sem_x(rel):
                return "/".join(p[2:] if p.startswith("x-") else p for p in rel.split("/"))
            n = pac.extrair_prefixo("assets/", pasta, filtro=lambda r: r.startswith(("x-game/", "x-renpy/")), renomear=sem_x)
            return f"{n} arquivos em renpy/"
        if self.interna("renpy", "Tirar o jogo Ren'Py", tirar, saida="renpy", principal=True):
            self.renpy(pasta, pasta)

    def apk_cordova(self, pac, alvo, base, prefixo="assets/www/"):
        if self.quer("web", "codigo", "recursos") and self.interna(
                "web", "Tirar o app web (HTML/JS)", lambda: f"{pac.extrair_prefixo(prefixo, self.dir('web'))} arquivos em web/", saida="web",
                principal=True):
            for d in ("web", "codigo", "recursos"):
                self.rendeu(d, "web")

    def apk_capacitor(self, pac, alvo, base):
        self.apk_cordova(pac, alvo, base, "assets/public/")

    def apk_xamarin(self, pac, alvo, base):
        if not self.quer("codigo"):
            return
        pasta = self.dir("dotnet")
        fontes = pac.achar(lambda n: (n.startswith("assemblies/") and n.endswith((".dll", ".blob"))) or "/libassemblies." in n
                           or (n.startswith("lib/") and n.endswith(".dll.so")))
        abi = next((n.split("/")[1] for _, n in fontes if n.startswith("lib/")), None)

        def tirar():
            n = 0
            for z, nome in fontes:
                if nome.startswith("lib/") and nome.split("/")[1] != abi:
                    continue
                for dll, dados in formatos.dlls_dotnet(pac.ler(z, nome)):
                    gravar(pasta, dll if dll.lower().endswith(".dll") else dll + ".dll", dados)
                    n += 1
            if not n:
                raise Falha("não achei DLLs .NET no APK (com AOT completo elas podem não vir)")
            return f"{n} DLLs em dotnet/"
        if self.interna("dotnet-dlls", "Tirar as DLLs do app .NET", tirar, saida="dotnet", principal=True):
            self.ilspy_jogo(pasta)

    def apk_kivy(self, pac, alvo, base):
        if not self.quer("codigo", "recursos"):
            return
        pasta = self.dir("python")
        achado = pac.achar(lambda n: n in ("assets/private.tar", "assets/private.mp3") or n.endswith("/libpybundle.so"))
        if not achado:
            return self.manual("App Python (python-for-android) sem o private.tar: o código está em outra parte.")

        def tirar():
            n = 0
            for i, (z, nome) in enumerate(sorted(achado, key=lambda x: not x[1].startswith("assets/"))[:2]):
                tar = os.path.join(self.soltar("tar"), "private.tar")
                pac.extrair(z, nome, tar)
                n += extrair_tar_seguro(tar, os.path.join(pasta, "biblioteca" if i else "app"))
            return f"{n} arquivos em python/"
        if self.interna("python", "Tirar o código Python", tirar, saida="python", principal=True):
            app = os.path.join(pasta, "app")
            self.pycs([p for p in achar_todos(app, ".pyc") if "/_python_bundle/" not in p and "/site-packages/" not in p], app)
            self.rendeu("codigo", "python/app")
            self.rendeu("recursos", "python/app")

    def apk_love(self, pac, alvo, base):
        if not self.quer("codigo", "recursos", "projeto"):
            return
        achado = pac.achar(lambda n: n == "assets/game.love")
        soltos = pac.achar(lambda n: n == "assets/main.lua")
        if not achado and not soltos:
            return self.manual("Jogo LÖVE sem o assets/game.love: o jogo deve estar embutido de outro jeito.")

        def tirar():
            if soltos:
                return f"{pac.extrair_prefixo('assets/', self.dir('love'))} arquivos em love/"
            arq = os.path.join(self.soltar("love"), "game.love")
            pac.extrair(*achado[0], arq)
            return f"{extrair_zip_seguro(arq, self.dir('love'))} arquivos em love/"
        if self.interna("love", "Tirar o jogo LÖVE (Lua)", tirar, saida="love", principal=True):
            for d in ("codigo", "recursos", "projeto"):
                self.rendeu(d, "love")
            self.lua_da_pasta(self.dir("love"))

    def apk_unreal(self, pac, alvo, base):
        if self.quer("recursos"):
            self.paks_do_apk(pac)
        if not self.quer("dumper7"):
            return
        ue = pac.achar(lambda n: n.startswith("lib/arm64-v8a/") and n.endswith(("/libUE4.so", "/libUnreal.so")))
        if not ue:
            return self.manual("Jogo Unreal sem a versão arm64-v8a: o Dumper-7 do motor só trabalha em ARM64.")
        lib, dex = achar("dumper7"), os.path.join(AQUI, "injetor.dex")
        dest = os.path.join(self.dir("dumper7"), self.nome_base() + "-dumper7.apk")

        def injetar():
            for p in pac.zips:
                if p == base:
                    apk.injetar(base, dest, chave(), lib, dex)
                else:
                    apk.refazer(p, os.path.join(self.dir("dumper7"), os.path.basename(p)), chave())
            return "Dumper-7 dentro do jogo, em dumper7/"
        if self.interna("dumper7", "Pôr o Dumper-7 no jogo Unreal", injetar, saida="dumper7", precisa=["dumper7"], principal=True):
            self.saiu("dumper7", dest)
            self.proximo("Para ter o SDK do jogo (classes, offsets e .usmap): desinstale o original, instale o APK de dumper7/, abra o jogo e "
                         "espere entrar numa partida. O resultado aparece em Download/Dumper-7/<pacote>/ do celular. Os .pak e .utoc "
                         "abrem na Mesa: ponha esse .usmap na pasta deles.")
            if len(pac.zips) > 1:
                self.proximo("O jogo veio dividido: instale todos os APKs de dumper7/ de uma vez (SAI).")

    def paks_do_apk(self, pac):
        """Os .pak do jogo Unreal: soltos em assets/, ou num OBB (que é um zip) dentro do APK ou ao lado dele."""
        pasta = self.dir("unreal/paks")

        def tirar():
            dos_dados = (".pak", ".utoc", ".ucas")
            n = pac.extrair_prefixo("", pasta, lambda n: n.lower().endswith(dos_dados), os.path.basename)
            obbs = achar_todos(os.path.join(self.saida, "apks", "obb"), ".obb")
            for i, (z, nome) in enumerate(pac.achar(lambda n: re.search(r"\.obb(\.png)?$", n))):
                obbs.append(os.path.join(self.soltar("obb"), f"{i}.obb"))
                pac.extrair(z, nome, obbs[-1])
            for o in obbs:
                if zipfile.is_zipfile(o):
                    n += extrair_zip_seguro(o, pasta, lambda n: n.lower().endswith(dos_dados), os.path.basename)
            if not n:
                raise Pulada("sem .pak aqui: o jogo baixa os dados ao abrir, ou eles vêm num OBB à parte")
            return f"{n} pacotes em unreal/paks/"
        if self.interna("paks", "Separar os dados do jogo Unreal", tirar, saida=pasta):
            self.unreal(achar_todos(pasta, ".pak"))

    def apk_cocos(self, pac, alvo, base):
        if not self.quer("codigo", "recursos"):
            return
        cifrados = (".luac", ".jsc", ".lua", ".js")
        pasta = self.dir("cocos")
        scripts = pac.achar(lambda n: n.startswith("assets/") and n.lower().endswith(cifrados))
        libs = pac.achar(lambda n: n.startswith("lib/") and re.search(r"/lib(cocos\w*|game|MyGame|main|js|hellolua|hellocpp|cc)\.so$", n)) or \
            sorted(pac.achar(lambda n: n.startswith("lib/") and n.endswith(".so")), key=lambda x: -pac.tamanho(*x))
        amostras = {}
        for z, n in scripts:
            d = pac.ler(z, n)
            if len(d) > 16 and b"\0" in d[:4096] or not d[:200].isascii():
                amostras[z, n] = d
        self.rendeu("codigo", "cocos")

        def abrir():
            if not scripts:
                raise Falha("não achei scripts em assets/")
            sinal = formatos.sinal_comum([d[:64] for d in amostras.values()]) if amostras else b""
            certa = None
            if amostras:
                menor = min(amostras.values(), key=len)
                abi = libs[0][1].split("/")[1] if libs else ""
                for z, n in [x for x in libs if f"/{abi}/" in x[1]][:3]:
                    for c in formatos.chaves_xxtea(pac.ler(z, n), sinal):
                        if formatos.xxtea_abrir(menor[len(sinal):], c) is not None:
                            certa = c
                            break
                    if certa:
                        break
                if certa is None:
                    raise Falha("a chave dos scripts não está à vista na biblioteca do jogo")
            n = 0
            for z, nome in scripts:
                d = amostras.get((z, nome))
                if d is None:
                    d = pac.ler(z, nome)
                else:
                    d = formatos.xxtea_abrir(d[len(sinal):], certa)
                    if d is None:
                        continue
                    if d[:2] == b"\x1f\x8b":
                        d = gzip.decompress(d)
                rel = nome[7:]
                gravar(pasta, rel[:-1] if rel.endswith((".luac", ".jsc")) and d[:1] != b"\x1b" and b"\0" not in d[:200] else rel, d)
                n += 1
            return f"{n} scripts em cocos/" + (f", abertos com a chave {certa.decode('latin-1')!r} achada na biblioteca" if certa else "")
        if self.interna("cocos", "Abrir os scripts do Cocos2d-x (XXTEA)", abrir, saida="cocos", principal=True):
            self.lua_da_pasta(pasta)
        else:
            self.manual("Os scripts do Cocos2d-x estão cifrados de um jeito que o motor não abre. A chave é montada pelo código nativo: "
                        "procure por xxtea na biblioteca com o Ghidra.")

    # ── reempacotar ──

    def reempacotar(self, base, partes):
        if self.refazer:
            return self.montar_apk(editado=False)
        return self.so_assinar(base) if self.destino == "apk" else None

    def montar_apk(self, editado):
        """Monta e assina o que está em apktool/. EDITADO: a pasta foi mexida, então nada pode voltar ao original."""
        r = self.refazer
        orig, base = os.path.join(self.saida, r["pasta"]), r["base"]
        pasta = self.dir("reempacotado")
        dest = os.path.join(pasta, r["nome"] + "-reempacotado.apk")
        aapt2 = achar("aapt2")

        def montar(de=orig, nome="apktool-b", ambiente=None):
            if os.path.exists(dest):
                os.remove(dest)
            return self.externa(nome, "Reempacotar o APK (apktool b)", ["apktool", "b", "-f", "-o", dest, de] + (["--aapt", aapt2] if aapt2 else []),
                                precisa=["apktool", "aapt2"], cwd=self.saida, saida=pasta, sucesso=lambda: provas.montado(dest, base),
                                principal=self.destino == "apk", ambiente=ambiente)

        def sem_cifrao():
            return self.interna("cifrao", "Renomear os recursos $ para o aapt2 do SDK",
                                lambda: f"{renomear_cifrao(orig)} recursos renomeados em {r['pasta']}/res/", saida=orig) and montar(nome="apktool-b-cifrao")

        def dividir():
            return self.interna("dividir", "Dividir o código em mais um .dex", lambda: dividir_smali(orig), saida=orig) and \
                montar(nome="apktool-b-dividido")

        def recursos_crus():
            return bool(self.abrir_apk_cru(base)) and montar(os.path.join(self.saida, "apktool-cru"), "apktool-b-cru")

        def original():
            return self.interna("copiar", "Copiar o APK original e assinar", lambda: apk.refazer(base, dest, chave()), saida=pasta)
        pilha = {"JAVA_TOOL_OPTIONS": lambda: f"-Xmx{self.esforco.heap()}m -Xss8m"}
        rota = self.resolver("remontar", [
            Rota("normal", "montar como está", montar, 2),
            Rota("cifrao", "renomear os recursos com $", sem_cifrao, -0.5, {"recurso_cifrao": 1.2},
                 serve=any(a.startswith("$") for _, _, fs in os.walk(os.path.join(orig, "res")) for a in fs)),
            Rota("dividir", "dividir o código em mais um .dex", dividir, -1, {"limite_metodos": 1.2}),
            Rota("memoria", "dar mais memória ao Java", lambda: montar(nome="apktool-b-memoria", ambiente=pilha), -1, {"memoria": 1}),
            Rota("recursos-crus", "manter os recursos originais em binário", recursos_crus, -1,
                 {"recurso_invalido": 1, "recurso_corrompido": 1, "framework": 0.8, "recurso_cifrao": 0.4}, serve=not editado),
            Rota("original", "assinar o APK original sem remontar", original, -3, {"protegido": 0.4, "smali": 0.4, "interno": 0.3},
                 serve=not editado, ultimo=True),
        ])
        if not rota:
            if editado:
                self.manual(CORRIGIR)
            return None
        if rota != "original":
            for p in r["partes"]:
                shutil.copy(p, os.path.join(pasta, os.path.basename(p)))
            if not self.assinar(pasta, dest):
                return None
        else:
            self.proximo("Este APK não aceitou ser remontado: o de reempacotado/ é o original com assinatura nova.")
        if rota == "original" and r["partes"]:
            self.interna("partes", "Assinar as outras partes", lambda: [apk.refazer(p, os.path.join(pasta, os.path.basename(p)), chave())
                                                                        for p in r["partes"]] and None)
        self.saiu("apk", dest)
        if r["partes"]:
            self.proximo("Os APKs em reempacotado/ foram assinados juntos: instale todos de uma vez com um instalador de APKs divididos (SAI).")
        self.proximo("O APK reempacotado usa outra assinatura: desinstale o original antes de instalar.")
        return dest

    def abrir_apk_cru(self, base):
        out = os.path.join(self.saida, "apktool-cru")
        return self.externa("apktool-recursos-crus", "Abrir de novo sem decodificar os recursos", ["apktool", "d", "-f", "--no-res", "-o", out, base],
                            precisa=["apktool"], cwd=self.saida, saida=out, principal=False,
                            sucesso=lambda: os.path.isfile(os.path.join(out, "apktool.yml")))

    def assinar(self, pasta, dest):
        za = achar("zipalign")

        def uber():
            return self.externa("assinar", "Alinhar e assinar (uber-apk-signer)", ["uber-apk-signer", "-a", pasta, "--allowResign", "--overwrite"] +
                                (["--zipAlignPath", za] if za else ["--skipZipAlign"]), precisa=["uber-apk-signer"], saida=pasta,
                                principal=False, sucesso=lambda: apk.assinado(dest), resumo_ok=lambda: f"{os.path.basename(dest)} assinado")

        def proprio():
            def f():
                for a in sorted(os.listdir(pasta)):
                    if a.lower().endswith(".apk"):
                        apk.refazer(os.path.join(pasta, a), os.path.join(pasta, a), chave())
                return "assinado com a chave deste aparelho"
            return self.interna("assinar-aqui", "Alinhar e assinar (motor)", f, saida=pasta)
        return self.resolver("assinar", [Rota("uber", "o uber-apk-signer", uber, 2),
                                         Rota("motor", "o assinador do motor", proprio, 0, {"assinatura": 1, "memoria": 1, "ferramenta": 1})])

    def so_assinar(self, base):
        """O mesmo APK, só com assinatura nova: para o que veio dividido ou sem assinar."""
        dest = os.path.join(self.dir("pronto"), self.nome_base() + ".apk")
        if self.falando:
            self.assinado(base, "apk")
        elif self.interna("assinar-aqui", "Assinar o APK", lambda: apk.refazer(base, dest, chave()), saida=dest, principal=True):
            self.saiu("apk", dest)

    def assinado(self, base, destino):
        """Entrega BASE, que saiu daqui já assinado."""
        dest = os.path.join(self.dir("pronto"), self.nome_base() + ".apk")
        shutil.copyfile(base, dest)
        self.saiu(destino, dest)
        self.proximo("O APK usa outra assinatura: desinstale o original antes de instalar.")

    def clonar_app(self, base, partes=()):
        """O mesmo app com outro nome de pacote, para instalar ao lado do original."""
        if len(partes) > 1:
            self.proximo(f"O app veio em {len(partes)} partes, e para clonar elas têm de virar uma só: {dica_ferramenta('juntar-apks')}.", manual=True)
            return
        r, pasta = {}, self.dir("pronto")

        def fazer():
            meio = os.path.join(self.soltar("clone"), "clone.apk")
            r.update(clone.clonar(base, meio, chave(), dizer=lambda t: self.dizer("    | " + t)))
            r["dest"] = os.path.join(pasta, nome_arquivo(r["rotulo"]) + ".apk")
            shutil.move(meio, r["dest"])
            return f"{r['velho']} virou {r['novo']}: {r['textos']} textos no código e nos recursos, {r['autoridades']} nomes que só um app pode ter"
        if not self.interna("clone", "Clonar o aplicativo", fazer, saida="pronto", principal=True):
            return
        self.saiu("clone", r["dest"])
        for t in r["avisos"]:
            self.proximo(t)
        obb = os.path.join(self.saida, "apks", "obb")
        if os.path.isdir(obb):  # os dados grandes também levam o nome do pacote
            novo = os.path.join(pasta, "obb", r["novo"])
            os.makedirs(novo, exist_ok=True)
            for a in os.listdir(obb):
                shutil.move(os.path.join(obb, a), os.path.join(novo, a.replace(r["velho"], r["novo"])))
            self.proximo(f"O app traz dados à parte (OBB): copie a pasta pronto/obb/{r['novo']} para Android/obb no celular.")

    # ── AAB, IPA, JAR, DEX ──

    def r_aab(self, alvo, ident, prof):
        if self.quer("codigo"):
            self.java(alvo)
        if not self.quer("apk", "recursos", "clone", "traduz"):
            return
        junto = os.path.join(self.dir("apk-junto"), self.nome_base() + ".apk")

        def aapt2():
            proto = os.path.join(self.soltar("aab"), "proto.apk")
            return self.interna("aab", "Tirar os módulos do AAB", lambda: aab_em_proto(alvo, proto)) and self.externa(
                "aapt2", "Passar o AAB para APK (aapt2)", ["aapt2", "convert", "--output-format", "binary", "-o", junto, proto], precisa=["aapt2"],
                principal=True, sucesso=lambda: zipfile.is_zipfile(junto))

        def bundletool():
            sol = self.soltar("bundletool")
            pac = os.path.join(sol, "u.apks")
            return self.externa("bundletool", "Passar o AAB para APK (bundletool)", ["bundletool", "build-apks", "--mode=universal", f"--bundle={alvo}",
                                f"--output={pac}"] + ([f"--aapt2={achar('aapt2')}"] if achar("aapt2") else []), precisa=["bundletool"], principal=True,
                                sucesso=lambda: zipfile.is_zipfile(pac)) and bool(extrair_zip_seguro(pac, os.path.dirname(junto), lambda n: n == "universal.apk",
                                                                                                    lambda n: os.path.basename(junto)))
        if self.resolver("aab", [Rota("aapt2", "o aapt2", aapt2, 2), Rota("bundletool", "o bundletool", bundletool, 0, {"interno": 0.5, "versao": 0.8})]):
            if self.lingua:
                junto = self.apk_traduzido(junto)
            if self.quer("recursos"):
                self.abrir_apk(junto)
            if self.quer("apk"):
                self.so_assinar(junto)
            if self.destino == "clone":
                self.clonar_app(junto)
            if self.destino == "traduz" and self.falando:
                self.assinado(junto, "traduz")

    def r_ipa(self, alvo, ident, prof):
        pasta = self.dir("ipa")
        if not self.interna("ipa", "Abrir o IPA", lambda: f"{extrair_zip_seguro(alvo, pasta)} arquivos em ipa/", saida="ipa", principal=True):
            return
        self.rendeu("recursos", "ipa")
        payload = os.path.join(pasta, "Payload")
        apps = [os.path.join(payload, a) for a in os.listdir(payload) if a.endswith(".app")] if os.path.isdir(payload) else []
        if not apps:
            return self.manual("O IPA não tem Payload/*.app.")
        app, info = apps[0], {}

        def ler_info():
            with open(os.path.join(app, "Info.plist"), "rb") as f:
                info.update(plistlib.load(f))
            cif = info["_cifrado"] = macho_cifrado(os.path.join(app, info.get("CFBundleExecutable", "")))
            linhas = [f"{k}: {info.get(k)}" for k in ("CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName", "CFBundleShortVersionString",
                                                      "MinimumOSVersion")]
            linhas.append("Executável cifrado (FairPlay): " + {True: "sim", False: "não", None: "?"}[cif])
            with open(os.path.join(self.saida, "info.txt"), "w") as f:
                f.write("\n".join(linhas) + "\n")
            return f"{info.get('CFBundleIdentifier')}, {'cifrado' if cif else 'sem cifra'}"
        self.interna("ipa-info", "Ler o Info.plist e a cifra", ler_info, saida="info.txt")
        if self.quer("recursos"):
            cars = achar_todos(app, ".car")
            if cars:
                self.imagens_car(cars, self.dir("imagens"), principal=False)
            icones = self.dir("icones")
            ficha = os.path.join(self.saida, "ficha.json")
            self.externa("ipa-parser", "Ficha e ícones do app (ipa-parser)", ["ipa-parser", "-f", alvo, "-p", "-o", ficha, "--icon-dir", icones],
                         precisa=["ipa-parser"], saida=icones, principal=False, sucesso=lambda: os.path.isfile(ficha),
                         resumo_ok=lambda: "ficha.json" + (f" e {contar_arquivos(icones)} ícones em icones/" if tem_arquivos(icones) else ""))
            if ident["motor_jogo"] == "clickteam":
                self.clickteam_ios(alvo, app)
        if not self.quer("codigo"):
            return
        if info.get("_cifrado"):
            self.manual("O executável do app está cifrado (FairPlay, de toda compra da App Store). Decifre num iPhone com jailbreak "
                        "(ipadecrypt, fairplay-decrypt) e rode o motor no IPA decifrado.")
        uf = os.path.join(app, "Frameworks", "UnityFramework.framework", "UnityFramework")
        meta = os.path.join(app, "Data", "Managed", "Metadata", "global-metadata.dat")
        if os.path.isfile(uf) and os.path.isfile(meta):
            if macho_cifrado(uf):
                self.manual("O UnityFramework está cifrado: decifre o IPA antes do Il2CppDumper.")
            else:
                self.il2cpp([uf], meta, self.dir("unity/il2cpp"))
        bundle = os.path.join(app, "main.jsbundle")
        if os.path.isfile(bundle):
            if ler_cabeca(bundle, 8) == HERMES_MAGIC:
                self.hermes(bundle, self.dir("react-native"))
            else:
                self.proximo("ipa/Payload/*.app/main.jsbundle é o JavaScript do app, já legível.")
        if os.path.isdir(os.path.join(app, "Frameworks", "App.framework")):
            self.manual("App Flutter de iOS: o código Dart fica em Frameworks/App.framework/App; o blutter da bancada só trabalha com o Android.")
        exe = os.path.join(app, info.get("CFBundleExecutable") or "?")
        if info.get("_cifrado") is False and os.path.isfile(exe) and (self.completo or self.destino == "codigo"):
            self.nativo_em_c(exe)

    def r_jar(self, alvo, ident, prof):
        self.java(alvo, "Código Java (jadx)", recursos=True)
        self.rendeu("recursos", "java/resources")

    def r_dex(self, alvo, ident, prof):
        self.java(alvo)

    # ── motores de PC e dados de jogo ──

    def r_love(self, alvo, ident, prof):
        self.abrir_love(alvo)
        self.jogo_em_apk(alvo)

    def abrir_love(self, alvo):
        if self.quer("codigo", "recursos", "projeto") and self.interna(
                "love", "Extrair o jogo LÖVE (Lua)", lambda: f"{extrair_zip_seguro(alvo, self.dir('love'))} arquivos; o código .lua já é legível",
                saida="love", principal=True):
            for d in ("codigo", "recursos", "projeto"):
                self.rendeu(d, "love")
            self.lua_da_pasta(self.dir("love"))

    def r_godot(self, alvo, ident, prof):
        if self.quer("codigo", "recursos", "projeto"):
            self.godot(alvo)
        self.jogo_em_apk(alvo)

    def r_swf(self, alvo, ident, prof):
        pasta = self.dir("swf")
        if self.quer("codigo", "recursos"):
            if self.interna("swf", "Imagens, sons e ActionScript do SWF", lambda: "{} recursos em swf/ ({} quadros)".format(
                    *formatos.recursos_swf(alvo, pasta)), saida="swf", principal=True):
                self.rendeu("recursos", "swf")
        if self.quer("codigo"):
            out = self.dir("actionscript")
            if self.externa("ffdec", "ActionScript legível (FFDec)", ["ffdec", "-cli", "-format", "script:as", "-export", "script", out, alvo],
                            precisa=["ffdec"], saida=out, sucesso=lambda: tem_arquivos(out, ".as"), principal=self.destino == "codigo",
                            resumo_ok=lambda: f"{contar_arquivos(out, '.as')} arquivos .as", aceita_rc=True,
                            dica_falha="Um SWF só com desenho não tem ActionScript."):
                self.rendeu("codigo", "actionscript")
        if self.quer("recursos"):
            quadros = self.dir("swf/quadros")
            self.externa("ruffle", "Quadros em PNG (Ruffle)", ["ruffle-exporter", "--frames", "10", alvo, quadros], precisa=["ruffle-exporter"],
                         saida=quadros, sucesso=lambda: tem_arquivos(quadros, ".png"), principal=False)
        self.jogo_em_apk(alvo)

    def r_html(self, alvo, ident, prof):
        self.jogo_em_apk(alvo)

    def r_asar(self, alvo, ident, prof):
        pasta = self.dir("app")

        def abrir():
            formatos.abrir_asar(alvo, lambda n, d: gravar(pasta, n, d))
            return f"{contar_arquivos(pasta)} arquivos em app/"
        if self.interna("asar", "Abrir o app.asar", abrir, saida="app", principal=True):
            self.rendeu("codigo", "app")
            self.rendeu("recursos", "app")
            self.jogo_em_apk(pasta)

    def r_rpa(self, alvo, ident, prof):
        pasta = self.dir("renpy")
        if self.interna("rpa", "Extrair o .rpa (Ren'Py)", lambda: f"{formatos.extrair_rpa(alvo, pasta)} arquivos em renpy/", saida="renpy", principal=True):
            self.renpy(pasta, pasta)

    def r_rpyc(self, alvo, ident, prof):
        self.rpycs([alvo], os.path.dirname(alvo))

    def renpy(self, origem, pasta):
        """Abre os .rpa e descompila os .rpyc de ORIGEM para PASTA (que pode ser a mesma)."""
        for a in achar_todos(origem, ".rpa"):
            rel = os.path.dirname(os.path.relpath(a, origem))
            self.interna("rpa", f"Extrair {os.path.relpath(a, origem)}", lambda a=a, d=os.path.join(pasta, rel):
                         f"{formatos.extrair_rpa(a, d)} arquivos", saida=os.path.join(pasta, rel), principal=True)
        self.rendeu("recursos", pasta)
        self.rendeu("codigo", pasta)
        if self.quer("codigo", "projeto"):
            for raiz in dict.fromkeys((origem, pasta)):
                rs = [p for p in achar_todos(raiz, ".rpyc", ".rpymc") if not os.path.exists(p[:-1]) and "/renpy/common/" not in p]
                if rs:
                    self.rpycs(rs, raiz)
                    break
        self.rendeu("projeto", pasta)

    def rpycs(self, arqs, raiz):
        sol = os.path.join(self.saida, "renpy", "codigo")
        for a in arqs:  # em cópias: o unrpyc escreve ao lado do .rpyc
            d = os.path.join(sol, os.path.relpath(a, raiz))
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy(a, d)
        copias = achar_todos(sol, ".rpyc", ".rpymc")
        if self.externa("unrpyc", "Scripts do Ren'Py legíveis (unrpyc)", ["unrpyc", "--clobber", sol], precisa=["unrpyc"], saida=sol, principal=True,
                        sucesso=lambda: tem_arquivos(sol, ".rpy") or tem_arquivos(sol, ".rpym"), aceita_rc=True,
                        resumo_ok=lambda: f"{len(achar_todos(sol, '.rpy', '.rpym'))} de {len(copias)} scripts em renpy/codigo/"):
            for c in copias:
                os.remove(c)
            self.rendeu("codigo", "renpy/codigo")

    def r_pyc(self, alvo, ident, prof):
        self.pycs([alvo], os.path.dirname(alvo))

    def pycs(self, arqs, raiz, principal=True):
        """Python legível dos .pyc; o que o pycdc não consegue fica como bytecode legível."""
        if not arqs or not self.quer("codigo"):
            return None
        out = self.dir("python-codigo")

        def passar(programa, a, g):
            r = subprocess.run([achar(programa), a], capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
            g.write(f"== {programa} {os.path.relpath(a, raiz)} ({r.returncode})\n".encode() + r.stderr[-2000:])
            return r.stdout if r.returncode == 0 and r.stdout.strip() else None

        def rodar(programa, ext):
            def f(log):
                partes, bytecode = [], 0
                bons = 0
                with open(log, "ab") as g:
                    for a in arqs[:3000]:
                        t = passar(programa, a, g)
                        inteiro = t is not None and b"# WARNING: Decompyle incomplete" not in t
                        if t is not None:
                            gravar(out, os.path.relpath(a, raiz)[:-4] + ("" if inteiro else "-incompleto") + ext, t)
                        bons += inteiro
                        if not inteiro:
                            partes.append(a)
                    if not bons:
                        raise Falha(f"o {programa} não conseguiu ler nenhum dos {len(arqs)} arquivos")
                    if programa == "pycdc" and achar("pycdas"):  # o que faltou, ao lado, em bytecode legível
                        for a in partes:
                            t = passar("pycdas", a, g)
                            if t is not None:
                                gravar(out, os.path.relpath(a, raiz)[:-4] + "-bytecode.txt", t)
                                bytecode += 1
                return f"{bons} de {len(arqs)} arquivos em python-codigo/" + (f"; {bytecode} em bytecode legível" if bytecode else "")
            return self.interna(programa, f"Python legível ({programa})", f, saida=out, principal=principal, precisa=[programa], com_log=True)
        r = self.resolver("pyc", [Rota("pycdc", "o pycdc", lambda: rodar("pycdc", ".py"), 2),
                                  Rota("pycdas", "só o bytecode, legível", lambda: rodar("pycdas", ".txt"), 0, {"versao": 1, "interno": 0.5}, ultimo=True)])
        if r:
            self.rendeu("codigo", "python-codigo")
        return r

    def r_pyinstaller(self, alvo, ident, prof):
        pasta = self.dir("python")
        r = {}

        def abrir():
            r.update(formatos.pyinstaller(alvo, lambda n, d: gravar(pasta, n, d)))
            r["dele"] = modulos_do_programa(os.path.join(pasta, "modulos"))
            return f"Python {r['python'][0]}.{r['python'][1]}: {len(r['scripts'])} scripts do programa e {r['modulos']} módulos em python/"
        if not self.interna("pyinstaller", "Abrir o programa do PyInstaller", abrir, saida="python", principal=True):
            return
        self.rendeu("recursos", "python/arquivos")
        self.rendeu("codigo", "python")
        dele = r["dele"] if self.completo else r["dele"][:600]
        self.pycs([os.path.join(pasta, s) for s in r["scripts"]] + dele, pasta)
        if len(dele) < len(r["dele"]):
            self.proximo(f"Ficaram {len(r['dele']) - len(dele)} módulos de pacotes grandes sem descompilar: a opção Completo passa por todos.")
        if r["cifrado"]:
            self.manual("Os módulos estão cifrados com a opção --key do PyInstaller. A chave fica em python/pyimod00_crypto_key.pyc.")

    def r_gamemaker(self, alvo, ident, prof):
        self.gamemaker(alvo)

    def gamemaker(self, dados):
        out = self.dir("gamemaker/dump")

        def dump(*opcoes, nome="undertalemodcli"):
            return self.externa(nome, "Código, textos e imagens do GameMaker (UndertaleModCli)", ["undertalemodcli", "dump", dados, "-o", out, *opcoes],
                                precisa=["undertalemodcli"], saida=out, sucesso=lambda: tem_arquivos(out),
                                resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em gamemaker/dump/")
        r = self.resolver("gamemaker", [
            Rota("tudo", "código, textos e imagens", lambda: dump("-c", "UMT_DUMP_ALL", "-s", "-t"), 2),
            Rota("recursos", "só textos e imagens (jogos YYC não trazem o código)", lambda: dump("-s", "-t", nome="undertalemodcli-recursos"), 0,
                 {"nao_achou": 1, "interno": 0.6, "memoria": 0.4}, ultimo=True),
            Rota("garimpar", "procurar as imagens e os sons direto no arquivo", lambda: self.garimpar(dados, out), -1,
                 {"versao": 1, "entrada": 0.8, "interno": 0.5, "ferramenta": 1}, ultimo=True),
        ])
        if r == "recursos":
            self.proximo("O jogo foi compilado com o YYC: o código virou C++ nativo e não está no data.win.")
        self.rendeu("recursos", "gamemaker/dump")
        self.rendeu("codigo", "gamemaker/dump")

    def r_clickteam(self, alvo, ident, prof):
        self.clickteam(alvo, "exe" if alvo.lower().endswith(".exe") else "ccn")

    def clickteam(self, jogo, tipo):
        pasta = self.dir("clickteam")
        dumps = os.path.join(pasta, "Dumps")

        def ctfak(forca, nome="ctfak"):
            return self.externa(nome, "Recursos do jogo Clickteam (CTFAK 2.0)", ["ctfak", "-path", jogo, "-parameters", "", "-tool", "Dump Everything",
                                "-closeonfinish"] + (["-forcetype", forca] if forca else []), precisa=["ctfak"], saida=pasta,
                                sucesso=lambda: tem_arquivos(dumps), resumo_ok=lambda: f"{contar_arquivos(dumps)} arquivos em clickteam/Dumps/")
        forca = None if tipo == "apk" else tipo
        r = self.resolver("clickteam", [
            Rota("ctfak2", "o CTFAK 2.0", lambda: ctfak(forca), 2),
            Rota("ctfak2-sozinho", "o CTFAK 2.0 descobrindo o tipo", lambda: ctfak(None, "ctfak-tipo"), 0, {"entrada": 1, "nao_achou": 0.6}, serve=bool(forca)),
            Rota("ctfak1", "o CTFAK 1", lambda: self.externa("ctfak1", "Recursos do jogo Clickteam (CTFAK 1)", ["ctfak1", jogo], precisa=["ctfak1"], saida=pasta,
                                                           sucesso=lambda: tem_arquivos(dumps)), -0.5, {"versao": 1, "interno": 0.8}),
            Rota("anaconda", "o Anaconda, para jogos antigos", lambda: self.anaconda(jogo), -1, {"versao": 1, "entrada": 0.6}, serve=tipo != "apk"),
            Rota("pbdump", "o pbdump, dos jogos de iPhone", lambda: self.clickteam_ios(jogo), 3 if jogo.lower().endswith(".cci") else -1,
                 {"entrada": 0.8, "versao": 0.6}, serve=jogo.lower().endswith((".cci", ".ccn"))),
        ])
        self.rendeu("recursos", "clickteam")
        if r in ("ctfak2", "ctfak2-sozinho") and self.quer("projeto", "codigo"):
            self.externa("ctfak-mfa", "Projeto editável .mfa (CTFAK 2.0)", ["ctfak", "-path", jogo, "-parameters", "", "-tool", "Export as MFA",
                         "-closeonfinish"] + (["-forcetype", forca] if forca else []), precisa=["ctfak"], saida=pasta, sucesso=lambda: tem_arquivos(pasta, ".mfa"),
                         principal=self.destino == "projeto", dica_falha="Nem todo jogo exporta para .mfa; os recursos da etapa anterior continuam valendo.")
        if tem_arquivos(pasta, ".mfa"):
            self.rendeu("projeto", *[self.rel(p) for p in achar_todos(pasta, ".mfa")])
            self.rendeu("codigo", *[self.rel(p) for p in achar_todos(pasta, ".mfa")])
            self.proximo("O .mfa abre no Clickteam Fusion 2.5 (Windows); para portar, o nuclearrt usa a exportação desse editor.")
        if self.completo and tipo != "apk" and r != "anaconda":
            self.anaconda(jogo, principal=False)

    def anaconda(self, jogo, principal=True):
        out = self.dir("clickteam/anaconda")
        return self.externa("anaconda", "Descompilação clássica (Anaconda)", ["anaconda-decompile", jogo, out], precisa=["anaconda-decompile"], saida=out,
                            sucesso=lambda: tem_arquivos(out), principal=principal, dica_falha="O Anaconda só entende jogos antigos (MMF 1.5/2.0).")

    def godot(self, jogo):
        out = self.dir("godot")

        def gdre():
            return self.externa("gdre", "Recuperar o projeto Godot (gdre-tools)", ["gdre-tools", f"--recover={jogo}", f"--output={out}"],
                                precisa=["gdre-tools"], saida=out, sucesso=lambda: tem_arquivos(out), resumo_ok=lambda: f"{contar_arquivos(out)} arquivos "
                                "em godot/" + ("" if os.path.isfile(os.path.join(out, "project.godot")) else " (sem project.godot)"))

        def proprio():
            def f():
                pck = jogo
                if zipfile.is_zipfile(jogo) and ler_cabeca(jogo, 2) == b"PK":  # APK: os arquivos soltos em assets/ já são o jogo
                    n = extrair_zip_seguro(jogo, out, lambda n: n.startswith("assets/"), lambda n: n[7:])
                    return f"{n} arquivos em godot/ (como estão no jogo)"
                k = formatos.Pck(pck)
                for n in k.arquivos:
                    gravar(out, n, k.ler(n))
                return f"{len(k.arquivos)} arquivos em godot/ (como estão no jogo)"
            return self.interna("pck", "Abrir o .pck direto", f, saida=out, principal=True)
        if not self.resolver("godot", [Rota("gdre", "o gdre-tools", gdre, 2),
                                       Rota("motor", "o leitor de .pck do motor", proprio, 0, {"versao": 1, "interno": 0.7, "ferramenta": 1}, ultimo=True)]):
            self.trancado("Se o .pck estiver cifrado, só abre com a chave do desenvolvedor: gdre-tools --recover=ARQUIVO --key=CHAVE.")
        for d in ("projeto", "codigo", "recursos"):
            self.rendeu(d, "godot")

    def r_hermes(self, alvo, ident, prof):
        self.hermes(alvo, self.dir("react-native"))

    def hermes(self, bundle, pasta):
        def passar(programa, saida, titulo, nome):
            js = os.path.join(pasta, saida)
            return self.externa(nome, titulo, [python3(), os.path.join(HERMES_DEC, programa), bundle, js], precisa=["hermes-dec"], saida=pasta,
                                sucesso=lambda: os.path.isfile(js) and os.path.getsize(js) > 0,
                                resumo_ok=lambda: f"{saida} ({tamanho_legivel(os.path.getsize(js))})")
        self.resolver("hermes", [
            Rota("js", "descompilar para JavaScript", lambda: passar("hbc-decompiler", "index.js", "Descompilar o bytecode Hermes (hermes-dec)", "hermes-dec"), 2),
            Rota("hasm", "desmontar em instruções", lambda: passar("hbc-disassembler", "index.hasm", "Desmontar o bytecode Hermes (hermes-dec)", "hermes-dis"), 0,
                 {"interno": 1, "versao": 0.6, "memoria": 0.6}, ultimo=True),
        ])
        self.rendeu("codigo", self.rel(pasta))

    # ── .NET e Unity ──

    def il2cpp(self, bins, meta, out, jogo=None):
        def dump(binario=bins[0], m=meta, nome="il2cppdumper"):
            return self.externa(nome, "Dump do IL2CPP (Il2CppDumper)", ["il2cppdumper", binario, m, out], precisa=["il2cppdumper"], saida=out, aceita_rc=True,
                                sucesso=lambda: os.path.isfile(os.path.join(out, "dump.cs")),
                                resumo_ok=lambda: "dump.cs, script.json, il2cpp.h e DummyDll/ em " + self.rel(out))

        def decifrar():
            novo = os.path.join(os.path.dirname(out), "global-metadata-aberto.dat")

            def f():
                r = formatos.desembrulhar(ler(meta))
                if not r or r[2] != "metadata do Unity":
                    raise Falha("o metadata está cifrado e não é uma cifra simples")
                gravar(os.path.dirname(novo), os.path.basename(novo), r[1])
                return r[0]
            return self.interna("metadata", "Procurar o metadata por trás da cifra", f) and dump(m=novo, nome="il2cppdumper-aberto")

        def cpp2il():
            pasta = self.dir("unity/cpp2il")
            return self.externa("cpp2il", "C# reconstruído (Cpp2IL)", ["cpp2il", "--game-path", jogo, "--output-as", "diffable-cs", "--output-to", pasta],
                                precisa=["cpp2il"], saida=pasta, sucesso=lambda: tem_arquivos(pasta, ".cs"), principal=False)
        r = self.resolver("il2cpp", [
            Rota("normal", "os arquivos como vieram", dump, 2),
            Rota("decifrar", "procurar o metadata por trás da cifra", decifrar, 1 if ler_cabeca(meta, 4) != b"\xaf\x1b\xb1\xfa" else -1,
                 {"metadata_cifrado": 1.2, "entrada": 0.5}, serve=ler_cabeca(meta, 4) != b"\xaf\x1b\xb1\xfa"),
            Rota("outra-abi", "a biblioteca da outra arquitetura", lambda: dump(bins[1], nome="il2cppdumper-abi"), -1,
                 {"protegido": 0.8, "nao_achou": 0.8, "interno": 0.5}, serve=len(bins) > 1),
            Rota("cpp2il", "o Cpp2IL", cpp2il, -1, {"versao": 1, "interno": 0.8, "nao_achou": 0.5}, serve=bool(jogo)),
        ])
        if not r:
            self.manual("O IL2CPP não abriu. Se o metadata estiver cifrado ou protegido, tire o global-metadata.dat da memória com o jogo rodando "
                        "e rode o motor na pasta com ele e a libil2cpp.so.")
        elif self.completo and jogo and r != "cpp2il":
            cpp2il()
        self.rendeu("codigo", self.rel(out), "unity/cpp2il")

    def r_pe_dotnet(self, alvo, ident, prof):
        if self.ilspy(alvo, self.dir("csharp"), "csharp"):
            self.proximo("O projeto em csharp/ abre no Visual Studio ou no dotnet da bancada: dotnet build csharp.")

    def ilspy(self, dll, out, rotulo, principal=True):
        self.rendeu("codigo", "csharp")
        self.rendeu("projeto", "csharp")

        def rodar(*extra, nome=""):
            return self.externa("ilspy-" + rotulo + nome, f"C# de {os.path.basename(dll)} (ILSpy)", ["ilspycmd", *extra, "-o", out, dll], precisa=["ilspycmd"],
                                saida=out, sucesso=lambda: tem_arquivos(out, ".cs") or tem_arquivos(out, ".il"), principal=principal,
                                resumo_ok=lambda: f"{contar_arquivos(out, '.cs')} arquivos .cs")
        return self.resolver("ilspy", [Rota("projeto", "um projeto C# completo", lambda: rodar("-p"), 2),
                                       Rota("unico", "um arquivo só", lambda: rodar(nome="-unico"), 0, {"interno": 1, "memoria": 0.4}),
                                       Rota("il", "o código IL", lambda: rodar("-il", nome="-il"), -1, {"protegido": 1, "interno": 0.5}, ultimo=True)])

    def ilspy_jogo(self, pasta):
        nomes = sorted(os.listdir(pasta))
        alvo = [n for n in nomes if n.startswith(("Assembly-CSharp", "Assembly-UnityScript"))]
        if not alvo:
            ignorar = ("System", "Microsoft", "Mono", "Xamarin", "mscorlib", "netstandard", "Unity", "Java.Interop", "_Microsoft", "Newtonsoft", "Google")
            alvo = [n for n in nomes if n.endswith(".dll") and not n.startswith(ignorar)][:8]
        for n in alvo:
            nome = os.path.splitext(n)[0]
            self.ilspy(os.path.join(pasta, n), os.path.join(self.dir("csharp"), nome), nome)

    def r_unity_bundle(self, alvo, ident, prof):
        self.assetripper(alvo, self.dir("unity/projeto"), principal=True)

    def assetripper(self, entrada, out, principal=False):
        def rodar(log):
            self.uma_vez(self.etapas[-1], self.diario.chave("assetripper", entrada, out), lambda: exportar(log))
            if not tem_arquivos(out):
                raise Falha("o AssetRipper não exportou nada (veja o log)")
            return f"{contar_arquivos(out)} arquivos em {self.rel(out)}"

        def exportar(log):
            porta = porta_livre()
            with open(log, "ab") as f:
                p = subprocess.Popen([achar("assetripper"), "--port", str(porta), "--headless", "--log", "false"], stdout=f, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, cwd=os.path.dirname(out), start_new_session=True)
            self.filho = p
            abre = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            url = f"http://127.0.0.1:{porta}"
            try:
                limite = time.time() + 300
                while True:
                    if p.poll() is not None:
                        raise Falha(f"o AssetRipper fechou ao abrir (saída {p.returncode})")
                    try:
                        abre.open(url + "/", timeout=5).close()
                        break
                    except urllib.error.HTTPError:
                        break
                    except OSError:
                        if time.time() > limite:
                            raise Falha("o AssetRipper não abriu em 5 min") from None
                        time.sleep(1)
                for rota, caminho in (("/LoadFile", entrada), ("/Export/UnityProject", out)):
                    dados = urllib.parse.urlencode({"Path": caminho}).encode()
                    try:
                        abre.open(urllib.request.Request(url + rota, data=dados), timeout=6 * 3600).close()
                    except urllib.error.HTTPError as x:
                        if x.code >= 400:
                            raise Falha(f"o AssetRipper respondeu {x.code} em {rota}") from x
            finally:
                if p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                        p.wait(20)
                    except (OSError, subprocess.TimeoutExpired):
                        os.killpg(p.pid, signal.SIGKILL)
                self.filho = None
            return 0
        self.resolver("unity-projeto", [
            Rota("assetripper", "o AssetRipper", lambda: self.interna("assetripper", "Projeto Unity com cenas e recursos (AssetRipper)", rodar, saida=out,
                                                                    principal=principal, precisa=["assetripper"], com_log=True), 2),
            Rota("garimpar", "procurar imagens e sons direto no arquivo", lambda: self.garimpar(entrada, out), -1, {"memoria": 1, "versao": 1, "interno": 0.6},
                 serve=os.path.isfile(entrada), ultimo=True),
        ])
        self.rendeu("projeto", self.rel(out))
        self.rendeu("recursos", self.rel(out))

    # ── WAP32 ──

    def r_gpak(self, alvo, ident, prof):
        pasta = self.dir("recursos")
        if self.interna("gpak", f"Abrir {os.path.basename(alvo)}", lambda: f"{formatos.extrair_gpak(alvo, pasta)} arquivos em recursos/", saida="recursos", principal=True):
            self.rendeu("recursos", "recursos")

    def r_wwd(self, alvo, ident, prof):
        out = os.path.join(self.dir("wwd"), os.path.splitext(os.path.basename(alvo))[0] + ".html")
        if self.externa("wwd2html", "Nível WAP32 em HTML (wwd2html)", ["wwd2html", alvo, out], precisa=["wwd2html"], saida=self.dir("wwd"),
                        sucesso=lambda: os.path.isfile(out)):
            self.rendeu("web", "wwd")
            self.rendeu("recursos", "wwd")
        self.proximo("O HTML usa as imagens de CLAW/, extraídas do CLAW.REZ do jogo. Para editar o nível: tela wapmap ARQUIVO.wwd, no terminal.")

    def r_smk(self, alvo, ident, prof):
        self.externa("smk-extract", "Quadros e som do vídeo Smacker", ["smk-extract", alvo, self.dir("smk")], precisa=["smk-extract"], saida=self.dir("smk"),
                     sucesso=lambda: tem_arquivos(self.dir("smk")))
        self.rendeu("recursos", "smk")

    # ── código nativo ──

    def r_elf(self, alvo, ident, prof):
        alvo = self.sem_upx(alvo)
        self.binario(alvo)
        if ident["tipo"] == "macho" and macho_cifrado(alvo):
            return self.manual("O binário está cifrado (FairPlay): decifre num iPhone com jailbreak antes de analisar.")
        if os.path.basename(alvo) in PECAS_JUNTAS:
            self.proximo(f"{os.path.basename(alvo)} é uma parte do jogo: rode o motor no APK inteiro, que tem o que falta para abrir o código.")
        if ident["tipo"] == "pe":
            self.projeto_do_jogo([os.path.basename(alvo)])
            if not windows.abridor(alvo):
                self.triagem_do_porte(alvo)
        if self.completo or self.destino == "codigo":
            self.nativo_em_c(alvo)
        else:
            self.manual(SEM_COMPLETO + "passa o código nativo para C aproximado, com o Ghidra. Não é o código original: os nomes se perderam.")

    r_macho = r_pe = r_elf

    def triagem_do_porte(self, exe):
        """Antes de alguém começar um porte: o que impede, e o que falta no runtime da árvore."""
        try:
            r = porte.olhar(exe)
        except (porte.Invalido, OSError):
            return
        self.interna("porte", "Ver se dá para portar (x86-64 para C)", lambda: porte.escrever(r, os.path.join(self.saida, "porte.json")), saida="porte.json")
        if r["ok"]:
            self.proximo(porte.proximo(r))

    def binario(self, arq):
        out = os.path.join(self.saida, "binario.txt")

        def r2(log):
            r = subprocess.run([achar("r2"), "-q", "-c", "iI;iS;iE~?;ii~?;iz~?", arq], capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
            with open(out, "w") as f:
                f.write(r.stdout.decode(errors="replace"))
            with open(log, "wb") as f:
                f.write(r.stderr)
            if r.returncode != 0 or not r.stdout.strip():
                raise Falha(f"o radare2 saiu com {r.returncode}")
            return "cabeçalho, seções e contagens em binario.txt"
        self.interna("r2", "Informações do binário (radare2)", r2, saida="binario.txt", com_log=True, precisa=["r2"])

    def nativo_em_c(self, arq, principal=True):
        """O código nativo em C aproximado: Ghidra e, se ele não der conta, o pseudo-C do radare2."""
        out = self.dir("c")
        dest = os.path.join(out, os.path.basename(arq) + ".c")

        def ghidra():
            sol = self.soltar("ghidra")
            with open(os.path.join(sol, "MotorEmC.java"), "w") as f:
                f.write(GHIDRA_EM_C)
            def mem():
                return self.esforco.heap(6144)
            return self.externa("ghidra", f"Código nativo de {os.path.basename(arq)} em C (Ghidra)",
                                ["ghidra", sol, "motor", "-import", arq, "-scriptPath", sol, "-postScript", "MotorEmC.java", dest, "-deleteProject"],
                                precisa=["ghidra"], saida=out, principal=principal, sucesso=lambda: os.path.isfile(dest) and os.path.getsize(dest) > 200,
                                ambiente={"MAXMEM": lambda: f"{mem()}M", "_JAVA_OPTIONS": lambda: f"-Xmx{mem()}m -Duser.home={sol}"}, aceita_rc=True,
                                resumo_ok=lambda: f"{os.path.basename(dest)} ({tamanho_legivel(os.path.getsize(dest))})")

        def r2():
            def f(log):
                r = subprocess.run([achar("r2"), "-q", "-e", "scr.color=0", "-c", "aaa;pdc @@f", arq], capture_output=True, stdin=subprocess.DEVNULL, timeout=3600)
                if len(r.stdout) < 200:
                    raise Falha("o radare2 não achou funções")
                gravar(out, os.path.basename(dest), r.stdout)
                return f"pseudo-C em c/{os.path.basename(dest)}"
            return self.interna("r2-c", "Código nativo em pseudo-C (radare2)", f, saida=out, principal=principal, precisa=["r2"], com_log=True)
        if self.resolver("nativo-c", [Rota("ghidra", "o Ghidra", ghidra, 2), Rota("r2", "o radare2", r2, 0, {"memoria": 1, "ferramenta": 1, "tempo": 1}, ultimo=True)]):
            self.rendeu("codigo", "c")
            self.proximo("O C de c/ é uma aproximação para ler e guiar um porte. Ele não compila de volta no programa original.")

    def r_n64(self, alvo, ident, prof):
        self.manual("ROM de N64: o N64Recomp precisa de um arquivo .toml do jogo (funções e endereços) e do runtime N64ModernRuntime; não há "
                    "receita genérica. O plano em plano/ traz os passos.")

    def r_ps3(self, alvo, ident, prof):
        self.manual("Executável de PS3: o Vajra/ps3recomp precisa do EBOOT.ELF decifrado do jogo e de configuração por jogo.")

    # ── pacotes e pastas ──

    def r_zip(self, alvo, ident, prof):
        if prof > 2:
            return
        pasta = os.path.join(self.saida, "extraido" if not prof else f"extraido-{prof}")
        if not self.abrir_pacote(alvo, pasta):
            return self.trancado("O pacote não abriu. Se tiver senha, extraia com ela no terminal da Mesa e rode o motor na pasta.")
        self.rendeu("recursos", pasta)
        self.r_pasta(pasta, ident, prof + 1)

    r_arquivo = r_instalador = r_zip

    def abrir_pacote(self, alvo, pasta):
        """Descompacta ALVO em PASTA, pelo caminho que der certo."""
        def com(nome, func, precisa=()):
            def f(log):
                shutil.rmtree(pasta, ignore_errors=True)
                os.makedirs(pasta)
                func(log)
                if not tem_arquivos(pasta):
                    raise Falha("não saiu nenhum arquivo")
                return f"{contar_arquivos(pasta)} arquivos em {self.rel(pasta)}/"
            return lambda: self.interna(nome, "Descompactar", f, saida=pasta, principal=True, com_log=True, precisa=precisa)

        def extrair(log):
            with open(log, "ab") as f:
                r = subprocess.run([achar("extrair"), alvo, pasta], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            if r.returncode:
                raise Falha(f"o extrair recusou ou falhou (saída {r.returncode})")

        def python(_):
            extrair_zip_seguro(alvo, pasta) if zipfile.is_zipfile(alvo) else extrair_tar_seguro(alvo, pasta)
        return self.resolver("extrair", [
            Rota("instalador", "o abridor de instaladores", lambda: self.instalador_aberto(alvo, pasta), 3, serve=e_instalador(alvo)),
            Rota("extrair", "o extrair da bancada", com("extrair", extrair, ["extrair"]), 2),
            Rota("motor", "o próprio motor", com("descompactar", python), 0, {"ferramenta": 1, "interno": 0.6, "zip_ruim": 0.4},
                 serve=zipfile.is_zipfile(alvo) or tarfile.is_tarfile(alvo)),
            Rota("garimpar", "tirar o que der de dentro do arquivo", lambda: self.garimpar(alvo, pasta), -2, {"zip_ruim": 1, "entrada": 0.6}, ultimo=True),
        ])

    def r_pasta(self, pasta, ident, prof):
        """Descobre o que a pasta é e segue a receita disso."""
        por = {}
        for t, c in analisar_pasta(pasta):
            por.setdefault(t, []).append(c)
        self.dizer(f"Na pasta: {', '.join(f'{len(v)} {k}' for k, v in por.items()) or 'nada conhecido'}")
        if self.destino == "traduz" and "apk" not in por:
            return self.traduzir_pasta(pasta)
        if self.lingua and "apk" not in por:
            nova = self.pasta_traduzida(pasta)
            por = {t: [os.path.join(nova, os.path.relpath(c, pasta)) for c in cs] for t, cs in por.items()}
            pasta = nova
        self.projeto_do_jogo(nomes_da_pasta(pasta))
        dentro = "dentro da pasta" if self.alvo == pasta else "dentro do pacote"
        self.aberta = pasta
        jogo = None
        if self.destino == "apk" and "exe" in por:
            jogo = self.achar_jogo(pasta)
            if not jogo and self.windows_em_apk(pasta, so_jogo=True):
                return None
        if "unity_il2cpp" in por or "unity_mono" in por:
            return self.unity_pc(pasta, por, dentro)
        if "gamemaker" in por:
            self.conhecer(identificar(por["gamemaker"][0]), dentro)
            return self.gamemaker(por["gamemaker"][0])
        if "som_jogo" in por and self.destino in ("mp3", "ogg", "wav"):
            return self.sons_de_jogo(por["som_jogo"], pasta)
        if self.destino in MIDIA:
            return self.lote(pasta)
        if any(n.lower().endswith(".uproject") and n.count("/") < 3 for n in nomes_da_pasta(pasta)) and self.projeto_fonte(pasta, dentro):
            return None
        jogo = jogo or self.achar_jogo(pasta)
        if jogo and jogo.motor == "web" and FORA_FONTE.search(os.path.relpath(jogo.raiz, pasta) + "/") and self.projeto_fonte(pasta, dentro):
            return None  # a página era a documentação do projeto
        if jogo:
            self.conhecer({"tipo": self.ident["tipo"], "nome": f"Jogo {jogo.motor_nome}: {jogo.nome}", "motor_jogo": jogo.motor if jogo.motor in MOTORES else None,
                           "motor_nome": jogo.motor_nome, "evidencias": [os.path.relpath(jogo.raiz, pasta) if jogo.raiz.startswith(pasta) else dentro]})
            self.do_jogo_pc(jogo)
            return self.jogo_em_apk(pasta, jogo)
        if "rpa" in por:
            self.conhecer(identificar(por["rpa"][0]), dentro)
            return self.renpy(pasta, self.dir("renpy"))
        paks = [c for c in por.get("unreal_pak", []) if identificar(c)["tipo"] == "unreal_pak"]
        if paks:
            self.conhecer(identificar(paks[0]), dentro)
            return self.unreal(paks)
        if "unreal_pkg" in por:
            self.conhecer(identificar(por["unreal_pkg"][0]), dentro)
            self.rendeu("recursos", "unreal")
            return self.modelos_unreal(pasta, 11)
        if "gpak" in por:
            self.conhecer(identificar(por["gpak"][0]), dentro)
            for c in por["gpak"]:
                self.r_gpak(c, None, prof)
            if "exe" in por and self.quer("codigo"):
                exe = max(por["exe"], key=os.path.getsize)
                self.r_elf(exe, identificar(exe), prof)
            return None
        if "rgss" in por or "rgss_solto" in por:
            self.conhecer({"tipo": self.ident["tipo"], "nome": "Jogo RPG Maker XP/VX/VX Ace", "motor_jogo": None, "evidencias": [os.path.relpath((por.get("rgss") or por["rgss_solto"])[0], pasta)]}, dentro)
            return self.pasta_rgss(pasta, por)
        if "installshield" in por and prof < 3 and self.instalador_aberto(por["installshield"][0], self.soltar("instalador")):
            return self.r_pasta(self.ultimo_instalador, ident, prof + 1)
        for t in ("apk", "clickteam", "swf", "love", "godot", "hashlink", "director", "novela", "vpk", "pacote", "exe"):
            for c in sorted(por.get(t, []), key=os.path.getsize, reverse=True)[:3]:
                i = identificar(c)
                if i["tipo"] == "pe" and t == "exe" or t in ("hashlink", "director", "novela", "vpk") and i["tipo"] != t:
                    continue
                self.conhecer(i, dentro)
                return self.receita(c, i, prof)
        if "bundle_js" in por:
            b = por["bundle_js"][0]
            if ler_cabeca(b, 8) == HERMES_MAGIC:
                return self.hermes(b, self.dir("react-native"))
            return self.proximo(f"{os.path.relpath(b, pasta)} é JavaScript legível.")
        if self.projeto_fonte(pasta, dentro):
            return None
        if "som_jogo" in por:
            self.conhecer(identificar(por["som_jogo"][0]), dentro)
            return self.sons_de_jogo(por["som_jogo"], pasta)
        if "wwd" in por:
            for c in por["wwd"][:5]:
                self.r_wwd(c, None, prof)
            return None
        if "exe" in por:
            exe = max(por["exe"], key=os.path.getsize)
            i = identificar(exe)
            self.conhecer(i, dentro)
            return self.r_elf(exe, i, prof)
        if self.rende.get("codigo") == [pasta] and self.destino is None:
            return None  # um repositório clonado: o código dele já é o resultado
        return self.manual("Não achei nada que o motor conheça na pasta. O plano em plano/ traz a lista dos arquivos e como investigar.")

    def unity_pc(self, pasta, por, dentro):
        if "unity_il2cpp" in por:
            meta = por["unity_il2cpp"][0]
            raiz = os.path.abspath(os.path.join(meta, "..", "..", "..", ".."))
            self.conhecer({"tipo": self.ident["tipo"], "nome": f"Jogo Unity ({dentro})", "motor_jogo": "unity_il2cpp",
                           "evidencias": [os.path.relpath(meta, pasta)]})
            bins = [os.path.join(r, a) for r, _, fs in os.walk(pasta) for a in fs if a in ("libil2cpp.so", "GameAssembly.dll", "GameAssembly.so")]
            bins.sort(key=lambda c: (os.path.dirname(c) != raiz, prioridade_abi(c)))
            if self.quer("codigo"):
                if bins:
                    self.il2cpp(bins, meta, self.dir("unity/il2cpp"), raiz if os.path.isdir(raiz) else None)
                else:
                    self.manual("Achei o global-metadata.dat, mas não o GameAssembly.dll/libil2cpp.so do jogo.")
        else:
            managed = os.path.dirname(por["unity_mono"][0])
            raiz = os.path.dirname(os.path.dirname(managed))
            self.conhecer({"tipo": self.ident["tipo"], "nome": f"Jogo Unity ({dentro})", "motor_jogo": "unity_mono",
                           "evidencias": [os.path.relpath(managed, pasta)]})
            if self.quer("codigo"):
                self.ilspy_jogo(managed)
        self.unity_projeto(raiz)

    # ── jogos de PC para Android ──

    def windows_em_apk(self, alvo, so_jogo=False):
        """O caminho que serve a mais jogos, para quando nenhum motor de Android serve: o programa original num APK, com o Windows junto.

        Verdadeiro se ALVO tem um programa que abre assim. Com SO_JOGO, um programa que não é jogo fica para as outras receitas."""
        if not self.quer("apk") or self.finais.get("apk") or self.tentou_windows:
            return False
        try:
            achado = windows.achar(alvo, os.path.splitext(os.path.basename(self.alvo))[0]) if os.path.isdir(alvo) else windows.do_programa(alvo) if alvo.lower().endswith(".exe") else None
        except windows.NaoAbre as x:
            if self.destino:
                self.manual(f"Não dá para montar o APK: {x}.")
            else:
                self.proximo(f"{str(x)[0].upper()}{str(x)[1:]}.")
            return False
        sem_pedir = not self.destino and not (achado and achado["jogo"]) and not self.ident["motor_jogo"]
        if not achado or sem_pedir or so_jogo and not achado["jogo"]:
            return False
        self.tentou_windows = True
        self.jogo_em_apk(alvo, jogos.de_windows(achado, os.path.basename(self.alvo)))
        return True

    def achar_jogo(self, alvo):
        try:
            return jogos.achar_jogo(alvo, self.soltar)
        except jogos.NaoDa as x:
            if self.quer("apk"):
                self.manual(f"Não dá para montar o APK deste jogo: {x}.")
        except (OSError, ValueError, KeyError, IndexError, formatos.Erro, formatos.struct.error, zipfile.BadZipFile) as x:
            self.dizer(f"    (procurando um jogo de PC: {x})")
        return None

    def do_jogo_pc(self, jogo):
        """Código e recursos de um jogo de PC reconhecido numa pasta."""
        if jogo.motor == "renpy" and self.quer("codigo", "recursos", "projeto"):
            self.renpy(os.path.join(jogo.raiz, "game"), self.dir("renpy"))
        elif jogo.motor == "godot" and self.quer("codigo", "recursos", "projeto"):
            self.godot(jogo.raiz)
        elif jogo.motor == "rpgmaker" and self.quer("recursos"):
            self.rpgmaker(jogo.raiz)
        elif jogo.motor == "love" and os.path.isfile(jogo.raiz):
            self.abrir_love(jogo.raiz)
        elif jogo.motor == "swf":
            self.rendeu("recursos", "swf")
            if self.quer("recursos"):
                self.interna("swf", "Imagens, sons e ActionScript do SWF", lambda: "{} recursos em swf/ ({} quadros)".format(
                    *formatos.recursos_swf(jogo.raiz, self.dir("swf"))), saida="swf", principal=True)
        elif jogo.motor == "onscripter":
            self.roteiro_nscripter(jogo)
        elif jogo.motor == "director":
            self.abrir_director(jogo.raiz)
        elif jogo.motor == "love":
            self.lua_da_pasta(jogo.raiz)
        elif jogo.motor == "gdevelop" and self.quer("codigo", "projeto"):
            def projeto():
                gravar(self.dir("gdevelop"), "game.json", json.dumps(jogo.projeto, ensure_ascii=False, indent=1).encode())
                return f"{len(jogo.projeto.get('layouts', []))} cenas em gdevelop/game.json, sem os eventos (o GDevelop os compila em code*.js)"
            if self.interna("gdevelop", "Cenas e objetos do projeto GDevelop", projeto, saida="gdevelop", principal=True):
                self.rendeu("projeto", "gdevelop")
        if jogo.motor in ("web", "rpgmaker", "gdevelop", "love") and os.path.isdir(jogo.raiz):
            self.rendeu("codigo", jogo.raiz)

    def rpgmaker(self, raiz):
        """As imagens e os sons do RPG Maker MV/MZ, sem a cifra que o editor põe."""
        cifrados = achar_todos(raiz, *formatos.RPG_EXT)
        out = self.dir("recursos")

        def abrir():
            exemplo = next((c for c in cifrados if c.endswith((".rpgmvp", ".png_"))), None)
            k = formatos.chave_rpgmaker(raiz, ler(exemplo) if exemplo else None)
            for c in cifrados:
                rel, ext = os.path.splitext(os.path.relpath(c, raiz))
                gravar(out, rel + formatos.RPG_EXT[ext.lower()], formatos.abrir_rpgmaker(ler(c), k))
            return f"{len(cifrados)} arquivos abertos em recursos/"
        if cifrados and self.interna("rpgmaker", "Abrir as imagens e os sons do RPG Maker", abrir, saida="recursos", principal=True):
            self.rendeu("recursos", "recursos")

    def jogo_em_apk(self, alvo, jogo=None):
        """Põe o jogo de PC no motor de Android dele, e nas outras saídas que fizerem sentido."""
        if not self.quer("apk", "web", "linux", "ios", "aovivo"):
            return
        jogo = jogo or self.achar_jogo(alvo)
        if not jogo:
            return
        if self.lingua and jogo.raiz and os.path.isdir(jogo.raiz):
            jogo.raiz = self.pasta_traduzida(jogo.raiz)
        if jogo.motor == "web" and os.path.isdir(jogo.raiz) and not jogo.site:
            if not self.parede(jogo.raiz):
                return
            self.raiz_web(jogo)

        def montar(dest):
            n, pacote = jogos.montar(jogo, dest, chave(), self.soltar, lambda t: self.dizer("    | " + t))
            return f"{n} arquivos {'da cópia' if jogo.site else 'do jogo'} em {pacote} ({tamanho_legivel(os.path.getsize(dest))})"
        if self.quer("apk"):
            dest = os.path.join(self.dir("pronto"), self.nome_base(nome_arquivo(jogo.nome)) + ".apk")
            if self.interna("apk", f"Montar o APK de {jogo.nome} ({'cópia do site' if jogo.site else jogo.motor_nome})", lambda: montar(dest), saida=dest, principal=True):
                self.saiu("apk", dest)
                for a in jogo.avisos:
                    self.proximo(a)
        if jogo.site and self.quer("aovivo"):
            nome, pacote = jogo.nome, jogo.pacote
            jogo.vivo, jogo.nome, jogo.pacote = True, nome + " ao vivo", pacote + ".aovivo"
            vivo = os.path.join(self.dir("pronto"), self.nome_base(nome_arquivo(jogo.nome)) + ".apk")
            if self.interna("aovivo", f"Montar o APK de {nome} (site ao vivo)", lambda: montar(vivo), saida=vivo, principal=self.destino == "aovivo"):
                self.saiu("aovivo", vivo)
            jogo.vivo, jogo.nome, jogo.pacote = False, nome, pacote
        if jogo.motor in ("web", "rpgmaker", "gdevelop", "swf", "director", "onscripter") and self.quer("web", "linux", "ios"):
            self.site(jogo)

    # ── quando ninguém conhece ──

    def garimpar(self, arq, out, principal=True):
        """Tira de ARQ os arquivos conhecidos que estiverem inteiros lá dentro."""
        def f():
            conta = formatos.garimpar(arq, lambda n, d: gravar(out, n, d))
            if not conta:
                raise Falha("nenhum arquivo conhecido lá dentro")
            return ", ".join(f"{n} {e[1:].upper()}" for e, n in sorted(conta.items(), key=lambda t: -t[1])) + f" em {self.rel(out)}/"
        return self.interna("garimpar", "Procurar arquivos escondidos lá dentro", f, saida=out, principal=principal)

    def r_texto(self, alvo, ident, prof):
        if not prof:
            self.manual("É texto puro: abre em qualquer editor. Não há o que recompilar; para outra língua, motor traduzir.")

    def r_desconhecido(self, alvo, ident, prof):
        out = self.dir("achados")
        visto = [c for c, _ in ident.get("visto", [])[:1]]
        dados = ler(alvo) if os.path.getsize(alvo) <= 512 << 20 else None
        r = {}

        def abrir():
            d = formatos.desembrulhar(dados)
            if not d:
                raise Falha("não é compressão nem uma cifra simples que o motor conheça")
            r["arq"] = gravar(out, self.nome_base() + "-aberto" + (d[3] or ".bin"), d[1])
            return f"{d[0]}: {d[2]}"

        def som():
            canais = formatos.canais_de(dados)
            gravar(out, self.nome_base() + ".wav", formatos.wav(dados[:len(dados) & ~1], 22050, canais))
            return f"som de 16 bits, {'estéreo' if canais == 2 else 'mono'}, em WAV. Se tocar rápido ou lento, a taxa é outra"

        def imagem():
            i = formatos.imagem_crua(dados)
            if not i:
                raise Falha("o tamanho não fecha com nenhuma medida comum de imagem")
            gravar(out, self.nome_base() + ".png", i[0])
            return f"imagem de {i[1]}x{i[2]} em PNG"
        maquina = {"codigo_arm64": ("arm", 64), "codigo_arm32": ("arm", 32), "codigo_x64": ("x86", 64), "codigo_x86": ("x86", 32)}.get(visto[0] if visto else "")

        def codigo(log):
            t = subprocess.run([achar("r2"), "-q", "-e", "scr.color=0", "-a", maquina[0], "-b", str(maquina[1]), "-c", "pd 4000", alvo], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=600).stdout
            if len(t) < 200:
                raise Falha("o radare2 não desmontou")
            gravar(out, self.nome_base() + ".asm", t)
            return "instruções em achados/"
        rota = self.resolver("investigar", [
            *(Rota(f"modulo-{m['modulo']}-{m['rota']}-{m['alvo']}", f"o módulo {m['modulo']}", lambda m=m: self.modulo(m["modulo"], m["rota"], m["alvo"]), 4)
              for m in modulos.que_servem(alvo)),
            Rota("garimpar", "procurar arquivos inteiros lá dentro", lambda: self.garimpar(alvo, out), 1),
            Rota("binwalk", "o binwalk", lambda: self.binwalk(alvo, out), 0.8),
            Rota("abrir", "procurar compressão, XOR, base64 e cabeçalho a mais", lambda: self.interna("abrir", "Procurar um formato escondido", abrir, saida=out,
                 principal=True), 2 if visto and visto[0] in ("denso", "xor", "base64") else 0.5, serve=dados is not None),
            Rota("som", "tratar como som cru", lambda: self.interna("som", "Passar o som cru para WAV", som, saida=out, principal=True), 3,
                 serve=visto == ["pcm16"] and dados is not None),
            Rota("imagem", "tratar como imagem crua", lambda: self.interna("imagem", "Passar a imagem crua para PNG", imagem, saida=out, principal=True), 3,
                 serve=visto == ["imagem_crua"] and dados is not None),
            Rota("codigo", "desmontar as instruções", lambda: self.interna("asm", "Desmontar o código de máquina (radare2)", codigo, saida=out, principal=True,
                 precisa=["r2"], com_log=True), 3, serve=bool(maquina)),
        ])
        self.rendeu("recursos", "achados")
        if rota == "abrir" and r.get("arq") and prof < 2:
            i = identificar(r["arq"], self.cerebro)
            if i["tipo"] != "desconhecido":
                self.conhecer(i, "estava embrulhado")
                return self.receita(r["arq"], i, prof + 1)
        descrito = not (visto and rota) and self.estrutura(alvo)
        if descrito:
            self.etapas[-1].principal = True
            self.proximo("O estrutura.txt mostra os campos do arquivo. Para mexer neles pelo celular: imhex ARQUIVO, no terminal.")
        elif not rota:
            self.manual("O motor não reconheceu o formato. O plano em plano/ diz como investigar.")
        return None

    def r_xml_android(self, alvo, ident, prof):
        def f():
            d = self.dir("texto")
            gravar(d, os.path.basename(alvo), xml_legivel(apk.XmlBinario(ler(alvo))).encode())
            return "XML legível em texto/"
        self.interna("xml", "Passar o XML do Android para texto", f, saida="texto", principal=True)
        self.rendeu("codigo", "texto")


def modulos_do_programa(pasta):
    """Os .pyc de PASTA que não são da biblioteca do Python; os pacotes grandes, que costumam ser dos outros, por último."""
    grupos = {}
    for p in achar_todos(pasta, ".pyc"):
        topo = os.path.relpath(p, pasta).split(os.sep)[0].removesuffix(".pyc")
        if topo not in sys.stdlib_module_names and topo not in FORA_DO_PROGRAMA and not formatos.DO_PYINSTALLER.match(topo):
            grupos.setdefault(topo, []).append(p)
    return [p for g in sorted(grupos.values(), key=len) for p in sorted(g)]


def xml_legivel(x):
    def valor(a):
        return a.texto if a.tipo == apk.TEXTO else {apk.REFERENCIA: f"@0x{a.dado:08x}", apk.BOOLEANO: str(bool(a.dado)).lower()}.get(a.tipo, str(a.dado))

    def no(n, k):
        t = "  " * k + f"<{n.nome}" + "".join(f' {"android:" if a.ns else ""}{a.nome}="{(valor(a) or "").replace("&", "&amp;").replace(chr(34), "&quot;")}"'
                                              for a in n.atributos)
        return t + (">\n" + "".join(no(f, k + 1) for f in n.filhos) + "  " * k + f"</{n.nome}>\n" if n.filhos else "/>\n")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + no(x.raiz, 0)


def aab_em_proto(aab, dest):
    """O módulo base de um AAB na forma de um APK com recursos em protobuf, que o aapt2 converte."""
    onde = {"manifest/": "", "dex/": "", "root/": "", "res/": "res/", "assets/": "assets/", "lib/": "lib/"}
    n = 0
    with zipfile.ZipFile(aab) as z, zipfile.ZipFile(dest, "w") as w:
        modulos = {x.split("/")[0] for x in z.namelist() if x.endswith("/manifest/AndroidManifest.xml")}
        for i in z.infolist():
            modulo, _, resto = i.filename.partition("/")
            if modulo not in modulos or i.is_dir():
                continue
            if resto == "resources.pb" and modulo == "base":
                nome = resto
            else:
                pre = next((p for p in onde if resto.startswith(p)), None)
                # Dos outros módulos só servem os arquivos soltos: código e recursos deles são instalados à parte.
                if pre is None or (modulo != "base" and pre not in ("assets/", "lib/")):
                    continue
                nome = onde[pre] + resto[len(pre):]
            if nome not in w.NameToInfo:
                w.writestr(nome, z.read(i), zipfile.ZIP_DEFLATED if i.compress_type else zipfile.ZIP_STORED)
                n += 1
        if "AndroidManifest.xml" not in w.NameToInfo:
            raise Falha("o AAB não tem o módulo base")
    return f"{n} arquivos de {len(modulos)} módulo(s)"


def renomear_cifrao(pasta):
    """Troca "$nome" por "cifrao_nome" nos arquivos de res/ e nas referências a eles."""
    res = os.path.join(pasta, "res")
    nomes = set()
    for raiz, _, arqs in os.walk(res):
        for a in arqs:
            if a.startswith("$"):
                nomes.add(a[1:].split(".")[0])
                os.rename(os.path.join(raiz, a), os.path.join(raiz, "cifrao_" + a[1:]))
    if not nomes:
        raise Falha("nenhum recurso com $ no nome")
    padrao = re.compile(r'(?<=[/"])\$(' + "|".join(map(re.escape, sorted(nomes, key=len, reverse=True))) + r')(?![A-Za-z0-9_.])')
    for c in achar_todos(res, ".xml"):
        with open(c, encoding="utf-8", errors="surrogateescape") as f:
            texto = f.read()
        novo = padrao.sub(r"cifrao_\1", texto)
        if novo != texto:
            with open(c, "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write(novo)
    return len(nomes)


def dividir_smali(pasta):
    """Passa parte das classes de cada smali*/ cheio para uma pasta nova: cada uma vira um .dex."""
    def metodos(d):
        vistos = set()
        for c in achar_todos(d, ".smali"):
            with open(c, encoding="utf-8", errors="replace") as f:
                t = f.read()
            dona = re.search(r"^\.class.*?(L[^;\s]+;)", t, re.M)
            vistos.update(re.findall(r"L[^;\s]+;->[^\s]+", t))
            vistos.update(f"{dona[1] if dona else c}->{m}" for m in re.findall(r"^\.method.* (\S+)$", t, re.M))
        return len(vistos)
    pastas = sorted(d for d in os.listdir(pasta) if re.fullmatch(r"smali(_classes\d+)?", d))
    ultimo = max([int(d[13:]) for d in pastas if len(d) > 5] or [1])
    feitas = 0
    for d in pastas:
        if metodos(os.path.join(pasta, d)) <= 65000:
            continue
        ultimo += 1
        lista = achar_todos(os.path.join(pasta, d), ".smali")
        for c in lista[len(lista) // 2:]:
            novo = os.path.join(pasta, f"smali_classes{ultimo}", os.path.relpath(c, os.path.join(pasta, d)))
            os.makedirs(os.path.dirname(novo), exist_ok=True)
            os.replace(c, novo)
        feitas += 1
    if not feitas:
        raise Falha("nenhum .dex passa do limite de métodos")
    return f"{feitas} .dex dividido(s)"


class Pacote:
    """Um APK, ou os APKs de um XAPK/APKS (base e divisões), lidos como um só."""

    def __init__(self, zips):
        self.zips, self.nomes, self.tamanhos = list(zips), {}, {}
        for z in self.zips:
            with zipfile.ZipFile(z) as f:
                self.nomes[z] = f.namelist()
                self.tamanhos[z] = {i.filename: i.file_size for i in f.infolist()}

    def todos(self):
        return [n for ns in self.nomes.values() for n in ns]

    def achar(self, teste):
        achados = [(z, n) for z, ns in self.nomes.items() for n in ns if teste(n)]
        return sorted(achados, key=lambda zn: prioridade_abi(zn[1]))

    def tamanho(self, z, n):
        return self.tamanhos[z][n]

    def ler(self, z, n):
        with zipfile.ZipFile(z) as f:
            return f.read(n)

    def extrair(self, z, n, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with zipfile.ZipFile(z) as f, f.open(n) as src, open(dest, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)

    def extrair_prefixo(self, prefixo, pasta, filtro=None, renomear=None):
        return sum(extrair_zip_seguro(z, pasta, lambda n: n.startswith(prefixo) and (not filtro or filtro(n[len(prefixo):])),
                                      lambda n: renomear(n[len(prefixo):]) if renomear else n[len(prefixo):]) for z in self.zips)


def escolher_base(partes):
    nomes = {os.path.basename(p): p for p in partes}
    if "base.apk" in nomes:
        return nomes["base.apk"]
    resto = [p for p in partes if not os.path.basename(p).startswith(("config.", "split_"))]
    return max(resto or partes, key=os.path.getsize)


GHIDRA_EM_C = """\
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import java.io.PrintWriter;

public class MotorEmC extends GhidraScript {
  @Override
  public void run() throws Exception {
    DecompInterface d = new DecompInterface();
    d.openProgram(currentProgram);
    int boas = 0, ruins = 0;
    try (PrintWriter w = new PrintWriter(getScriptArgs()[0], "UTF-8")) {
      w.println("// " + currentProgram.getName() + " em C aproximado (Ghidra). Os nomes e os tipos originais se perderam.");
      for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
        if (monitor.isCancelled()) break;
        if (f.isThunk() || f.isExternal()) continue;
        DecompileResults r = d.decompileFunction(f, 60, monitor);
        if (r.decompileCompleted()) {
          w.println("\\n// " + f.getEntryPoint() + r.getDecompiledFunction().getC());
          boas++;
        } else {
          w.println("\\n// " + f.getEntryPoint() + " " + f.getName() + ": " + r.getErrorMessage());
          ruins++;
        }
      }
    }
    println("motor: " + boas + " funções em C, " + ruins + " que não saíram");
  }
}
"""

__all__ = ["Motor", "chave", "pasta_do_aparelho", "DUMPER7", "Pulada", "dica_ferramenta"]
