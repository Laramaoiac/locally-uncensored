"""Pacotes de jogos, sons, discos e apps da Apple: o que se abre com as ferramentas novas da bancada."""

import json
import os
import re
import shutil
import subprocess
import zipfile

import idioma
from formatos import seguro, u32
from identidade import MIDIAS, SONS_JOGO_EXT, analisar_pasta, nomes_da_pasta
from nucleo import Falha, Rota, achar, contar_arquivos, extrair_zip_seguro, ler_cabeca, ler_texto, tem_arquivos, voz_aqui

# As versões do Unreal que o UEViewer abre, da mais comum em jogo de celular para a menos comum.
VERSOES_UE = ("ue4.27", "ue4.25", "ue4.26", "ue4.24", "ue4.23", "ue4.22", "ue4.21", "ue4.20", "ue4.18", "ue4.19", "ue4.16", "ue4.17", "ue4.14", "ue4.15", "ue4.12")
# O formato do .pak conta em que versões do motor ele foi feito.
PAK_UE = {11: ("ue4.27", "ue4.26"), 10: ("ue4.26",), 9: ("ue4.25",), 8: ("ue4.24", "ue4.23", "ue4.22"), 7: ("ue4.21",), 5: ("ue4.20",),
          4: ("ue4.18", "ue4.19", "ue4.16", "ue4.17"), 3: ("ue4.14", "ue4.15", "ue4.12")}
SEM_CHAVE_SWITCH = ("Jogo de Switch vem cifrado, e a Mesa não traz chaves. Copie o prod.keys (e o title.keys) do seu próprio console para "
                    "/workspace/.switch e rode de novo: aí o motor abre o jogo sozinho.")
# Jogos de PC que já têm um projeto de porte entre os repositórios: o arquivo que denuncia o jogo, o jogo, os projetos.
PROJETOS = tuple((re.compile(e, re.I), jogo, repos) for e, jogo, repos in (
    (r"(^|/)(d2client|d2game|d2common)\.dll$", "Diablo II", "d2recomp"),
    (r"(^|/)isaac-ng\.exe$", "The Binding of Isaac", "tboi-recomp, the-browsing-of-isaac e isaac-repentance-plus-native-aarch64"),
    (r"(^|/)mewgenics\.exe$", "Mewgenics", "Mewgatitos"),
    (r"(^|/)saboteur\.exe$", "The Saboteur", "saboteur-android"),
    (r"(^|/)claw\.rez$", "Captain Claw", "OpenClaw e libwap32"),
    (r"(^|/)medieval\.rez$", "Get Medieval", "libwap32 e WapMap")))


def chaves_do_switch():
    """O prod.keys de quem usa, se ele pôs um."""
    for p in (os.environ.get("SWITCH_KEYS"), "/workspace/.switch", os.path.expanduser("~/.switch")):
        c = os.path.join(p, "prod.keys") if p else ""
        if os.path.isfile(c):
            return c
    return None


class Pacotes:
    # ── Unreal ──

    def r_unreal_pak(self, alvo, ident, prof):
        self.unreal([alvo])

    def unreal(self, paks):
        """Tira os arquivos dos .pak e passa modelos e texturas para formatos comuns."""
        arqs = self.dir("unreal/arquivos")
        abertos = []
        cifrados = []
        for p in paks:
            def tirar(log, p=p):
                def repak(*args):
                    r = subprocess.run([achar("repak"), *args, p], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
                    with open(log, "ab") as f:
                        f.write(r.stdout)
                    return r.returncode, r.stdout.decode(errors="replace")
                rc, info = repak("info")
                erro = info
                if not rc:
                    # A maioria monta em ../../../; os outros dizem onde.
                    monta = re.search(r"^mount point: (.+)$", info, re.M)
                    rc, erro = repak("unpack", "-q", "-f", "-s", monta[1] if monta and not monta[1].startswith("../../../") else "../../../", "-o", arqs)
                if rc:
                    if "encrypted but no key" in erro or "aes-key" in erro:
                        cifrados.append(p)
                        raise Falha("o pacote está cifrado com a chave do jogo")
                    raise Falha(f"o repak saiu com {rc}")
                v = re.search(r"^version: V(\d+)", info, re.M)
                abertos.append(int(v[1]) if v else 11)
                return f"formato {v[1] if v else '?'}, {contar_arquivos(arqs)} arquivos em unreal/arquivos/"
            self.interna("repak", f"Abrir {os.path.basename(p)} (repak)", tirar, saida=arqs, principal=True, com_log=True, precisa=["repak"])
        if cifrados:
            self.trancado("O jogo cifra os pacotes: {}. Com a chave AES dele, no terminal: repak --aes-key CHAVE unpack ARQUIVO.".format(
                ", ".join(os.path.basename(c) for c in cifrados[:3])))
        if not tem_arquivos(arqs):
            return
        self.rendeu("recursos", "unreal")
        self.modelos_unreal(arqs, max(abertos, default=11))
        self.proximo("Para as classes do jogo (o SDK e o .usmap), use o APK com o Dumper-7.")

    def modelos_unreal(self, pasta, formato):
        """Modelos em glTF e texturas em PNG. Só a versão certa do motor abre: mede numa amostra e usa a melhor."""
        pacotes = [n for n in nomes_da_pasta(pasta) if n.lower().endswith((".uasset", ".umap", ".upk", ".utx", ".ukx", ".usx"))]
        if not pacotes:
            return
        out = self.dir("unreal/modelos")
        cab = ler_cabeca(os.path.join(pasta, pacotes[0]), 8)
        if u32(cab, 0) == 0x9E2A83C1 and u32(cab, 4) == 0xFFFFFFF8:
            return self.proximo("São arquivos do Unreal 5: o UEViewer da bancada vai até o 4.27. No Windows, o FModel abre com o .usmap que o "
                                "Dumper-7 grava.")
        # Os maiores são os que têm malha e textura.
        amostra = sorted(pacotes, key=lambda n: -sum(os.path.getsize(p) for e in ("", ".uexp") for p in [os.path.splitext(os.path.join(pasta, n))[0] + e
                                                     if e else os.path.join(pasta, n)] if os.path.exists(p)))[:12]
        umodel = achar("umodel")

        def exportar(versao, dest, quais, log):
            """Um arquivo de cada vez na amostra: um que derruba o programa não estraga a conta dos outros."""
            opcoes = [umodel, "-path=" + pasta, *(["-game=" + versao] if versao else []), "-export", "-png", "-gltf", "-sounds", "-nooverwrite", "-out=" + dest]
            for q in quais:
                try:
                    subprocess.run([*opcoes, q], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=600 if len(quais) > 1 else 6 * 3600)
                except subprocess.TimeoutExpired:
                    log.write(b"\n(passou do tempo)\n")
            return contar_arquivos(dest) if os.path.isdir(dest) else 0

        def tudo(log):
            medidas = {}
            candidatas = [None] if u32(cab, 0) == 0x9E2A83C1 and cab[4:8] < b"\xff" and not pacotes[0].lower().endswith((".uasset", ".umap")) else \
                list(dict.fromkeys(PAK_UE.get(formato, ()) + VERSOES_UE))
            lembrada = self.cerebro.lembrar(self.digital, "versao-ue") if self.cerebro and self.digital else None
            if lembrada in candidatas:
                candidatas = [lembrada]
            with open(log, "ab") as f:
                for v in candidatas:
                    provisorio = self.soltar("ue")
                    f.write(f"\n== amostra com {v or 'versão detectada'}\n".encode())
                    f.flush()
                    medidas[v] = exportar(v, provisorio, amostra, f)
                    shutil.rmtree(provisorio, ignore_errors=True)
                    # O formato do .pak já aponta poucas versões: as outras só entram se nenhuma dessas abrir nada.
                    if medidas[v] and (v == candidatas[-1] or candidatas[candidatas.index(v) + 1] not in PAK_UE.get(formato, ())):
                        break
                melhor = max(medidas, key=medidas.get)
                if not medidas[melhor]:
                    raise Falha("nenhuma versão do Unreal tirou modelo ou textura da amostra (o jogo pode só ter dados aqui)")
                if len(medidas) > 1:
                    self.decidir("versao-ue", "Testei {}: fico com {}.".format(", ".join(f"{k} ({n})" for k, n in medidas.items()), melhor), escolha=melhor)
                f.write(f"\n== tudo com {melhor or 'versão detectada'}\n".encode())
                f.flush()
                n = exportar(melhor, out, ["*" + e for e in sorted({os.path.splitext(p)[1] for p in pacotes})], f)
            if self.cerebro and self.digital and melhor:
                self.cerebro.guardar(self.digital, "versao-ue", melhor)
            return f"{n} arquivos em unreal/modelos/{f' ({melhor})' if melhor else ''}"
        self.interna("umodel", "Modelos em glTF e texturas em PNG (UEViewer)", tudo, saida=out, principal=False, precisa=["umodel"], com_log=True)

    def r_unreal_pkg(self, alvo, ident, prof):
        """Um pacote solto do Unreal 1 a 4 (.upk, .utx, .uasset…)."""
        pasta = self.dir("unreal/arquivos")
        base = os.path.splitext(alvo)[0]
        for c in {alvo, *(base + e for e in (".uexp", ".ubulk", ".uptnl"))}:
            if os.path.isfile(c):
                shutil.copy2(c, pasta)
        if alvo.lower().endswith((".uasset", ".umap")) and not os.path.isfile(base + ".uexp"):
            self.proximo("O .uasset costuma vir com um .uexp do mesmo nome. Sem ele só saem os nomes: mande a pasta (ou um .zip) com os dois.")
        self.rendeu("recursos", "unreal")
        self.modelos_unreal(pasta, 11)

    # ── Switch ──

    def r_switch(self, alvo, ident, prof):
        chaves = chaves_do_switch()
        if not chaves:
            return self.trancado(SEM_CHAVE_SWITCH)
        out = self.dir("switch")
        if self.externa("nxextractor", "Abrir o jogo de Switch (nxextractor)", ["nxextractor", "extrair", alvo, "-o", out, "--prod", chaves,
                        *(["--title", t] if os.path.isfile(t := os.path.join(os.path.dirname(chaves), "title.keys")) else [])], precisa=["nxextractor"], saida=out,
                        sucesso=lambda: self.etapas[-1].rc == 0 and tem_arquivos(out), resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em switch/"):
            self.rendeu("recursos", "switch")
            self.proximo("Para trocar o formato do jogo (NSP, NSZ, NX), no terminal: nxextractor converter ARQUIVO --para nsz.")
        return None

    # ── papel de parede ──

    def r_repkg(self, alvo, ident, prof):
        out = self.dir("papel-de-parede")
        if self.externa("repkg", "Imagens do papel de parede (RePKG)", ["repkg", "extract", alvo, "-o", out, "--overwrite"], precisa=["repkg"], saida=out,
                        sucesso=lambda: tem_arquivos(out), resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em papel-de-parede/", aceita_rc=True):
            self.rendeu("recursos", "papel-de-parede")

    # ── som de jogo ──

    def r_som_jogo(self, alvo, ident, prof):
        if self.quer("recursos", "wav", "mp3", "ogg"):
            self.sons_de_jogo([alvo])

    def sons_de_jogo(self, arqs, raiz=None):
        """Os sons dos formatos próprios de jogos em WAV; dali, para MP3 ou OGG se foi o que se pediu."""
        out = self.dir("som")

        def tirar(log):
            n, ruins = 0, 0
            with open(log, "ab") as f:
                for a in arqs:
                    rel = os.path.splitext(os.path.relpath(a, raiz) if raiz else os.path.basename(a))[0]
                    dest = seguro(out, rel)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    f.write(f"\n== {a}\n".encode())
                    f.flush()
                    r = subprocess.run([achar("vgmstream-cli"), "-I", "-m", a], stdout=subprocess.PIPE, stderr=f, stdin=subprocess.DEVNULL, timeout=600)
                    try:
                        total = json.loads(r.stdout.decode(errors="replace").splitlines()[0])["streamInfo"]["total"]
                    except (ValueError, IndexError, KeyError, TypeError):
                        ruins += 1
                        continue
                    argv = ["-s", "1", "-S", "0", "-o", dest + "-?s.wav"] if total > 1 else ["-o", dest + ".wav"]
                    subprocess.run([achar("vgmstream-cli"), "-i", *argv, a], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=3600)
                n = contar_arquivos(out, ".wav")
            if not n:
                raise Falha("o vgmstream não reconheceu o som")
            return f"{n} sons em som/" + (f"; {ruins} arquivos não eram som" if ruins else "")
        if not self.interna("vgmstream", "Passar o som do jogo para WAV (vgmstream)", tirar, saida=out, principal=True, precisa=["vgmstream-cli"], com_log=True):
            return
        for d in ("recursos", "wav"):
            self.rendeu(d, "som")
        prontos = [os.path.join(out, n) for n in nomes_da_pasta(out)]
        if self.destino in ("mp3", "ogg"):
            if len(prontos) == 1:
                self.converter_midia(prontos[0], self.destino)
            else:
                self.lote(out)
        elif self.destino == "wav" and len(prontos) == 1:
            self.saiu("wav", prontos[0])

    # ── falas ──

    def legendas(self):
        """As falas na língua pedida: de um som ou vídeo, direto; de um jogo, depois de tirar os sons dele."""
        if self.ident["tipo"] == "comum":
            return self.legendar_um([self.alvo])
        lingua, self.destino, self.lingua = self.lingua, "recursos", None  # os textos do jogo não importam aqui
        try:
            self.receita(self.alvo, self.ident)
        finally:
            self.destino, self.lingua = "legenda", lingua
        # Do que a receita avisou, aqui só interessa o que impediu de chegar nos sons.
        self.proximos, self.manuais = [(t, True) for t in self.trancados], len(self.trancados)
        lista = self.sons_do_jogo()
        if not lista:
            self.vazio = True
            return self.proximo("Não achei som nem vídeo aí dentro. Se o jogo baixa as vozes à parte (OBB, pasta de dados), rode o motor nessa pasta.")
        if len(lista) == 1:
            lista[0][1] = os.path.basename(lista[0][1])
        onde = os.path.join(self.saida, "logs", "falas.json")
        with open(onde, "w", encoding="utf-8") as f:
            json.dump(lista, f, ensure_ascii=False)
        if len(lista) == 1:
            self.legendar_um(["--lista", onde])
        elif self.ouvir_falas(["--lista", onde], self.dir("legendas")):
            self.rendeu("legenda", "legendas")
            self.proximo("O legendas.csv abre em planilha, com cada frase, o tempo e a tradução. O legendas.txt traz tudo num arquivo só, para um porte mostrar na tela.")

    def legendar_um(self, o_que):
        """Um som ou vídeo só: as legendas saem soltas, sem zip."""
        pronto = self.dir("pronto")
        if not self.ouvir_falas(o_que, pronto):
            return
        feitos = sorted((".legendado." not in n, not n.endswith(f".{self.lingua}.srt"), n) for n in nomes_da_pasta(pronto))
        for sem_video, falada, n in feitos:
            self.saiu("legenda", os.path.join(pronto, n), nome="Vídeo com as legendas dentro" if not sem_video else "Legendas na língua falada" if falada else None)
        if not feitos[0][0]:
            self.proximo(f"O vídeo legendado tem as duas legendas dentro: escolha a faixa em {idioma.nome(self.lingua)} no player. Para usar o .srt, deixe-o ao lado do vídeo, "
                         "com o mesmo nome.")

    def sons_do_jogo(self):
        """[[caminho, nome]] dos sons e vídeos: os soltos na pasta do jogo e os que a receita tirou dos pacotes."""
        # Num APK as vozes também podem estar no OBB; e o próprio APK, que é um zip, abre direto se o apktool não deu conta dele.
        zips = [(os.path.join(self.saida, "apks", "obb", n), "obb") for n in nomes_da_pasta(os.path.join(self.saida, "apks", "obb"))]
        if not any(os.path.isdir(p) for ps in self.rende.values() for p in ps):
            zips.append((self.alvo, "sons"))
        for c, d in zips:
            if zipfile.is_zipfile(c) and extrair_zip_seguro(c, self.dir(d), lambda n: n.lower().endswith(MIDIAS["som"] + MIDIAS["video"] + SONS_JOGO_EXT)):
                self.rendeu("recursos", d)
        por, de_jogo, vistos, base = {}, [], set(), os.path.abspath(self.saida)
        # O que o motor tirou vem antes: se a saída fica dentro da pasta do jogo, cada som entra uma vez só, com o nome mais curto.
        for r in dict.fromkeys(os.path.abspath(p) for p in [*(p for ps in self.rende.values() for p in ps), self.alvo] if os.path.isdir(p)):
            nomes = [n for n in nomes_da_pasta(r) if os.path.join(r, n) not in vistos]
            vistos.update(os.path.join(r, n) for n in nomes)
            por[r] = [n for n in nomes if n.lower().endswith(MIDIAS["som"] + MIDIAS["video"])]
            de_jogo += [os.path.join(r, n) for n in nomes if n.lower().endswith(SONS_JOGO_EXT)]
        som = os.path.join(base, "som")
        if de_jogo and som not in por:  # uma pasta só com sons de jogo a receita já converteu
            self.sons_de_jogo(de_jogo, os.path.commonpath([os.path.dirname(c) for c in de_jogo]))
            por[som] = nomes_da_pasta(som)
        nome = {}
        for r in (r for r, nomes in por.items() if nomes):
            n = os.path.relpath(r, base) if r.startswith(base + os.sep) else os.path.basename(r)
            while n in nome.values():
                n += "_"
            nome[r] = n
        return [[os.path.join(r, n), n if len(nome) == 1 else nome[r] + "/" + n] for r in nome for n in por[r]]

    def ouvir_falas(self, o_que, out):
        """O legendar ouve, traduz e escreve em OUT. True se havia fala."""
        def log():
            return ler_texto(os.path.join(self.saida, self.etapas[-1].log))

        if not self.externa("legendar", f"Ouvir as falas e legendar em {idioma.nome(self.lingua)} (Whisper)", [
                "legendar", *o_que, "--saida", out, "--para", self.lingua, "--modelo", lambda: "leve" if self.esforco.id < "N2" else "auto"], precisa=["legendar", "ffmpeg"], saida=out,
                rede=None if voz_aqui() else "os modelos que ouvem e traduzem vêm do Hugging Face na primeira vez (de 0,5 a 2,2 GB)",
                sucesso=lambda: self.etapas[-1].rc in (0, 3), aceita_rc=True, dica_falha=lambda: " ".join(self.disse("erro")[-1:]),
                resumo_ok=lambda: re.findall(r"^\d+ frases? em .+$|^nenhuma fala em .+$", log(), re.M)[-1]):
            return False
        for t in self.disse("aviso"):
            self.manual(t)
        if self.etapas[-1].rc == 3:
            self.vazio = True
            self.proximo("Não ouvi nenhuma fala: não há o que legendar.")
        return not self.vazio

    # ── imagem de disco e firmware ──

    def r_disco(self, alvo, ident, prof):
        """Um disco inteiro num arquivo: sistema de arquivos, firmware, partição do Android."""
        pasta = os.path.join(self.saida, "extraido" if not prof else f"extraido-{prof}")

        def sete(log):
            shutil.rmtree(pasta, ignore_errors=True)
            os.makedirs(pasta)
            with open(log, "ab") as f:
                rc = subprocess.run([achar("extrair"), alvo, pasta], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL).returncode
            if rc or not tem_arquivos(pasta):
                raise Falha(f"o extrair não abriu esta imagem (saída {rc})")
            return f"{contar_arquivos(pasta)} arquivos em {self.rel(pasta)}/"
        r = self.resolver("disco", [
            Rota("extrair", "o extrair da bancada", lambda: self.interna("extrair", "Abrir a imagem de disco", sete, saida=pasta, principal=True, com_log=True,
                                                                        precisa=["extrair"]), 1),
            Rota("binwalk", "o binwalk", lambda: self.binwalk(alvo, pasta), 0.5, {"entrada": 0.8, "versao": 0.8, "zip_ruim": 0.8, "ferramenta": 1}),
        ])
        if not r:
            return self.trancado("A imagem não abriu. Se for uma partição cifrada do Android, ela só abre no próprio aparelho.")
        self.rendeu("recursos", pasta)
        # Um disco de sistema traz centenas de programas: só segue sozinho quando há uma coisa só para abrir.
        dentro = analisar_pasta(pasta)
        if len(dentro) == 1 and prof < 2:
            self.r_pasta(pasta, ident, prof + 1)
        elif dentro:
            self.proximo("Para continuar, rode o motor no que interessar, como {}.".format(", ".join(self.rel(c) for _, c in dentro[:3])))
        return None

    def binwalk(self, alvo, pasta, principal=True):
        """Procura e abre, um dentro do outro, os arquivos e sistemas de arquivos que ALVO traz."""
        def abrir(log):
            bruto = self.soltar("binwalk")
            with open(log, "ab") as f:
                # Sem os achados que não rendem nada: o próprio arquivo cortado em pedaços iguais.
                rc = subprocess.run([achar("binwalk"), "-e", "-M", "-d", bruto, alvo], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    cwd=bruto, timeout=3600).returncode
            tirados = os.path.join(bruto, os.path.basename(alvo) + ".extracted")
            if not os.path.isdir(tirados) or not tem_arquivos(tirados):
                raise Falha(f"o binwalk não achou nada para abrir (saída {rc})")
            shutil.rmtree(pasta, ignore_errors=True)
            shutil.move(tirados, pasta)
            return f"{contar_arquivos(pasta)} arquivos em {self.rel(pasta)}/"
        return self.interna("binwalk", "Procurar o que há dentro (binwalk)", abrir, saida=pasta, principal=principal, precisa=["binwalk"], com_log=True)

    # ── Apple ──

    def r_car(self, alvo, ident, prof):
        self.imagens_car([alvo], self.dir("imagens"))

    def imagens_car(self, cars, out, principal=True):
        def tirar(log):
            with open(log, "ab") as f:
                for i, c in enumerate(cars):
                    dest = out if len(cars) == 1 else os.path.join(out, f"{i + 1}-{os.path.basename(os.path.dirname(c))}")
                    os.makedirs(dest, exist_ok=True)
                    subprocess.run([achar("carutil"), "extract", "-o", dest, c], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=3600)
            if not tem_arquivos(out):
                raise Falha("não saiu nenhuma imagem")
            return f"{contar_arquivos(out)} imagens em {self.rel(out)}/"
        if self.interna("carutil", "Imagens do Assets.car (carutil)", tirar, saida=out, principal=principal, precisa=["carutil"], com_log=True):
            self.rendeu("recursos", self.rel(out))

    def clickteam_ios(self, alvo, app=None):
        """Jogo Clickteam Fusion para iPhone: imagens, sons e dados do .cci."""
        out = self.dir("clickteam/ios")
        if self.externa("pbdump", "Recursos do jogo Clickteam de iPhone (pbdump)", ["pbdump", alvo, out, *(["--app-dir", app] if app else [])], precisa=["pbdump"],
                        saida=out, sucesso=lambda: self.etapas[-1].rc == 0 and tem_arquivos(out), resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em clickteam/ios/"):
            self.rendeu("recursos", "clickteam/ios")
            return True
        return False

    # ── formato desconhecido ou só descrito ──

    def estrutura(self, alvo):
        """Os campos do arquivo por escrito, se ele for de um dos formatos descritos no Kaitai ou no ImHex."""
        out = os.path.join(self.saida, "estrutura.txt")

        def com(nome, argv, titulo):
            def f():
                r = subprocess.run([achar(argv[0]), *argv[1:], alvo], capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
                if r.returncode or not r.stdout.strip():
                    raise Falha((r.stderr or r.stdout).decode(errors="replace").strip().split("\n")[-1][:200] or "formato fora da lista")
                with open(out, "wb") as g:
                    g.write(r.stdout[:20 << 20])
                return "campos do arquivo em estrutura.txt"
            return lambda: self.interna(nome, titulo, f, saida="estrutura.txt", precisa=[argv[0]])
        return self.resolver("estrutura", [Rota("kaitai", "as descrições do Kaitai", com("kaitai", ["kaitai"], "Ler a estrutura do arquivo (Kaitai Struct)"), 1),
                                           Rota("padroes", "os padrões do ImHex", com("padroes", ["imhex", "campos"], "Ler a estrutura do arquivo (padrões do ImHex)"), 0)])

    def projeto_do_jogo(self, nomes):
        """Um porte deste jogo que já está entre os repositórios da bancada."""
        for e, jogo, repos in PROJETOS:
            if any(e.search(n) for n in nomes):
                self.proximo(f"{jogo}: já há um projeto de porte deste jogo na bancada, em /opt/workbench ({repos}). O PROJETOS.md de lá diz como usar.")
                return True
        return False
