"""Traduzir os textos de cada tipo de arquivo sem mexer em mais nada: o que é achado, o que volta e o que fica igual; e o que o motor
entrega de um app, um jogo, um documento ou um site. Quem traduz é um programa de mentira, que só põe uma palavra na frente.

uso: python3 -I traducoes.py [filtro...]      (o rodar.py também roda isto, com o filtro "traduz")
"""

import base64
import concurrent.futures
import csv
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib

AQUI = os.path.dirname(os.path.realpath(__file__))
ROOTFS = os.path.join(os.path.dirname(AQUI), "rootfs")
sys.path[:0] = [AQUI, ROOTFS, os.path.join(ROOTFS, "portes", "legendas")]
import amostras  # noqa: E402
import antigos  # noqa: E402
import idioma  # noqa: E402
import jogos_traduzidos  # noqa: E402
import textos  # noqa: E402
import textos_jogos  # noqa: E402
import traducao  # noqa: E402
import velharias  # noqa: E402
from jogos_traduzidos import de_dentro  # noqa: E402

# Um app de prova, montado com o aapt2: textos com marcas, plurais, listas, francês, português e tela deitada.
ARSC = ("c-q~R-)|d55Xa}vKXP{M)+GthsFgNVQ>cWJrUWQKNC--xQXfzowMD9Awz;)^?fUlEy-RE%L>_p6N8b7eAORBpMfn4G>>t4Y5x%?Lkdx&Isq$0L`gnKdW_RXhXEvl3wVFf$SuWC}kmwD}F*xNRhKo)hdK26PUw{W72S0+}!C&BS@B;i}mtyT2"
        "xCTB4w?P;5z!UI2_!;~XO!n@8<>kAA$4nKP<w6e)Q$1D~L6<J=@{A3H7A#jxWg=zyKrk~<8B5gxwOVU2lSxl7DSA1z+fLjUW+JbwY;JGfcz5f)_dmG#;WkfWt&(_~Ki-Q)55_w}#BRSmbzo?9^-Ce8dWWrTUNNieYgMoT-xqA{#+4WrNov;V"
        "!iC%UTZUcMh<1FrX@f&teT0@$qj4|in(c5sq*~3+bLj31J!U;_Y%mWvKF&GJBu{h0#J+tS^D&(Bj|N)wJ|5(GX0|sr#7GP?sn(V5Z`hP5gTy{Y0J9AElOpDLpU~o>7G^{8u_|(`lYD(NlvJ%6iEITyL7k3^jLC75_F1eBQi>Y4p8qlAS__T9"
        "ci>FWLiCv$is!#^jVd8(fF*E*r;V`+7Qi{s^7Zi=IPd32rH4Wm{0ieApjV`+PwS{3O@j6y4=JO>X#|b%ugK7=`!HYg&w>-"
        "3?Y$AkTFLHuX?_;G4zBthtPw}{H2%k~TN8>g)=4^zqQZ6O0`e*`w|3Iyw2pt9_k>cM!Nl(izrPQJc1wQGdA}=Q6<h;b;1;+8?tw>O4`kpwTMI3dp{ct2To%Hh?(!tFh0E;})rk6X?MYF@v#gtPlv=ypSE?^X*J_d&CIj1tSRs@2Db?%W7AhC"
        "9En;ilY}%pA`#eGEMkdKcx6l%HCLc@Kg<;3lV1Qp(`ko-%r9UU1>GU@CPv&r@Z@W9}<UqrTk02tdoS(>U-"
        "t>0C47)QWJ6i|#8<w2z#NNg~I9W#z=M;a0ZVuh(TKGTTl^MP(bN4;j(|&iS<hwfM`_SJx^Ym@cqFOqOy3c<&@#W?fAJdlWyQ;eft26epy2Ghji-"
        "Ji{+cl%P#f&?|-w$@bufR9H{|<dVYd)Wmm+M}xdU?UiUVlvG_&ge3_IA|tve(m@DY@n4vtDj{Iq-S-iB8W$_!2odI^`+9E62I$<9K#T96kN==P?~aXG&K-kL9U+F8xn_vi#G#G^hN~jJS^Duy_2wx-Cp`")
TELA = ("c-n=LK~LK-6vv<AmZl+vf`)|94&{cbjfmT{8xlpDR0an$G%jFLmsm7Ol^6jh;KqTEz>(t)JMU9$pJHENT(|ulToFYeUi8y*o}d5z+veobh!Zh-OS_C{j%;9jNKa7*(_jg7!5a7gw!l7+K!a;=3+};p@B{n?j-"
        "v*|xfaLd`y+9Yp6Y`$HP8{YTJ|@R>NwI=t7&;|Qlt`1^YdYvXqo5@nTMGgYn3MCc|#O8MXW{_<hs3q(z|Aj@Ap+AMb<9_(e`<Lt9P*Zsn_2?n`!x?<QXk2?8#A>#<FuH!jpHMp~zyHEmO1kH9gHbiHIdN8X_5FDNJ{}k=EmnL6C=$j77d`Cs"
        "v^li1A5~$vl`edtNS*{CzGnHKZ%%(hAQ0lNkF2{(uLt%^2GOxx?5u&KR*aEk0g3{X@(k&zd_!y<e)EXkz>ZpJU&p=(F=KQQKrw<CU7xx-"
        "0dXn6_F|#SV{J^t28|=d!B*_Zj_3tp<F68uzW<R7uaFdZE_<ZQExux96{VGoEisds&^rbG>wa<KDA+-ZOXdn&*kXy7gzYTUM`C@>li2EAKXWANIm~{s(PM)hh")

FICHA = ("c-obdyGjE=6o&uF8nYU65iJz#>_ihRgkY(yh#-iCjV4}#*%)@$V5ems#?sQ-=kO7H1N~;0m~}CrGyHqb{O39+lR%+nW+bCEofV{-ChIh#SHUJY0z>c&Ucei82Q4EVfFT%xSMULf>gik;x<pD9Me3@rV|8?^6WCY@%pIImSBh_}Yxs1E&!XCBkp?h5Y`=T0"
         "{=sXXZwIDN%?K$Kw5=Uv38s%N#-odr$}j_Vk8>M6{jRj38%`;<T{YPW_8YQAcqMA&GBtc(O_%Q$8RMI{^UsQ*%h2a^<vdcjC9HNj4Nf+0a!1Qt>VfYazV-$KqT5tBchi(sT=%x~E0-nGp6=arI#cHIpP0k%8HRWyuH!9Wr!GC2kk@73m@x|lV+J5D8j}E-"
         "I(4i~`ee<z9Q+pWqYQ7?9Qrc5=-;IE3%nh@zV11mv-3d@ir!vE&U<d&a|^jxt5-5y&G&KO>y7)U`aTMoK1?QVWqgNR{=nZgpUc*0<?dSYHB6?4Ci(0?>oLg9ZXEX;Z)azw%=!yFAI8D")


def cru(t):
    return zlib.decompress(base64.b85decode(t))


def zipar(itens):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in itens.items():
            z.writestr(zipfile.ZipInfo(n, (2020, 1, 1, 0, 0, 0)), t)
    return b


def comando(cod, *ps):
    return {"code": cod, "indent": 0, "parameters": list(ps)}


MAPA = json.dumps({"displayName": "Old Village", "note": "<fog: 1>", "events": [None, {"id": 1, "name": "EV001", "pages": [{"list": [
    comando(101, "Actor1", 0, 0, 2, "Harold"), comando(401, "I have been looking for you all day, \\N[1]. The"), comando(401, "elder wants to see you."),
    comando(401, "\\C[2]Hurry!\\C[0]"), comando(102, ["Go now", "Not yet"], 1, 0, 2, 0), comando(355, "$gameVariables.setValue(1, 'Hello there')"),
    comando(405, "Many years later"), comando(0)]}]}]}, separators=(",", ":")).encode()

PO = r"""# Traduções
msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\n"

#: main.c:10
msgid "Open file"
msgstr ""

msgctxt "menu"
msgid "Save"
msgstr "Guardar"

msgid "%d file"
msgid_plural "%d files"
msgstr[0] ""
msgstr[1] ""

msgid ""
"First line\n"
"Second line"
msgstr ""
"""

RPY = r"""init python:
    nome = "nao_mexer"
    titulo = _("The long road")

define e = Character("Eileen", color="#c8ffc8")

label start:
    scene bg room
    play music "theme.ogg"
    e happy "You've created a new {b}game{/b}, [player_name]!"
    "It was a quiet night."
    menu:
        "What should I do?"
        "Open the door":
            jump aberta
        "Wait" if pontos > 3:
            pass
    $ renpy.notify("nada")
    return
"""

STRINGS = """<?xml version="1.0" encoding="utf-8"?>
<resources xmlns:xliff="urn:oasis:names:tc:xliff:document:1.2">
    <!-- um comentário -->
    <string name="app_name">Star Farm</string>
    <string name="oi">It\\'s <b>ready</b>, <xliff:g id="n">%1$s</xliff:g> &amp; friends</string>
    <string name="cd"><![CDATA[Tap <a href="x">here</a>]]></string>
    <string name="ref">@string/app_name</string>
    <string name="fixo" translatable="false">Trecompi Studio</string>
    <plurals name="vidas">
        <item quantity="one">%d life left</item>
        <item quantity="other">%d lives left</item>
    </plurals>
</resources>
"""

PAGINA = """<!doctype html>
<html><head><title>My farm</title><style>p { color: red }</style>
<meta name="description" content="All about the farm"><script>var a = "Hello there friend";</script></head>
<body><h1>Welcome &amp; enjoy</h1>
<p>Come to <a href="visit.html">visit
 us</a> on <b>Sunday</b>.</p>
<pre>make all install</pre><img src="cow.png" alt="A brown cow"><input type="submit" value="Send now">
<ul><li>Milk &lt; 2 L</li><li translate="no">Trecompi Studio</li></ul></body></html>
"""

PALAVRA = """<w:document><w:body><w:p><w:pPr><w:b/></w:pPr><w:r><w:t>Dear </w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">Mary </w:t></w:r><w:r><w:rPr>\
<w:b/><w:lang w:val="en-US"/></w:rPr><w:t>Jones,</w:t></w:r></w:p><w:p><w:r><w:t>See you</w:t></w:r><w:r><w:rPr><w:lang w:val="en-US"/></w:rPr><w:t> soon.</w:t></w:r></w:p>\
<w:p><w:r><w:t>42</w:t></w:r></w:p></w:body></w:document>"""

ODT = """<office:document-content><office:body><office:text><text:h text:outline-level="1">The river</text:h><text:p text:style-name="P1">It runs <text:span text:style-name="T1">\
very fast</text:span> here.</text:p></office:text></office:body></office:document-content>"""


def texto_unreal(t):
    return textos.Locres.escreve(t)


def locres(v):
    """Um .locres da versão V com um espaço de nomes e três textos, dois iguais."""
    itens = [("Menu_Start", "Start game"), ("Menu_Quit", "Quit to desktop"), ("Start2", "Start game"), ("Icon", "T_Icon_01")]
    r = b""
    if v == 0:
        r = struct.pack("<I", 1) + texto_unreal("UI") + struct.pack("<I", len(itens))
        return r + b"".join(texto_unreal(k) + struct.pack("<I", 7) + texto_unreal(t) for k, t in itens)
    unicos = list(dict.fromkeys(t for _, t in itens))
    h = struct.pack("<I", 9) if v >= 2 else b""
    r = (struct.pack("<i", len(itens)) if v >= 2 else b"") + struct.pack("<I", 1) + h + texto_unreal("UI") + struct.pack("<I", len(itens))
    r += b"".join(h + texto_unreal(k) + struct.pack("<Ii", 7, unicos.index(t)) for k, t in itens)
    fim = struct.pack("<i", len(unicos)) + b"".join(texto_unreal(t) + (struct.pack("<i", sum(x == t for _, x in itens)) if v >= 2 else b"") for t in unicos)
    return textos.Locres.MAGIA + bytes((v,)) + struct.pack("<q", 25 + len(r)) + r + fim


LATIM = "".join(map(chr, range(32, 127)))


def data_win(fontes=()):
    """GEN8 aponta para o nome do jogo, OBJT para o de um objeto; os outros textos são do código. FONTES: [(nome, letras)]."""
    ts = ["Meu Jogo", "obj_player", "You found a key!", "spr_door.png", "Game over", *(n for n, _ in fontes)]
    corpo, onde = b"", []
    fonte = 8 + 4 + sum(4 + 44 + 4 + (4 + 16) * len(x) for _, x in fontes) if fontes else 0
    base = 8 + (8 + 8) + (8 + 4) + fonte + 8 + 4 + 4 * len(ts)
    for t in ts:
        onde.append(base + len(corpo))
        corpo += struct.pack("<I", len(t)) + t.encode() + b"\0"
        corpo += b"\0" * (-(base + len(corpo)) % 4)
    strg = struct.pack(f"<{len(ts) + 1}I", len(ts), *onde) + corpo
    miolo = b"GEN8" + struct.pack("<III", 8, 1, onde[0] + 4) + b"OBJT" + struct.pack("<II", 4, onde[1] + 4)
    if fontes:
        ini, fichas, lista = 8 + len(miolo) + 8 + 4 + 4 * len(fontes), b"", []
        for (_, letras), nome in zip(fontes, onde[5:]):
            lista.append(ini + len(fichas))
            o = lista[-1] + 44 + 4 + 4 * len(letras)
            fichas += struct.pack("<11I", nome + 4, nome + 4, 12, 0, 0, 32, 127, 0, 0x3F800000, 0x3F800000, 9) + struct.pack(f"<I{len(letras)}I", len(letras), *(o + 16 * i for i in range(len(letras))))
            fichas += b"".join(struct.pack("<8H", ord(a), 0, 0, 5, 9, 6, 0, 0) for a in letras)
        miolo += b"FONT" + struct.pack(f"<II{len(lista)}I", fonte - 8, len(lista), *lista) + fichas
    miolo += b"STRG" + struct.pack("<I", len(strg)) + strg
    return b"FORM" + struct.pack("<I", len(miolo)) + miolo


# (nome, conteúdo, {chave: texto} do que deve ser achado)
CASOS = [
    ("assets/locales/en.json", b'{"menu": {"start": "Start game", "id": "main_menu"},\n "oi": "Hello, {name}!", "img": "images/logo.png", "duas": "Line 1\\nIt is \\"two\\" \\u00e9",'
     b' "dicas": ["First tip", "Second tip"]}',
     {"menu.start": "Start game", "oi": "Hello, {name}!", "duas": 'Line 1\nIt is "two" é', "dicas[0]": "First tip", "dicas[1]": "Second tip"}),
    ("data/items.json", b'[{"id": "iron_sword", "name": "Iron Sword", "description": "A sturdy blade.", "icon": "iron_sword.png", "sound": "Hit Metal"}, {"id": "x", "name": "Key Holder"}]',
     {"[0].name": "Iron Sword", "[0].description": "A sturdy blade."}),
    ("lang/todas.json", b'{"en": {"go": "Go home", "stay": "Stay here"}, "fr": {"go": "Rentrer", "stay": "Rester ici"}}', {"en.go": "Go home", "en.stay": "Stay here"}),
    ("game/longo.rpy", b'label a:\n    """\n    The rain did not stop.\n\n    Nobody\n    came.\n    """\n    "End of the day."\n', {"3": "The rain did not stop.", "5": "Nobody came.", "8": "End of the day."}),
    ("data/gpus.json", json.dumps([{"name": f"NVIDIA GeForce {n}", "vendor": n} for n in range(20)]).encode(), None),
    ("www/data/Map001.json", MAPA, {
        "displayName": "Old Village", "events[1].pages[0].list[0].parameters[4]": "Harold", "events[1].pages[0].list[4].parameters[0][0]": "Go now",
        "events[1].pages[0].list[4].parameters[0][1]": "Not yet",
        "events[1].pages[0].list[1].fala": "I have been looking for you all day, \\N[1]. The elder wants to see you.\n\\C[2]Hurry!\\C[0]", "events[1].pages[0].list[6].fala": "Many years later"}),
    ("www/data/Items.json", json.dumps([None, {"id": 1, "name": "Potion", "description": "Heals 50 HP.", "note": "<Heal: 50>"}]).encode(), {"[1].name": "Potion", "[1].description": "Heals 50 HP."}),
    ("loc/game.csv", 'KEY,Portuguese (pt-BR),English,Notes\nstart,Começar,Start game,button\nquote,,"She said ""no"", then left",line\npath,,ui/start.png,\n'.encode(),
     {"start": "Start game", "quote": 'She said "no", then left'}),
    ("falas.csv", b"id;speaker_id;line\n1;bob;Where are you going?\n2;ann;Far away from here.\n", {"1": "Where are you going?", "2": "Far away from here."}),
    ("po/pt.po", PO.encode(), {"Open file": "Open file", "Save": "Guardar", "%d file#0": "%d file", "%d file#1": "%d files", "First line\nSecond line": "First line\nSecond line"}),
    ("lang/messages.properties", b"# comentario\ntitle=Star Farm\nlong = One \\\n    two three\nword=Caf\\u00e9 is open\nicon=farm.png\n",
     {"title": "Star Farm", "long": "One two three", "word": "Café is open"}),
    ("pt.lproj/Localizable.strings", '\ufeff/* Tela */\n"start" = "Start \\"now\\"";\nquit = "Quit";\n'.encode("utf-16-le"), {"start": 'Start "now"', "quit": "Quit"}),
    ("lang/en.yml", b"en:\n  menu:\n    start: Start game # botao\n    quit: 'Don''t quit'\n    on: true\n  story: |\n    Once upon a time.\n    The end.\n  tips:\n    - \"Eat well: \\\"daily\\\"\"\n",
     {"en.menu.start": "Start game", "en.menu.quit": "Don't quit", "en.story": "Once upon a time.\nThe end.", "en.tips.-": 'Eat well: "daily"'}),
    ("res/values/strings.xml", STRINGS.encode(), {
        "app_name": "Star Farm", "oi": "It's <b>ready</b>, <xliff:g id=\"n\">%1$s</xliff:g> & friends", "cd": 'Tap <a href="x">here</a>', "vidas#one": "%d life left", "vidas#other": "%d lives left"}),
    ("Lang.resx", b'<root><resheader name="version"><value>2.0</value></resheader><data name="Ok_Button" xml:space="preserve"><value>Save &amp; close</value></data>'
     b'<data name="Pic" type="System.Drawing.Bitmap, System.Drawing"><value>Some words here</value></data></root>', {"Ok_Button": "Save & close"}),
    ("en.xliff", b'<xliff version="1.2"><file><body><trans-unit id="a"><source>Open the door</source></trans-unit><trans-unit id="b"><source>Close it</source><target>Feche a porta</target>'
     b'</trans-unit></body></file></xliff>', {"a": "Open the door", "b": "Feche a porta"}),
    ("app_en.ts", b'<?xml version="1.0"?>\n<!DOCTYPE TS><TS version="2.1"><context><message><source>Open file</source><translation type="unfinished"></translation></message></context></TS>',
     {"Open file": "Open file"}),
    ("legenda.srt", b"1\r\n00:00:01,000 --> 00:00:03,000\r\nWhere are you\r\ngoing?\r\n\r\n2\r\n00:00:04,000 --> 00:00:05,000\r\n- <i>Home.</i>\r\n- Me too.\r\n",
     {"00:00:01,000": "Where are you going?", "00:00:04,000": "- <i>Home.</i>\n- Me too."}),
    ("legenda.vtt", b"WEBVTT\n\n00:01.000 --> 00:03.000 line:90%\nWhere are you going?\n", {"00:01.000": "Where are you going?"}),
    ("legenda.ass", b"[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\i1}Well, well{\\i0},\\Nhello there\n"
     b"Dialogue: 0,0:00:04.00,0:00:05.00,Default,,0,0,0,,{\\p1}m 0 0 l 10 10{\\p0}\n", {"0:00:01.00": "{\\i1}Well, well{\\i0}, hello there"}),
    ("pagina.html", PAGINA.encode(), {
        "title 1": "My farm", "h1 2": "Welcome & enjoy", "p 3": 'Come to <a href="visit.html">visit us</a> on <b>Sunday</b>.', "li 4": "Milk < 2 L", "@content": "All about the farm",
        "@alt": "A brown cow", "@value": "Send now"}),
    ("word/document.xml", PALAVRA.encode(), {"1": "<1>Dear </1><2>Mary Jones,</2>", "2": "See you soon."}),
    ("xl/sharedStrings.xml", b'<sst><si><t>Total price</t></si><si><t>SUM</t><phoneticPr/></si></sst>', {"1": "Total price", "2": "SUM"}),
    ("content.xml", ODT.encode(), {"text:h 1": "The river", "text:p 2": 'It runs <text:span text:style-name="T1">very fast</text:span> here.'}),
    ("LEIA.md", b"# The farm\n\n* Buy **milk** today\n\n```\nmake all install\n```\n    not this one\n", {"1": "The farm", "2": "Buy **milk** today"}),
    ("historia.txt", "昔々、あるところに\nおじいさんがいました。\n".encode("cp932"), {"1": "昔々、あるところに", "2": "おじいさんがいました。"}),
    ("game/script.rpy", RPY.encode(), {
        "3": "The long road", "5": "Eileen", "10": "You've created a new {b}game{/b}, [player_name]!", "11": "It was a quiet night.", "13": "What should I do?", "14": "Open the door", "16": "Wait"}),
    *((f"Game-v{v}.locres", locres(v), {"UI/Menu_Start": "Start game", "UI/Menu_Quit": "Quit to desktop", "UI/Start2": "Start game"}) for v in range(4)),
    ("data.win", data_win(), {"2": "You found a key!", "4": "Game over"}),
    ("res/layout/tela.xml", cru(TELA), {"TextView/text": "Welcome back, farmer!", "EditText/hint": "Your name"}),
    ("resources.arsc", cru(ARSC), {
        "array/tips#1": "Water the plants every day", "array/tips#2": "Feed the cows", "plurals/lives#one": "%d life left", "plurals/lives#other": "%d lives left", "string/app_name": "Star Farm",
        "string/hello": "Hello, %1$s! You have %2$d coins.", "string/link": "Read our <a;href=https://exemplo.org/termos>terms of use</a>", "string/quoted": "It's \"ready\"\nTap to go on",
        "string/same": "Start", "string/same_again": "Start", "string/same_again@land": "Start lying down", "string/styled": "Tap <b>here</b> to <i>open <u>the shop</u></i> now"}),
    # No meio de um programa, isto não é para uma pessoa.
    ("org/apache/commons/regras.txt", b'"ou" "" "" "u"\n"th" "" "" "t"\n', None),
    ("lang/regras.txt", b'"ou" "" "" "u"\n"th" "" "" "t"\n"a b" "" "" "Hello there"\n', None),
    ("pacote/config.xml", b"<config><name>My nice app</name></config>", None),
    ("app/main.ts", b'export const a = "Hello there my friend";\n', None),
]
SOLTOS = {"falas.csv", "historia.txt", "LEIA.md", "legenda.srt", "pagina.html"}  # estes só quando alguém pede
SEM_VOLTA = {"game/longo.rpy", "data.win", "res/layout/tela.xml", "resources.arsc", "en.xliff", "app_en.ts", "xl/sharedStrings.xml", "word/document.xml", "po/pt.po", "www/data/Map001.json", "legenda.ass", "legenda.srt", "pagina.html", "lang/messages.properties", "lang/en.yml"}


def ler(nome, dados):
    dentro = nome == "content.xml" or nome.startswith(("word/", "xl/"))
    return textos.de_dentro(nome)(dados, nome) if dentro else textos.ler(nome, dados, nome in SOLTOS)


def ja(t, palavra="Já"):
    """Uma tradução de mentira que mantém os códigos."""
    return re.sub(r"^((?:<[^/][^>]*>|\{\\[^}]*\}|- )*)", rf"\1{palavra} ", t)


def ler_e_gravar():
    """Cada formato: acha só o que é para uma pessoa ler; sem trocas sai idêntico; com trocas, volta o que foi posto; e destrocado, é o original."""
    for nome, dados, espera in CASOS:
        x = ler(nome, dados)
        assert (x and x.itens) == espera, f"{nome}: achou {x and x.itens}"
        if not x:
            continue
        assert x.gravar({}) == dados, f"{nome}: sem trocas saiu diferente"
        trocado = x.gravar({c: ja(t) for c, t in x.itens.items()})
        y = ler(nome, trocado)
        assert y, f"{nome}: não li o que gravei: {trocado[:900]}"
        voltou, posto = [re.sub(r"\s+", " ", t) for t in y.itens.values()], [re.sub(r"\s+", " ", ja(t)) for t in espera.values()]
        if nome == "historia.txt":  # a codificação dele não tem o á
            assert x.avisos and voltou == [t.replace("á", "a") for t in posto], (nome, voltou, x.avisos)
            continue
        assert voltou == posto, f"{nome}: voltou {voltou}"
        if nome not in SEM_VOLTA and not nome.startswith("Game-v"):  # nos da Unreal, os textos novos entram no fim da lista
            de_novo = y.gravar(dict(zip(y.itens, espera.values())))
            assert de_novo == dados, f"{nome}: destrocado ficou {de_novo[:700]}"


def caso(nome):
    return next(ler(n, d) for n, d, _ in CASOS if n == nome)


def tem(b, *partes):
    for p in partes:
        assert p.encode() in b, f"falta {p!r} em {b.decode('utf-8', 'replace')[:1500]}"


def do_jeito_do_arquivo():
    """O texto novo entra escrito como cada formato pede."""
    tem(caso("assets/locales/en.json").gravar({"duas": 'Diz "não"\nsim'}), r'"Diz \"n\u00e3o\"\nsim"')
    tem(caso("loc/game.csv").gravar({"start": "Começar, já"}), 'start,Começar,"Começar, já",button')
    assert caso("loc/game.csv").prontas["pt-BR"] == {"start": "Começar"}
    tem(caso("po/pt.po").gravar({"Open file": "Abrir", "First line\nSecond line": "Uma\nDuas"}), 'msgid "Open file"\nmsgstr "Abrir"', 'msgstr ""\n"Uma\\n"\n"Duas"\n')
    tem(caso("lang/messages.properties").gravar({"title": "Fazenda é 😀"}), r"title=Fazenda \u00e9 \ud83d\ude00")
    tem(caso("lang/en.yml").gravar({"en.menu.start": 'Vá: "já"', "en.menu.quit": "D'água", "en.story": "Era uma vez.\nFim."}),
        r'start: "Vá: \"já\"" # botao', "quit: 'D''água'", "story: |\n    Era uma vez.\n    Fim.\n")
    tem(caso("res/values/strings.xml").gravar({"oi": "Está <b>pronto</b>, <xliff:g id=\"n\">%1$s</xliff:g> & \"Zé\" d'Ávila", "cd": 'Toque <a href="x">aqui</a>'}),
        r"""Está <b>pronto</b>, <xliff:g id="n">%1$s</xliff:g> &amp; \"Zé\" d\'Ávila</string>""", '<![CDATA[Toque <a href="x">aqui</a>]]>')
    tem(caso("en.xliff").gravar({"a": "Abra a porta", "b": "Feche"}), "<source>Open the door</source><target>Abra a porta</target></trans-unit>", "<source>Close it</source><target>Feche</target>")
    tem(caso("app_en.ts").gravar({"Open file": "Abrir <já>"}), "<source>Open file</source><translation>Abrir &lt;já&gt;</translation>")
    tem(caso("pagina.html").gravar({"p 3": '<b>Domingo</b>, venha <a href="visit.html">nos visitar</a> & traga pão', "@alt": 'Uma vaca "marrom"'}),
        '<p><b>Domingo</b>, venha <a href="visit.html">nos visitar</a> &amp; traga pão</p>', 'alt="Uma vaca &quot;marrom&quot;"')
    tem(caso("word/document.xml").gravar({"1": "<2>Maria Silva</2>, <1>querida</1>"}), "<w:t xml:space=\"preserve\">querida</w:t>", "Maria Silva, </w:t></w:r><w:r><w:rPr><w:b/><w:lang")
    mapa = json.loads(caso("www/data/Map001.json").gravar({"events[1].pages[0].list[1].fala": "Passei o dia inteiro à sua procura, \\N[1]. O ancião quer muito falar com você sobre a "
                                                                                             "estrada velha.\n\\C[2]Corra!\\C[0]"}))
    linhas = [c["parameters"][0] for c in mapa["events"][1]["pages"][0]["list"][1:4]]
    assert linhas == ["Passei o dia inteiro à sua procura, \\N[1]. O", "ancião quer muito falar com você sobre a estrada", "velha.\n\\C[2]Corra!\\C[0]"], linhas
    novo = caso("resources.arsc").gravar({"string/styled": "Toque <b>aqui</b> para <i>abrir <u>a loja</u></i>", "string/same": "Começar"}, "pt-BR")
    x = textos.ler("resources.arsc", novo)
    assert x.itens["string/styled"] == "Toque <b>aqui</b> para <i>abrir <u>a loja</u></i>" and x.itens["string/same_again"] == "Start"
    assert x.prontas == {"fr": {"string/app_name": "Ferme", "string/same": "Começar"}, "pt-BR": {"string/same": "Começar"}}, x.prontas


def num_zip():
    """Um livro: só as partes com texto mudam, e o mimetype continua o primeiro, sem compressão."""
    pag = "<html><body><p>The river runs.</p></body></html>"
    b = zipar({"mimetype": "application/epub+zip", "OEBPS/a.xhtml": pag, "OEBPS/b.xhtml": pag.replace("runs", "sleeps"), "OEBPS/estilo.css": "p {}"})
    with tempfile.NamedTemporaryFile(suffix=".epub") as f:
        f.write(b.getvalue())
        f.flush()
        x = textos.Zip(f.name)
        assert x.itens == {"OEBPS/a.xhtml!p 1": "The river runs.", "OEBPS/b.xhtml!p 1": "The river sleeps."}, x.itens
        with zipfile.ZipFile(io.BytesIO(x.gravar({"OEBPS/b.xhtml!p 1": "O rio dorme."}))) as z:
            assert z.namelist()[0] == "mimetype" and z.read("OEBPS/a.xhtml").decode() == pag and b"<p>O rio dorme.</p>" in z.read("OEBPS/b.xhtml")


def um_por_lingua():
    """Quem traz um arquivo por língua: traduz-se um só, aproveita-se o que já houver, e os das outras línguas ficam como estão."""
    for nomes, para, espera, fora in (
            ("i18n/en.json i18n/fr.json i18n/de.json logo.json", "pt-BR", [("i18n/en.json", None, "i18n/pt-BR.json")], 2),
            ("i18n/en.json i18n/pt-BR.json", "pt-BR", [("i18n/en.json", "i18n/pt-BR.json", None)], 1),
            ("i18n/en.json i18n/pt-PT.json", "pt-BR", [("i18n/en.json", None, "i18n/pt-BR.json")], 1),
            ("res/values/strings.xml res/values-fr/strings.xml res/values-night/strings.xml", "zh-TW", [("res/values/strings.xml", None, "res/values-zh-rTW/strings.xml")], 1),
            ("en.lproj/Main.strings fr.lproj/Main.strings", "es", [("en.lproj/Main.strings", None, "es.lproj/Main.strings")], 1),
            ("loc/en/strings_en_US.txt loc/zh/strings_zh_CN.txt", "ja", [("loc/en/strings_en_US.txt", None, "loc/ja/strings_ja.txt")], 1),
            ("Localization/Game/en/Game.locres Localization/Game/pt-BR/Game.locres", "pt-BR", [("Localization/Game/en/Game.locres", "Localization/Game/pt-BR/Game.locres", None)], 1),
            ("lang/English.lang lang/French.lang", "pt-BR", [("lang/English.lang", None, "lang/Portuguese.lang")], 1),
            ("data/is.json data/no.json data/it.json", "pt-BR", [], 0)):
        nomes = nomes.split()
        r, sobram = textos.conjuntos(nomes, para)
        assert [(c.fonte, c.pronta, c.novo) for c in r] == espera and len(sobram) == fora, (nomes, r, sobram)
    assert caso("lang/todas.json").prontas == {"fr": {"en.go": "Rentrer", "en.stay": "Rester ici"}}, caso("lang/todas.json").prontas


def letras():
    """O jogo só escreve com as letras que a fonte dele tem."""
    x = textos.ler("data.win", data_win([("fnt_fala", LATIM + "áéíóúãõç"), ("fnt_menor", LATIM), ("fnt_pontos", "0123456789")]))
    tem_ = textos.letras_comuns(textos.que_escrevem(x.fontes))
    assert set(x.fontes) == {"fnt_fala", "fnt_menor", "fnt_pontos"} and list(textos.que_escrevem(x.fontes)) == ["fnt_fala", "fnt_menor"] and x.itens == {"2": "You found a key!", "4": "Game over"}, x.itens
    assert textos.caber("Não é “você”…", tem_) == ('Nao e "voce"...'.replace("Nao e", "Não é"), set()) and textos.caber("ação 日", set(map(ord, LATIM))) == ("acao 日", {"日"})
    # Um cmap com o formato 4 e o 12, montado à mão: de A a C, e um emoji.
    quatro = struct.pack(">7H", 4, 32, 0, 4, 4, 1, 0) + struct.pack(">HH H HH HH HH", 0x43, 0xFFFF, 0, 0x41, 0xFFFF, (-0x40) & 0xFFFF, 1, 0, 0)
    doze = struct.pack(">HHIII", 12, 0, 28, 0, 1) + struct.pack(">III", 0x1F600, 0x1F601, 9)
    cmap = struct.pack(">HH", 0, 2) + struct.pack(">HHI", 3, 1, 20) + struct.pack(">HHI", 3, 10, 20 + len(quatro)) + quatro + doze
    fonte = b"\0\1\0\0" + struct.pack(">4H", 1, 0, 0, 0) + b"cmap" + struct.pack(">III", 0, 28, len(cmap)) + cmap
    assert textos.letras_da_fonte(fonte) == {0x41, 0x42, 0x43, 0x1F600, 0x1F601} and textos.letras_da_fonte(b"nada") is None, textos.letras_da_fonte(fonte)


def codigos():
    """O que o programa põe no meio do texto não muda, mesmo quando o modelo estraga."""
    for t, espera in ((r"Use \C[2]the sword\C[0] now\!", [r"\C[2]", r"\C[0]", r"\!"]), ("%1$s has 50% off {0} [b]x[/b]", ["%1$s", "{0}", "[b]", "[/b]"]),
                      ("Hi [player_name], [see this](link)", ["[player_name]"]), ("<color=#ff0>A</color> &amp; $nome 100%", ["<color=#ff0>", "</color>", "&amp;", "$nome"])):
        assert idioma.codigos(t) == espera, (t, idioma.codigos(t))
    import tradutor

    class Falso:
        """Traduz por uma tabela; do que não conhece, come os códigos."""
        def lote(self, pedidos, chegou):
            for i, (t, *_) in enumerate(pedidos):
                chegou(i, {"Hello": "Olá", "Take <1>the sword</1>": "Pegue <1>a espada</1>", "Take": "Pegue"}.get(t) or ("" if t == "Mute" else re.sub(r"[<{\[%\\].*?(?:[>}\]ds]|$)", "", t) + "!"))
    r = tradutor.traduzir(Falso(), ["Hello", 'Take <color="gold">the sword</color>', "Kill %d rats", "Mute", "123", "HELLO"])
    assert r["Hello"] == ("Olá", None) and r["123"] == ("123", None) and r["HELLO"] == ("OLÁ", None), r
    assert r['Take <color="gold">the sword</color>'] == ('Pegue <color="gold">a espada</color>', None), r
    assert idioma.iguais("Kill %d rats", r["Kill %d rats"][0]) and r["Kill %d rats"][1] == tradutor.AOS_PEDACOS and r["Mute"] == ("Mute", tradutor.NAO_SAIU), r


def linguas():
    for t, c in (("pt_br", "pt-BR"), ("Português", "pt-BR"), ("deutsch", "de"), ("japonês", "ja"), ("zh-Hant", "zh-TW"), ("iw", "he"), ("es-MX", "es"), ("klingon", None)):
        assert idioma.achar(t) == c, (t, idioma.achar(t))
    for t, c in (("pt", "pt"), ("pt-rPT", "pt-PT"), ("b+sr+Latn", "sr"), ("schinese", "zh"), ("Portuguese (Brazil)", "pt-BR"), ("data", None), ("values", None), ("night", None)):
        assert idioma.etiqueta(t) == c, (t, idioma.etiqueta(t))
    for ts, c in ((["You have a new message for the king", "Not this one"], "en"), (["Você não tem mais tempo"], "pt"), (["昔々、あるところに"], "ja"), (["123"], None)):
        assert idioma.detectar(ts) == c, (ts, idioma.detectar(ts))


# ── com o motor ──


def falso(argv):
    """O comando `traduzir` destes testes: lembra o que alguém corrigiu, e no resto põe uma palavra na frente."""
    o, guardadas = dict(zip(argv[::2], argv[1::2])), os.path.join(os.environ["HOME"], "guardadas.json")
    try:
        with open(guardadas, encoding="utf-8") as f:
            corrigidas = json.load(f)
    except OSError:
        corrigidas = {}
    if "--guardar" in o:
        with open(o["--guardar"], encoding="utf-8") as f:
            novas = json.load(f)
        with open(guardadas, "w", encoding="utf-8") as f:
            json.dump({**corrigidas, **novas}, f)
        return
    with open(o["--lista"], encoding="utf-8") as f:
        lista = json.load(f)
    assert len(lista) == len(set(lista)), "texto repetido na lista"
    with open(o["--saida"], "w", encoding="utf-8") as f:
        json.dump({t: [corrigidas.get(t) or ja(t, {"pt-BR": "Já", "es": "Ya", "ru": "Уже"}[o["--para"]]), None] for t in lista}, f)


class Trabalho:
    """Uma pasta com o arquivo de um trabalho e o que o motor fez dele."""

    def __init__(self, pasta):
        self.pasta = pasta
        os.makedirs(os.path.join(pasta, "bin"))
        with open(os.path.join(pasta, "bin", "traduzir"), "w") as f:
            f.write(f'#!/bin/sh\nexec {sys.executable} -I {os.path.realpath(__file__)} falso "$@"\n')
        os.chmod(f.name, 0o755)
        self.amb = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        self.amb.update(PATH=os.path.join(pasta, "bin") + os.pathsep + os.environ["PATH"], HOME=pasta, MOTOR_CEREBRO=os.path.join(pasta, "memoria"), MOTOR_CHAVE=os.path.join(pasta, "chave.json"),
                        MOTOR_SEM_ENV="1", MOTOR_LINGUA="pt-BR", CLONAR_NAVEGADOR_OPCOES="")

    def por(self, nome, dados):
        c = os.path.join(self.pasta, nome)
        os.makedirs(os.path.dirname(c), exist_ok=True)
        with open(c, "wb") as f:
            f.write(dados.encode() if isinstance(dados, str) else dados)
        return c

    def zipar(self, nome, itens):
        return self.por(nome, zipar(itens).getvalue())

    def comando(self, *argv, rc=0):
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOTFS, "motor.py"), *argv], env=self.amb, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=300)
        t = r.stdout.decode("utf-8", "replace")
        assert r.returncode == rc and "Erro interno" not in t, f"saiu com {r.returncode}: {t[-2500:]}"
        return t

    def motor(self, *argv, saida="saida", espera="automatico"):
        """Roda e lê o relatório; os prontos ficam em self.pronto, {tipo: caminho}."""
        self.saida = os.path.join(self.pasta, saida)
        self.tela = self.comando(*argv, *(() if argv[0] == "recompilar" else ("--saida", self.saida)))
        with open(os.path.join(self.saida, "relatorio.json"), encoding="utf-8") as f:
            self.r = json.load(f)
        assert self.r["resultado"] == espera, self.tela[-2500:]
        self.pronto = {p["tipo"]: os.path.join(self.saida, p["caminho"]) for p in self.r["pronto"]}
        return self

    def corrigir(self, trocas, separador=","):
        """Muda a tradução destes originais no textos.csv, como uma planilha faria."""
        c = os.path.join(self.saida, "textos", "textos.csv")
        with open(c, encoding="utf-8-sig", newline="") as f:
            linhas = list(csv.reader(f))
        with open(c, "w", encoding="utf-8", newline="") as f:
            csv.writer(f, delimiter=separador).writerows([*x[:3], trocas.get(x[2], x[3]), *x[4:]] for x in linhas)
        return self.motor("recompilar", self.saida, saida=os.path.basename(self.saida))

    def disse(self, *partes):
        for p in partes:
            assert p in self.tela, f"faltou {p!r} em: {self.tela[-2500:]}"
        return self


def marca_da(pasta):
    return {os.path.relpath(os.path.join(d, n), pasta): hashlib.sha256(open(os.path.join(d, n), "rb").read()).hexdigest() for d, _, ns in os.walk(pasta) for n in ns}


INGLES, FRANCES = b'{"menu": {"start": "Start game", "quit": "Quit"}}', b'{"menu": {"start": "Commencer", "quit": "Quitter"}}'
APP = {"AndroidManifest.xml": FICHA, "res/layout/tela.xml": TELA, "resources.arsc": ARSC}


def app(t, nome="fazenda.apk"):
    with zipfile.ZipFile(amostras.MODELO) as z:
        dex = z.read("classes.dex")
    return t.zipar(nome, {"classes.dex": dex, **{n: cru(b) for n, b in APP.items()}, "assets/i18n/en.json": INGLES, "assets/i18n/fr.json": FRANCES, "assets/logo.png": b"\x89PNG", "assets/regras.txt": "Hello there my friend.\n"})


def num_apk(t):
    """O app inteiro numa língua nova, assinado, com o nome dele intacto; e de novo, com o que alguém corrigiu na planilha."""
    antes = de_dentro(app(t))
    t.motor("traduzir", app(t)).disse("desinstale o original")
    assert os.path.basename(t.pronto["traduz"]) == "fazenda.pt-BR.apk", t.pronto
    d = de_dentro(t.pronto["traduz"])
    x = textos.ler("resources.arsc", d["resources.arsc"])
    assert x.itens["string/app_name"] == "Star Farm" and x.itens["string/hello"] == "Já Hello, %1$s! You have %2$d coins." and x.itens["string/same"] == "Começar", x.itens
    assert set(textos.ler("res/layout/tela.xml", d["res/layout/tela.xml"]).itens.values()) == {"Já Welcome back, farmer!", "Já Your name"}
    en = json.loads(d["assets/i18n/en.json"])
    assert en == {"menu": {"start": "Já Start game", "quit": "Já Quit"}} == json.loads(d["assets/i18n/pt-BR.json"]), (en, list(d))
    assert all(d[n] == antes[n] for n in ("assets/i18n/fr.json", "assets/logo.png", "assets/regras.txt"))
    for sep in ",;":
        t.corrigir({"Quit": "Sair", "Your name": ""}, sep)
        d = de_dentro(t.pronto["traduz"])
        assert json.loads(d["assets/i18n/en.json"]) == {"menu": {"start": "Já Start game", "quit": "Sair"}}, d["assets/i18n/en.json"]
        assert set(textos.ler("res/layout/tela.xml", d["res/layout/tela.xml"]).itens.values()) == {"Já Welcome back, farmer!", "Your name"}, "a linha vazia não ficou no original"
    t.motor("traduzir", app(t), saida="outra")
    assert json.loads(de_dentro(t.pronto["traduz"])["assets/i18n/en.json"])["menu"]["quit"] == "Sair", "não lembrou da correção"


def apk_com_lingua(t):
    """Com --lingua, os outros resultados já saem traduzidos, sem precisar de outra ferramenta."""
    t.motor(app(t), "--para", "apk", "--lingua", "espanhol")
    assert os.path.basename(t.pronto["apk"]) == "fazenda.es.apk" and b"Ya Start game" in de_dentro(t.pronto["apk"])["assets/i18n/en.json"], t.pronto
    t.motor(app(t), "--para", "clone", "--lingua", "es", saida="clone")
    assert b"Ya Start game" in de_dentro(t.pronto["clone"])["assets/i18n/en.json"], t.pronto


JOGO = {"www/index.html": '<!doctype html><title>Vila</title><script src="js/rpg_core.js"></script>', "www/js/rpg_core.js": "Utils.RPGMAKER_VERSION = '1.6.2';", "www/js/rpg_managers.js": "//",
        "www/js/main.js": "//", "www/js/plugins.js": "var $plugins = [];", "www/data/System.json": '{"gameTitle": "Vila", "hasEncryptedImages": false}', "www/data/Map001.json": MAPA,
        "package.json": '{"name": "Vila", "main": "www/index.html"}', "Game.exe": b"MZ" + b"\0" * 62}


def pasta_de_jogo(t):
    """De uma pasta sai só o que mudou, ou o APK já traduzido; na pasta de quem pediu, nada muda."""
    for n, b in JOGO.items():
        t.por("Vila Velha/" + n, b)
    pasta = os.path.join(t.pasta, "Vila Velha")
    antes = marca_da(pasta)
    t.motor("traduzir", pasta).disse("descompacte por cima")
    d = de_dentro(t.pronto["traduz"])
    assert set(d) == {"www/data/Map001.json", "www/index.html"}, list(d)
    assert "Já I have been looking" in d["www/data/Map001.json"].decode(), d["www/data/Map001.json"]
    t.motor(pasta, "--para", "apk", "--lingua", "pt-BR", saida="apk")
    d = de_dentro(t.pronto["apk"])
    assert "Já I have been looking" in d["assets/www/data/Map001.json"].decode() and d["assets/www/js/rpg_core.js"].decode() == JOGO["www/js/rpg_core.js"], list(d)
    assert os.path.basename(t.pronto["apk"]) == "Vila.pt-BR.apk", t.pronto
    assert marca_da(pasta) == antes, "mexeu na pasta de quem pediu"


def num_pacote(t):
    """Um .zip volta inteiro, com só os textos trocados; e o APK do jogo que está nele também sai traduzido."""
    alvo = t.zipar("vila.zip", JOGO)
    t.motor("traduzir", alvo)
    d, antes = de_dentro(t.pronto["traduz"]), de_dentro(alvo)
    assert list(d) == list(antes) and {n for n in d if d[n] != antes[n]} == {"www/data/Map001.json", "www/index.html"}, list(d)
    t.motor(alvo, "--para", "apk", "--lingua", "pt-BR", saida="apk")
    assert "Já I have been looking" in de_dentro(t.pronto["apk"])["assets/www/data/Map001.json"].decode()
    t.corrigir({"Go now": "Vá já"})
    assert "Vá já" in de_dentro(t.pronto["apk"])["assets/www/data/Map001.json"].decode()


def soltos(t):
    """Um arquivo só: a legenda ganha a língua no nome; o que o jogo acha pelo nome fica com o dele."""
    for nome, sai, parte in (("legenda.srt", "legenda.pt-BR.srt", b"J\xc3\xa1 Where are you"), ("data.win", "data.win", b"J\xc3\xa1 You found a key!"), ("Game-v3.locres", "Game-v3.locres", "Já Start game".encode("utf-16-le")),
                             ("po/pt.po", "pt.po", None), ("LEIA.md", "LEIA.pt-BR.md", "# Já The farm".encode())):
        t.motor("traduzir", t.por(nome, next(b for n, b, _ in CASOS if n == nome)), saida="s-" + os.path.basename(nome))
        with open(t.pronto["traduz"], "rb") as f:
            b = f.read()
        assert os.path.basename(t.pronto["traduz"]).startswith(sai.rsplit(".", 1)[0]) and (parte is None or parte in b), (t.pronto, b[:300])


def fonte_sem_acento(t):
    """O texto sai com as letras que a maior parte das fontes do jogo tem, e o relatório diz em qual faltam."""
    t.motor("traduzir", t.por("data.win", data_win([("fnt_fala", LATIM + "á"), ("fnt_menor", LATIM)]))).disse("em fnt_menor, á")
    assert "Já You found".encode() in open(t.pronto["traduz"], "rb").read()
    t.motor("traduzir", t.por("data.win", data_win([("fnt_fala", LATIM)])), saida="b")
    assert b"Ja You found" in open(t.pronto["traduz"], "rb").read()


def nada_a_fazer(t):
    """O que já está na língua, e o que não tem texto para uma pessoa, não vira um arquivo à toa."""
    t.motor("traduzir", t.por("a.srt", "1\n00:00:01,000 --> 00:00:03,000\nVocê não sabe onde ele está?\n\n2\n00:00:04,000 --> 00:00:05,000\nNão, mas ele vem com a gente.\n"), espera="automatico").disse("já estão em português")
    assert not t.pronto and t.r["vazio"], t.r
    t.motor("traduzir", t.por("gpus.json", next(b for n, b, _ in CASOS if n == "data/gpus.json")), saida="b").disse("Não achei textos")
    assert not t.pronto and t.r["vazio"], t.r


def documentos(t):
    """Word, planilha e página, no mesmo formato; o PDF, pelo Word."""
    doc = {"[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
           '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
           "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" '
           'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
           "word/document.xml": PALAVRA.replace("<w:document>", '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">')}
    alvo = t.zipar("carta.docx", doc)
    t.motor("traduzir", alvo)
    assert os.path.basename(t.pronto["traduz"]) == "carta.pt-BR.docx" and "Já See you" in de_dentro(t.pronto["traduz"])["word/document.xml"].decode(), t.pronto
    t.motor("traduzir", t.por("pagina.html", PAGINA), saida="html")
    assert b"J\xc3\xa1 Welcome &amp; enjoy" in open(t.pronto["traduz"], "rb").read(), t.pronto
    if all(map(shutil.which, ("soffice", "pdftotext", "mutool", "pandoc"))):
        t.motor(alvo, "--para", "pdf", "--lingua", "pt-BR", saida="pdf")
        assert "Já See you soon." in subprocess.run(["pdftotext", t.pronto["pdf"], "-"], stdout=subprocess.PIPE, check=True).stdout.decode(), "o PDF não saiu traduzido"
        t.motor(alvo, "--para", "pdf", saida="original")
        t.motor("traduzir", t.pronto["pdf"], saida="do-pdf")
        assert sorted(p["caminho"].rsplit(".", 1)[1] for p in t.r["pronto"]) == ["docx", "pdf"], t.r["pronto"]


def num_site(t):
    """O site copiado sai em outra língua; corrigir a planilha não copia de novo nem traduz o que já foi traduzido."""
    import clonagem
    import site_falso
    if not shutil.which("clonar"):
        clonagem.programa(os.path.join(t.pasta, "bin"), "exec " + " ".join(clonagem.comando()) + ' "$@"')
    a, _, pedidos, parar = site_falso.servidor()
    try:
        t.motor("traduzir", a, "--lingua", "es")
    finally:
        parar()
    casa = next(b for n, b in de_dentro(t.pronto["traduz"]).items() if n.endswith("index.html") and "página inicial" in b.decode())
    assert "Ya Bem-vindo à página inicial" in casa.decode(), casa.decode()[:3000]
    n = len(pedidos)
    t.corrigir({"Bem-vindo à página inicial, feita só para conferir a cópia.": "Bienvenido."})
    d = de_dentro(t.pronto["traduz"])
    assert any(b"<p>Bienvenido.</p>" in b for n, b in d.items() if n.endswith("index.html")), list(d)
    assert "Bienvenido." in next(b for n, b in d.items() if n.endswith("_copia/busca.json")).decode(), "a busca da cópia não acompanhou"
    assert not any(b"Ya Ya" in b for b in d.values()) and len(pedidos) == n


def escolher_lingua(t):
    """A língua da mesa fica guardada, e aparece no nome do que ela oferece."""
    del t.amb["MOTOR_LINGUA"]
    srt = t.por("a.srt", next(b for n, b, _ in CASOS if n == "legenda.srt"))
    assert "português do Brasil" in t.comando("lingua") and "espanhol" in t.comando("lingua", "Español") and "Traduzir para o espanhol" in t.comando("destinos", srt)
    t.motor("traduzir", srt)
    assert t.pronto["traduz"].endswith("a.es.srt"), t.pronto
    assert "não conheço a língua" in t.comando("lingua", "klingon", rc=1) and "não conheço a língua" in t.comando("traduzir", srt, "--lingua", "klingon", rc=2)
    assert len(json.loads(t.comando("linguas", "--json"))) == len(idioma.LINGUAS)


def motores_antigos():
    """RPG Maker XP e VX Ace e GDevelop: só os textos mudam, dentro do pacote ou soltos, e o jogo continua inteiro."""
    for ace in (True, False):
        dados = velharias.dados_rgss(ace)
        pacote = velharias.pacote_rgss(dados, 3 if ace else 1)
        for solto in (False, True):
            d = tempfile.mkdtemp(prefix="traduz-")
            try:
                for n, b in (dados if solto else {"Game." + ("rgss3a" if ace else "rgssad"): pacote}).items():
                    os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
                    with open(os.path.join(d, n), "wb") as f:
                        f.write(b)
                x, = textos_jogos.achar(traducao.Pasta(d), "pt-BR")
                de = list(x.itens.values())
                assert "Healing Potion" in de and "Go away" in de and velharias.AVISO in de and " ".join(velharias.FALA) in de, de
                assert not any("Picture" in t or "potion_red" in t or "EV001" in t for t in de), de
                r = x.gravar({c: ja(t, "Já traduzido:") for c, t in x.itens.items()})
            finally:
                shutil.rmtree(d)
            novo = r if solto else {n: antigos.rgss_ler(b, o) for b in r.values() for n, o in antigos.rgss_indice(b).items()}
            assert solto or set(novo) == set(dados), set(novo)
            for n, b in novo.items():
                if n.endswith("png") or "Scripts" in n:
                    assert b == dados[n], n
                    continue
                tudo_ = json.dumps(antigos.para_json(antigos.Marshal(b).ler()), ensure_ascii=False)
                assert "Já traduzido:" in tudo_ and tudo_.count("RPG::") == json.dumps(antigos.para_json(antigos.Marshal(dados[n]).ler())).count("RPG::"), tudo_
    g = velharias.gdevelop()
    x = ler("data.js", g["data.js"].encode())
    assert list(x.itens.values()) == ["The old door will not open.", velharias.AVISO], x.itens
    b = x.gravar({c: ja(t) for c, t in x.itens.items()}).decode()
    assert antigos.gdevelop_dados(b)[0]["objects"][0]["content"]["text"] == ja("The old door will not open.") and b.endswith(g["data.js"][-60:]), b
    x = ler("code0.js", g["code0.js"].encode())
    assert list(x.itens.values()) == ["Keys found: ", " so far"], x.itens


LEITORES = (motores_antigos, ler_e_gravar, do_jeito_do_arquivo, num_zip, um_por_lingua, letras, codigos, linguas)
DO_MOTOR = (num_apk, apk_com_lingua, pasta_de_jogo, num_pacote, soltos, fonte_sem_acento, nada_a_fazer, documentos, num_site, escolher_lingua, *jogos_traduzidos.CASOS)


def um(f):
    t0 = time.time()
    try:
        if f in LEITORES:
            f()
        else:
            with tempfile.TemporaryDirectory(prefix="traduz-", delete=not os.environ.get("TESTES_GUARDAR")) as d:
                f(Trabalho(d))
        return f"textos {f.__name__}", "ok", "", time.time() - t0
    except jogos_traduzidos.Falta as x:
        return f"textos {f.__name__}", "pulado", str(x), 0
    except Exception as x:
        return f"textos {f.__name__}", "ERRO", f"{type(x).__name__} {x}", time.time() - t0


def tudo(filtro=()):
    """[(nome, estado, porquê, segundos)], como os outros testes do rodar.py."""
    with concurrent.futures.ThreadPoolExecutor(3) as ex:
        return list(ex.map(um, [f for f in (*LEITORES, *DO_MOTOR) if not filtro or any(x in f.__name__ for x in filtro)]))


if __name__ == "__main__":
    if sys.argv[1:2] == ["falso"]:
        sys.exit(falso(sys.argv[2:]))
    for nome_, estado_, porque_, t_ in tudo(sys.argv[1:]):
        print(f"{estado_:<7}{nome_:<28}{t_:5.1f}s  {porque_}")
