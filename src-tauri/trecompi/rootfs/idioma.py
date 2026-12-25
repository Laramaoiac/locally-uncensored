"""As línguas da mesa e o que uma tradução não pode mexer: os códigos que o programa põe no meio do texto."""

import collections
import re

# código | nome em inglês, como o modelo conhece | nome em português | nome na própria língua
_LINGUAS = """
pt-BR|Brazilian Portuguese|português do Brasil|Português (Brasil)
en|English|inglês|English
es|Spanish|espanhol|Español
fr|French|francês|Français
de|German|alemão|Deutsch
it|Italian|italiano|Italiano
ja|Japanese|japonês|日本語
ko|Korean|coreano|한국어
zh|Simplified Chinese|chinês simplificado|简体中文
zh-TW|Traditional Chinese|chinês tradicional|繁體中文
ru|Russian|russo|Русский
ar|Arabic|árabe|العربية
hi|Hindi|hindi|हिन्दी
id|Indonesian|indonésio|Bahasa Indonesia
tr|Turkish|turco|Türkçe
vi|Vietnamese|vietnamita|Tiếng Việt
pt|European Portuguese|português de Portugal|Português (Portugal)
pl|Polish|polonês|Polski
nl|Dutch|holandês|Nederlands
uk|Ukrainian|ucraniano|Українська
th|Thai|tailandês|ไทย
fa|Persian|persa|فارسی
he|Hebrew|hebraico|עברית
el|Greek|grego|Ελληνικά
ro|Romanian|romeno|Română
hu|Hungarian|húngaro|Magyar
cs|Czech|tcheco|Čeština
sv|Swedish|sueco|Svenska
da|Danish|dinamarquês|Dansk
nb|Norwegian|norueguês|Norsk bokmål
fi|Finnish|finlandês|Suomi
ms|Malay|malaio|Bahasa Melayu
tl|Filipino|filipino|Filipino
bn|Bengali|bengali|বাংলা
ta|Tamil|tâmil|தமிழ்
te|Telugu|telugo|తెలుగు
mr|Marathi|marata|मराठी
gu|Gujarati|guzerate|ગુજરાતી
ur|Urdu|urdu|اردو
pa|Punjabi|punjabi|ਪੰਜਾਬੀ
kn|Kannada|canarês|ಕನ್ನಡ
ml|Malayalam|malaiala|മലയാളം
or|Odia|oriá|ଓଡ଼ିଆ
as|Assamese|assamês|অসমীয়া
ne|Nepali|nepalês|नेपाली
si|Sinhala|cingalês|සිංහල
sd|Sindhi|sindi|سنڌي
sa|Sanskrit|sânscrito|संस्कृतम्
km|Khmer|khmer|ខ្មែរ
lo|Lao|laosiano|ລາວ
my|Burmese|birmanês|မြန်မာ
jv|Javanese|javanês|Basa Jawa
su|Sundanese|sundanês|Basa Sunda
ceb|Cebuano|cebuano|Cebuano
war|Waray|waray|Winaray
sw|Swahili|suaíli|Kiswahili
am|Amharic|amárico|አማርኛ
so|Somali|somali|Soomaali
mg|Malagasy|malgaxe|Malagasy
af|Afrikaans|africâner|Afrikaans
bg|Bulgarian|búlgaro|Български
sr|Serbian|sérvio|Српски
hr|Croatian|croata|Hrvatski
sk|Slovak|eslovaco|Slovenčina
sl|Slovenian|esloveno|Slovenščina
sq|Albanian|albanês|Shqip
mk|Macedonian|macedônio|Македонски
be|Belarusian|bielorrusso|Беларуская
lt|Lithuanian|lituano|Lietuvių
lv|Latvian|letão|Latviešu
et|Estonian|estoniano|Eesti
nn|Norwegian Nynorsk|norueguês novo|Norsk nynorsk
is|Icelandic|islandês|Íslenska
ga|Irish|irlandês|Gaeilge
gd|Scottish Gaelic|gaélico escocês|Gàidhlig
cy|Welsh|galês|Cymraeg
ca|Catalan|catalão|Català
gl|Galician|galego|Galego
eu|Basque|basco|Euskara
lb|Luxembourgish|luxemburguês|Lëtzebuergesch
mt|Maltese|maltês|Malti
eo|Esperanto|esperanto|Esperanto
yi|Yiddish|iídiche|ייִדיש
ht|Haitian Creole|crioulo haitiano|Kreyòl ayisyen
hy|Armenian|armênio|Հայերեն
ka|Georgian|georgiano|ქართული
az|Azerbaijani|azerbaijano|Azərbaycanca
uz|Uzbek|uzbeque|Oʻzbekcha
ky|Kyrgyz|quirguiz|Кыргызча
kk|Cyrillic Kazakh|cazaque|Қазақша
tk|Turkmen|turcomeno|Türkmençe
tg|Tajik|tadjique|Тоҷикӣ
tt|Tatar|tártaro|Татарча
ba|Bashkir|basquir|Башҡортса
mn|Cyrillic Mongolian|mongol|Монгол
ku|Kurdish|curdo|Kurdî
ckb|Central Kurdish|curdo central|کوردیی ناوەندی
ps|Pashto|pastó|پښتو
ug|Uyghur|uigur|ئۇيغۇرچە
bo|Tibetan|tibetano|བོད་སྐད་
yue|Cantonese|cantonês|粵語
"""
Lingua = collections.namedtuple("Lingua", "cod ingles nome propria")
LINGUAS = {x.split("|")[0]: Lingua(*x.split("|")) for x in _LINGUAS.strip().splitlines()}
APELIDOS = {"br": "pt-BR", "ptbr": "pt-BR", "pt-pt": "pt", "in": "id", "iw": "he", "ji": "yi", "no": "nb", "fil": "tl", "jw": "jv", "zh-cn": "zh", "zh-hans": "zh",
            "zh-sg": "zh", "zh-hant": "zh-TW", "zh-hk": "zh-TW", "zh-mo": "zh-TW", "cn": "zh", "jp": "ja", "kr": "ko", "ua": "uk", "gr": "el", "cz": "cs",
            # como a Steam chama as línguas
            "schinese": "zh", "tchinese": "zh-TW", "brazilian": "pt-BR", "latam": "es", "koreana": "ko"}
PADRAO = "pt-BR"
# As traduções que um programa já traz e que servem para quem pede cada língua, na ordem.
SERVEM = {"pt-BR": ("pt-BR", "pt"), "pt": ("pt-PT", "pt")}


def achar(pedido):
    """O código da mesa para o que alguém escreveu: pt-BR, pt_br, português do Brasil, Deutsch, german… None se não conheço."""
    p = re.sub(r"^b\+", "", pedido.strip().lower()).replace("_", "-").replace("+", "-")
    for c, x in LINGUAS.items():
        if p in (c.lower(), x.ingles.lower(), x.nome.lower(), x.propria.lower()):
            return c
    if p in APELIDOS:
        return APELIDOS[p]
    if m := re.fullmatch(r"(\w+)\s*\((.+)\)", p):  # Portuguese (Brazil), Chinese (Traditional)
        lingua, onde = achar(m[1]), m[2]
        return {"pt-BR": "pt" if "portugal" in onde or "europ" in onde else "pt-BR", "zh": "zh-TW" if re.search("trad|taiwan|hong", onde) else "zh"}.get(lingua, lingua)
    if p in ("português", "portugues", "portuguese"):
        return "pt-BR"
    if p in ("chinês", "chines", "chinese"):
        return "zh"
    curto, _, resto = p.partition("-")
    if curto == "zh" and re.search(r"hant|tw|hk|mo", resto):
        return "zh-TW"
    return next((c for c in LINGUAS if c.lower() == APELIDOS.get(curto, curto).lower()), None) if resto else None


def etiqueta(marca):
    """A língua de uma parte de um programa (en, pt_BR, english, values-pt-rPT). Só "pt" pode ser o de qualquer lado; "pt-PT" é o de Portugal."""
    m = re.fullmatch(r"([A-Za-z]{2,3})-r([A-Za-z]{2})", marca)
    marca = f"{m[1]}-{m[2]}" if m else marca
    li = achar(marca)
    return "pt-PT" if li == "pt" and marca.strip().lower() != "pt" else li


def servem(para):
    return SERVEM.get(para, (para,))


def nome(cod):
    return LINGUAS[cod].nome if cod in LINGUAS else cod


# ─── códigos no meio do texto ───────────────────────────────────────────────

CODIGO = re.compile(
    r"</?[A-Za-z0-9][^<>\n]{0,300}>"  # <b> </color> <sprite name="x"> <key:jump>
    r"|\[/?(?:b|i|u|s|url|img|color|size|font|center|left|right|wave|shake|rainbow|tornado|fade|table|cell|ruby|rt|rb|p|br|hr)\b[^\[\]\n]{0,200}\]"  # BBCode
    r"|\\[A-Za-z]{1,12}(?:<[^<>\n]{0,80}>|\[[^\[\]\n]{0,80}\])"  # \C[2] \N[1] \V[10] \FS[24] do RPG Maker
    r"|\\[{}$.|!><^#\\]"  # \! \. \| \^ do RPG Maker; \{ e \} mudam o tamanho da letra
    r"|\\[nrtNh](?![A-Za-z])|\\[nN](?=[A-ZÀ-Þ])"  # quebra escrita por extenso
    r"|\$\{[^{}\n]{1,120}\}|\{\{[^{}\n]{1,120}\}\}|\{[^{}\n]{0,120}\}"  # ${x} {{x}} {0} {w=1.5}
    r"|%\d+\$[-+ 0#,(]*\d*(?:\.\d+)?l{0,2}[A-Za-z@]|%[-+0#,(]*\d*(?:\.\d+)?l{0,2}[bcdeEfgGiosuxX@](?![A-Za-zÀ-ÿ])|%%|%\d{1,2}(?!\d|\s?%)"  # %1$s %d %.2f %1
    r"|%[A-Za-z_]\w{1,40}%|\$[A-Za-z_]\w{1,40}\$|@[A-Za-z_]\w{1,40}@|\$[a-z_]\w{1,40}\b"  # %nome% $nome$ @nome@ $nome
    r"|§[0-9A-Za-z]|&[0-9a-fk-or](?=[A-ZÀ-Þ§&])"  # cores do Minecraft
    r"|&(?:#\d{1,6}|#x[0-9A-Fa-f]{1,5}|[a-zA-Z]{2,8});"
    r"|\[[a-z_][\w.!]*\](?!\()|\[[a-z]{1,12}[:=][^\[\]\n]{1,80}\]"  # [player_name] do Ren'Py; [m:default]
)
LETRA = re.compile(r"[^\W\d_]")


def codigos(texto):
    return CODIGO.findall(texto)


def iguais(original, traducao):
    """Os mesmos códigos, na mesma quantidade. A ordem pode mudar, porque a frase muda."""
    return sorted(codigos(original)) == sorted(codigos(traducao))


def sem_codigos(texto):
    return CODIGO.sub(" ", texto)


# ─── que língua é esta? ─────────────────────────────────────────────────────

_ESCRITAS = (("ja", r"[\u3040-\u30ff\uff66-\uff9f]"), ("ko", r"[\uac00-\ud7af\u1100-\u11ff]"), ("zh", r"[\u4e00-\u9fff\u3400-\u4dbf]"), ("th", r"[\u0e00-\u0e7f]"),
             ("he", r"[\u0590-\u05ff]"), ("ar", r"[\u0600-\u06ff]"), ("hi", r"[\u0900-\u097f]"), ("el", r"[\u0370-\u03ff]"), ("ru", r"[\u0400-\u04ff]"))
# As palavrinhas que mais aparecem em cada língua de letra latina, sem as que duas delas dividem.
_COMUNS = {
    "en": "the of and to is you your for this that with are not have be can will was from it on",
    "pt": "não você uma com os seu sua mais são está para foi pelo pela isso esta este também já ou ao",
    "es": "el los las una con su por para está más pero este esta como del al ya tu usted muy",
    "fr": "le les des est une vous dans pour que pas sur avec votre ce cette du au et plus sont",
    "de": "der die das und ist nicht ein eine zu den mit sie ihr auf für von wird im dem auch",
    "it": "il che di è per non una con sono del della gli questo questa hai più al dei nel tuo",
    "nl": "het een van en niet voor met zijn je jouw op dat deze dit ook bij naar maar wordt aan",
    "pl": "nie się jest na do że to jak dla czy tego twój będzie przez lub od są masz już tylko",
    "tr": "bir ve bu için ile değil daha senin olarak çok var mı ne kadar oyun sonra gibi her",
    "id": "yang dan di untuk dengan ini anda tidak dari ke akan kamu itu atau pada adalah sudah bisa",
    "vi": "của và là không bạn cho được trong một với có này đã người các những để",
}
_VEZES = collections.Counter(p for t in _COMUNS.values() for p in set(t.split()))
_PESOS = {li: {p: 1 / _VEZES[p] for p in t.split()} for li, t in _COMUNS.items()}


def detectar(textos):
    """A língua da maior parte dos TEXTOS, só pela escrita e pelas palavras mais comuns. None se não deu para saber."""
    votos, latinas = collections.Counter(), collections.Counter()
    for t in textos[:4000]:
        t = sem_codigos(t)
        for li, faixa in _ESCRITAS:
            n = len(re.findall(faixa, t))
            if n and n * 3 > len(LETRA.findall(t)):
                votos["zh" if li == "zh" and not votos["ja"] else li] += n
                break
        else:
            ps = re.findall(r"[^\W\d_]+", t.lower())
            votos["latina"] += len(ps)
            for li, pesos in _PESOS.items():
                latinas[li] += sum(pesos.get(p, 0) for p in ps)
    if votos["ja"]:  # os ideogramas do japonês
        votos["ja"] += votos.pop("zh", 0)
    if not votos:
        return None
    qual, n = votos.most_common(1)[0]
    if qual != "latina":
        return qual if n >= 2 else None
    dois = latinas.most_common(2)
    return dois[0][0] if dois and dois[0][1] >= 2 and dois[0][1] > 1.15 * dois[1][1] else None
