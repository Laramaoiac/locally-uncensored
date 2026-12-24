#!/usr/bin/env python3
"""clone_vivo.py PASTA/www : usa os mecanismos de uma cópia do site_falso.py num navegador, com a internet fechada. Uma linha por conferência."""
import os
import sys
import time

sys.path.insert(0, os.environ.get("CLONAR_PASTA") or os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "rootfs", "portes", "clonar"))
import clonar  # noqa: E402
import navegador  # noqa: E402


def main(www):
    ruim = 0
    servidor = clonar.Servidor(www)
    fora = []

    def barrar(u):
        if u.startswith((servidor.raiz, "data:", "blob:")):
            return False
        fora.append(u)
        return True

    def certo(nome, ok, visto=""):
        nonlocal ruim
        ruim += not ok
        print(("certo  " if ok else "ERRO   ") + nome + ("" if ok else f": {str(visto)[:300]}"), flush=True)

    with navegador.Navegador() as nav:
        a = nav.aba(barrar=barrar)
        a.tamanho(1280, 900)

        def js(t):
            return a.fazer("async () => { const $ = s => document.querySelector(s); " + t + " }")

        def espera(t, prazo=8):
            fim = time.monotonic() + prazo
            while time.monotonic() < fim:
                try:
                    v = js("return " + t)
                except navegador.Travou:            # no meio de uma troca de página
                    v = None
                if v:
                    return v
                time.sleep(0.1)
            return None

        a.ir(servidor.raiz + "/")
        a.rolar()
        certo("aba com conteúdo do servidor", js("$('#aba').click(); return 1") and espera("$('#painel').textContent === 'Conteúdo da aba'"), js("return $('#painel').textContent"))
        certo("programa que chega ao rolar, de outro servidor", espera("document.body.dataset.tarde === 'chegou' && $('#fim').textContent"), "")
        certo("imagem que só entra na tela ao rolar", espera("$('.preguica').naturalWidth === 8"), js("return $('.preguica').src"))
        certo("imagem posta por innerHTML, de outro servidor", espera("$('#ponto').naturalWidth === 8 && $('#ponto').src.startsWith(location.origin)"), js("return $('#ponto').src"))
        certo("a imagem para esta tela, entre as que vieram", espera("$('img[srcset]').naturalWidth > 0 && !$('img[srcset]').srcset.includes('w3840')"), js("return $('img[srcset]').srcset"))
        certo("a parte ao vivo avisa que caiu", espera("document.body.dataset.vivo === 'caiu'"))
        certo("página dentro da página", espera("$('iframe').contentDocument.body.innerText.includes('dentro de outra')"))
        certo("sem o contador de visitas", js("return !document.documentElement.outerHTML.includes('googletagmanager')"))
        certo("o endereço completo do próprio site virou local", js("return [...document.querySelectorAll('nav a')][2].href === location.origin + '/loja'"), js("return $('nav').innerHTML"))
        js("[...document.querySelectorAll('nav a')][3].click(); return 1")
        certo("página com ?consulta", espera("$('h1').textContent === 'Notícia 1' && location.search === '?id=1'"), js("return location.href + ' ' + document.title"))
        js("$('h1 ~ a').click(); return 1")
        certo("da página com ?consulta para outra", espera("$('h1').textContent === 'Notícia 2' && location.pathname + location.search === '/noticias.php?id=2'"), js("return location.href + ' ' + document.title"))
        a.ir(servidor.raiz + "/noticias.php?id=3")
        certo("abrir direto pelo endereço antigo", espera("$('h1').textContent === 'Notícia 3'"), js("return location.href + ' ' + document.title"))
        a.ir(servidor.raiz + "/sobre/")
        certo("página sem barra no fim acha o que pede", espera("document.body.innerText.includes('Olá do servidor') && $('img').naturalWidth === 8 && $('#onde').textContent === 'estou em /sobre'"),
              js("return document.body.innerText"))
        a.ir(servidor.raiz + "/app")
        certo("aplicativo montado no aparelho", espera("['maçã e pão e café', 'Olá do servidor', 'Preço R$ 12,50', 'Estado aberto á 1', 'Situação 404', 'Xhr 42:texto do xhr:200'].every(t => document.body.innerText.includes(t))"),
              js("return document.body.innerText"))
        certo("imagem do aplicativo, de outro servidor", espera("$('#cdn').naturalWidth === 8"), js("return $('#cdn').src"))
        js("$('#rota').click(); return 1")
        certo("rota do aplicativo", espera("document.body.innerText.includes('rota aberta em /app/rota?x=1')"), js("return document.body.innerText"))
        a.ir(servidor.raiz + "/app/rota?x=1")
        certo("recarregar dentro do aplicativo", espera("document.body.innerText.includes('Aplicativo montado')"), js("return document.body.innerText"))
        a.ir(servidor.raiz + "/velho")
        certo("endereço que mudou de lugar", espera("$('h1').textContent === 'Lugar novo'"), js("return document.body.innerText"))
        a.ir(servidor.raiz + "/antigo.html")
        certo("acentos de uma página antiga", espera("$('h1').textContent === 'Ação à moda antiga' && document.title === 'Página antiga'"), js("return document.body.innerText"))
        a.ir(servidor.raiz + "/")
        js("$('input[name=q]').value = 'produto 7'; $('input[name=q]').form.requestSubmit(); return 1")
        certo("busca", espera("location.pathname === '/_copia/busca.html' && [...document.querySelectorAll('#r a')].some(x => x.textContent === 'Produto 7')"), js("return location.href + document.body.innerText"))
        js("[...document.querySelectorAll('#r a')].find(x => x.textContent === 'Produto 7').click(); return 1")
        certo("do resultado da busca para a página", espera("$('h1').textContent === 'Produto 7' && $('h1 ~ img').naturalWidth === 8"), js("return location.href"))
        a.ir(servidor.raiz + "/")
        js("$('input[name=nome]').value = 'Ana'; $('input[name=nome]').form.requestSubmit(); $('input[type=password]').value = 'segredo123'; $('input[type=password]').form.requestSubmit(); return 1")
        guardado = js("return localStorage.getItem('_copia_envios')")
        certo("formulário fica no aparelho", guardado and "Ana" in guardado and js("return location.pathname === '/'"), guardado)
        certo("senha não é guardada nem enviada", "segredo123" not in (guardado or "") and js("return !Object.values(localStorage).join().includes('segredo123')"))
        a.ir(servidor.raiz + "/nao/veio")
        certo("página que não veio", espera("document.body.innerText.includes('não veio na cópia') && $('#o').href.endsWith('/nao/veio') && !$('#o').href.startsWith(location.origin)"), js("return document.body.innerText"))
        certo("nada saiu para a internet", not fora, fora[:5])
    servidor.parar()
    return 1 if ruim else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
