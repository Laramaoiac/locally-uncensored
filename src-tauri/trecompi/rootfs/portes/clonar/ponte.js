// A ponte da cópia. O código do site continua pedindo tudo pelos endereços de sempre; aqui ele recebe o que foi gravado do original.
// Vem antes de qualquer outro programa da página. A lista do que foi gravado está em mapa.js.
(function () {
  'use strict';
  var M = window.__mapa, eu = document.currentScript;
  if (!M || window.__copia) return;
  var R = M.r, aqui = location.origin, rastreio = new RegExp(M.rastreio, 'i'), faltas = [], pt = /^pt/i.test(navigator.language || '');
  var volateis = /^(utm_\w+|fbclid|gclid|msclkid|_|_rsc|t|ts|time|timestamp|cb|cache|cachebust(er)?|rnd|rand|random|nocache|nonce|requestid|request_id|sid|session|sessionid|visitor|uuid)$/i;
  var pagina = eu && eu.getAttribute('data-p') || '', decodificado, porEndereco;
  window.__copia = {faltas: faltas, original: M.original};

  // Mesma conta de clonar.py, para reconhecer um envio pelo que ele leva.
  function soma(t) {
    var a = 0x811c9dc5, b = 0x9dc5 ^ t.length, i, c;
    for (i = 0; i < t.length; i++) { c = t.charCodeAt(i); a = Math.imul(a ^ c, 16777619); b = Math.imul(b ^ c, 2246822519); }
    return ('0000000' + (a >>> 0).toString(16)).slice(-8) + ('0000000' + (b >>> 0).toString(16)).slice(-8);
  }
  function url(x) {
    try { return new URL(x, document.baseURI); } catch (e) { return null; }
  }
  function meu(u) { return u.origin === aqui || M.casas.indexOf(u.host) >= 0; }
  function chave(u) { return (meu(u) ? '' : '//' + u.host) + u.pathname + u.search; }
  function local(u) { return u.pathname + u.search + u.hash; }
  function abre(t) { try { return decodeURIComponent(t.replace(/\+/g, ' ')); } catch (e) { return t; } }

  // O que está gravado para este endereço: [arquivo, situação, cabeçalhos], ou nada.
  function gravado(u, pedido) {
    var k = chave(u), a = R[(pedido || '') + k], i, d;
    if (a || pedido) return a;
    if (!decodificado) { decodificado = {}; for (i in R) decodificado[abre(i)] = R[i]; }
    if ((a = decodificado[abre(k)]) || !u.search) return a;
    // Um número da vez (hora, sorteio) no endereço não faz dele outro pedido.
    d = new URL(u.href);
    Array.from(d.searchParams.keys()).forEach(function (n) { if (volateis.test(n)) d.searchParams.delete(n); });
    if (!porEndereco) {
      porEndereco = {};
      for (i in R) if (i.charAt(0) === '/' && i.indexOf('?') > 0) {
        var x = new URL(i, 'https://x.invalid'), n;
        for (n of Array.from(x.searchParams.keys())) if (volateis.test(n)) x.searchParams.delete(n);
        x.searchParams.sort();
        porEndereco[i.split('?')[0] + '?' + x.searchParams] = R[i];
      }
    }
    d.searchParams.sort();
    return porEndereco[chave(d).split('?')[0] + '?' + d.searchParams];
  }
  // Para onde vai um arquivo que a página pede: o endereço na cópia, ou o mesmo se não há o que trocar.
  function troca(x) {
    if (typeof x !== 'string' && !(x instanceof URL)) return x;
    if (/^\s*(#|data:|blob:|javascript:|about:|mailto:|tel:)/i.test(x) || x === '') return x;
    var u = url(x), a;
    if (!u || !/^https?:$/.test(u.protocol)) return x;
    if (!meu(u) && rastreio.test(u.hostname)) return '/_copia/vazio.js';
    a = gravado(u);
    return a ? a[0] + u.hash : u.origin !== aqui && meu(u) ? local(u) : x;
  }
  function trocaLista(t) {
    if (!t) return t;
    var r = [], partes = String(t).match(/\s*[^\s,]\S*[^\s,](\s+[^,]*)?(,|$)/g) || [];
    partes.forEach(function (p) {
      var m = p.trim().replace(/,$/, '').match(/^(\S+)\s*(.*)$/), u = m && url(m[1]);
      if (!u) return;
      if (gravado(u) || (u.origin === aqui && !u.search)) r.push((troca(m[1]) + ' ' + m[2]).trim());
    });
    return r.length ? r.join(', ') : t;
  }
  function trocaEstilo(t) {
    return t.replace(/url\(\s*(["']?)([^"')]+)\1\s*\)/g, function (tudo, aspa, x) { var n = troca(x); return n === x ? tudo : 'url("' + n + '")'; });
  }

  // O mesmo dentro de um pedaço de página que um programa vai pôr na tela.
  var lugares = M.casas.concat(Object.keys(M.fora)).map(function (h) { return h.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); });
  var temFora = new RegExp('//(' + lugares.join('|') + ')/');
  function trocaHtml(t) {
    t = String(t);
    if (!temFora.test(t)) return t;
    return t.replace(/\b(src|srcset|poster|href)(\s*=\s*)("[^"]*"|'[^']*')/gi, function (tudo, n, igual, v) {
      var x = v.slice(1, -1).replace(/&quot;/g, '"').replace(/&#0*39;|&#x27;|&apos;/gi, "'").replace(/&amp;/g, '&'), y = /srcset/i.test(n) ? trocaLista(x) : troca(x);
      return y === x ? tudo : n + igual + '"' + y.replace(/&/g, '&amp;').replace(/"/g, '&quot;') + '"';
    });
  }

  // ── A página responde pelo endereço que ela tinha ──
  // (um servidor de arquivos põe uma barra no fim do nome de cada pasta)
  var agora = location.pathname + location.search, certo = gravado(new URL(location.href)) || gravado(new URL(location.pathname.replace(/\/$/, '') + location.search, aqui));
  if (certo && pagina !== agora && certo[0] !== location.pathname && !(certo[1] > 299)) return location.replace(certo[0] + location.hash);
  if (pagina && pagina !== agora && (!location.search || pagina.indexOf('?') >= 0)) {
    try { history.replaceState(history.state, '', pagina + location.hash); } catch (e) { /* aberta de um arquivo solto */ }
  }

  // ── Pedidos do programa da página ──
  function texto(c) {
    if (c == null) return '';
    if (typeof c === 'string') return c;
    if (typeof URLSearchParams !== 'undefined' && c instanceof URLSearchParams) return c.toString();
    if (typeof FormData !== 'undefined' && c instanceof FormData) {
      return Array.from(c.entries()).map(function (p) { return p[0] + '=' + (typeof p[1] === 'string' ? p[1] : ''); }).join('\n');
    }
    if (c instanceof ArrayBuffer || ArrayBuffer.isView(c)) return new TextDecoder().decode(c);
    return '';
  }
  function operacao(t) { var m = /"operationName"\s*:\s*"([^"]+)"/.exec(t); return m ? m[1] : ''; }
  // [arquivo, situação, cabeçalhos] do que foi gravado; null se é nosso e não foi; undefined se é de outro lugar e segue o caminho dele.
  function resposta(x, metodo, corpo) {
    var u = url(x), a, k, i, nome, molde, iguais;
    if (!u || !/^https?:$/.test(u.protocol)) return undefined;
    if (!meu(u) && rastreio.test(u.hostname)) return ['', 204, {}];
    if (metodo === 'GET' || metodo === 'HEAD') {
      a = gravado(u);
      if (a) return a;
      if (!meu(u)) return undefined;
      if (!u.search || /\.[a-z0-9]{1,5}$/i.test(u.pathname)) return [u.pathname, 200, null];
    } else {
      a = R[metodo + '#' + soma(corpo) + ' ' + chave(u)];
      if (!a) {
        // Um envio parecido: o mesmo sem contar os números (hora, sorteio); senão o da mesma operação; senão o único deste endereço.
        k = ' ' + chave(u); nome = operacao(corpo); molde = soma(corpo.replace(/[0-9]+/g, '0')); iguais = [];
        for (i in R) if (i.lastIndexOf(metodo + '#', 0) === 0 && i.slice(-k.length) === k) iguais.push(R[i]);
        a = iguais.filter(function (x) { return x[4] === molde; })[0] || nome && iguais.filter(function (x) { return x[3] === nome; })[0] || iguais.length === 1 && !nome && iguais[0];
      }
      if (a) return a;
      if (!meu(u) && !M.fora[u.host]) return undefined;
    }
    faltas.push([metodo, u.href, corpo.slice(0, 2000)]);
    return null;
  }
  function endereco(x) { var u = url(x); return u ? (meu(u) ? aqui + local(u) : u.href) : String(x); }
  var F = window.fetch;
  if (F) {
    window.fetch = function (pedido, op) {
      var eh = typeof Request !== 'undefined' && pedido instanceof Request, x = eh ? pedido.url : String(pedido), eles = this, args = arguments;
      var metodo = String(op && op.method || eh && pedido.method || 'GET').toUpperCase();
      function segue(corpo) {
        var a = resposta(x, metodo, corpo);
        if (a === undefined) return F.apply(window, args);
        if (!a) return new Response('{}', {status: 404, statusText: 'fora da cópia', headers: {'content-type': 'application/json'}});
        function pronta(r) { try { Object.defineProperty(r, 'url', {value: endereco(x)}); } catch (e) { /* fica o da cópia */ } return r; }
        if (!a[0]) return pronta(new Response(null, {status: a[1]}));
        return F.call(window, a[0], {signal: op && op.signal}).then(function (r) {
          if (a[1] === 200 && !a[2] || !r.ok) return pronta(r);
          return r.arrayBuffer().then(function (b) {
            var h = new Headers(r.headers), n;
            for (n in a[2] || {}) h.set(n, a[2][n]);
            return pronta(new Response([101, 204, 205, 304].indexOf(a[1]) >= 0 ? null : b, {status: a[1] || 200, headers: h}));
          });
        });
      }
      try {
        if (metodo === 'GET' || metodo === 'HEAD') return Promise.resolve(segue(''));
        if (eh && !(op && op.body != null)) return pedido.clone().text().then(segue);
        if (op && op.body instanceof Blob) return op.body.text().then(segue);
        return Promise.resolve(segue(texto(op && op.body)));
      } catch (e) { return Promise.reject(e); }
    };
  }
  var X = window.XMLHttpRequest && XMLHttpRequest.prototype;
  if (X) {
    var xAbre = X.open, xManda = X.send;
    X.open = function (metodo, x, async) {
      this.__c = [String(metodo).toUpperCase(), String(x), async === undefined ? true : async];
      return xAbre.apply(this, arguments);
    };
    X.send = function (corpo) {
      var c = this.__c, eu = this, a = c && resposta(c[1], c[0], c[0] === 'GET' || c[0] === 'HEAD' ? '' : texto(corpo));
      if (!c || a === undefined) return xManda.apply(this, arguments);
      var st = a ? a[1] || 200 : 404, cab = a && a[2] || {};
      xAbre.call(this, c[0] === 'HEAD' ? 'HEAD' : 'GET', a && a[0] || '/_copia/falta.json', c[2]);
      function por(n, f) { try { Object.defineProperty(eu, n, {configurable: true, get: f}); } catch (e) { /* fica o da cópia */ } }
      por('responseURL', function () { return eu.readyState < 2 ? '' : endereco(c[1]); });
      if (st !== 200 || a && a[2]) {
        por('status', function () { return eu.readyState < 2 ? 0 : st; });
        por('statusText', function () { return eu.readyState < 2 ? '' : st < 400 ? 'OK' : 'fora da cópia'; });
        var le = X.getResponseHeader, todos = X.getAllResponseHeaders;
        this.getResponseHeader = function (n) { return cab[String(n).toLowerCase()] || le.call(eu, n); };
        this.getAllResponseHeaders = function () {
          return todos.call(eu).split('\r\n').filter(function (l) { return l && !cab[l.split(':')[0].toLowerCase()]; })
            .concat(Object.keys(cab).map(function (n) { return n + ': ' + cab[n]; })).join('\r\n') + '\r\n';
        };
      }
      return xManda.call(this);
    };
  }
  if (navigator.sendBeacon) navigator.sendBeacon = function () { return true; };
  try { delete Navigator.prototype.serviceWorker; } catch (e) { /* sem ele também funciona */ }

  // Conversa ao vivo com o servidor: não há com quem falar. O programa é avisado de que a ligação caiu, como quando falta internet.
  function calado(nome, fechado) {
    if (!window[nome]) return;
    var Falso = function (x) {
      var t = document.createDocumentFragment(), eu = this;
      eu.url = String(x); eu.readyState = 0; eu.bufferedAmount = 0; eu.protocol = eu.extensions = ''; eu.binaryType = 'blob';
      ['addEventListener', 'removeEventListener', 'dispatchEvent'].forEach(function (n) { eu[n] = t[n].bind(t); });
      eu.send = function () {};
      eu.close = function () { eu.readyState = fechado; };
      faltas.push([nome, eu.url, '']);
      setTimeout(function () {
        eu.readyState = fechado;
        ['error', 'close'].forEach(function (n) {
          var e = n === 'close' && window.CloseEvent ? new CloseEvent(n, {code: 1006}) : new Event(n);
          t.dispatchEvent(e);
          if (typeof eu['on' + n] === 'function') eu['on' + n](e);
        });
      }, 50);
    };
    Falso.CONNECTING = 0; Falso.OPEN = 1; Falso.CLOSING = 2; Falso.CLOSED = 3;
    window[nome] = Falso;
  }
  calado('WebSocket', 3);
  calado('EventSource', 2);

  // ── O que a página põe em si mesma ──
  function setter(classe, nome, f) {
    var p = window[classe] && Object.getOwnPropertyDescriptor(window[classe].prototype, nome);
    if (p && p.set) Object.defineProperty(window[classe].prototype, nome, {configurable: true, enumerable: p.enumerable, get: p.get, set: function (v) { p.set.call(this, f(v)); }});
  }
  [['HTMLScriptElement', 'src'], ['HTMLLinkElement', 'href'], ['HTMLImageElement', 'src'], ['HTMLSourceElement', 'src'], ['HTMLMediaElement', 'src'],
    ['HTMLVideoElement', 'poster'], ['HTMLTrackElement', 'src'], ['HTMLEmbedElement', 'src'], ['HTMLIFrameElement', 'src']].forEach(function (x) { setter(x[0], x[1], troca); });
  setter('HTMLImageElement', 'srcset', trocaLista);
  setter('HTMLSourceElement', 'srcset', trocaLista);
  setter('HTMLScriptElement', 'integrity', function () { return ''; });
  setter('HTMLLinkElement', 'integrity', function () { return ''; });
  setter('Element', 'innerHTML', trocaHtml);
  setter('Element', 'outerHTML', trocaHtml);
  var junto = Element.prototype.insertAdjacentHTML, escreve = document.write;
  Element.prototype.insertAdjacentHTML = function (onde, t) { return junto.call(this, onde, trocaHtml(t)); };
  document.write = function () { return escreve.apply(document, Array.from(arguments).map(trocaHtml)); };
  var poe = Element.prototype.setAttribute, COM = /^(SCRIPT|LINK|IMG|SOURCE|VIDEO|AUDIO|TRACK|EMBED|IFRAME|image|use)$/;
  Element.prototype.setAttribute = function (n, v) {
    var k = String(n).toLowerCase();
    if (COM.test(this.tagName)) {
      if (k === 'src' || k === 'poster' || k === 'href' || k === 'xlink:href') v = troca(String(v));
      else if (k === 'srcset' || k === 'imagesrcset') v = trocaLista(String(v));
      else if (k === 'integrity') return;
    }
    return poe.call(this, n, v);
  };
  function arruma(e) {
    if (e.nodeType !== 1) return;
    var v, n;
    if (COM.test(e.tagName) && e.tagName !== 'SCRIPT') {
      ['src', 'href', 'poster'].forEach(function (k) { v = e.getAttribute(k); if (v && (n = troca(v)) !== v) poe.call(e, k, n); });
      v = e.getAttribute('srcset');
      if (v && /https?:|\/\/|\?/.test(v) && (n = trocaLista(v)) !== v) poe.call(e, 'srcset', n);
    }
    v = e.getAttribute('style');
    if (v && v.indexOf('url(') >= 0 && (n = trocaEstilo(v)) !== v) poe.call(e, 'style', n);
    if (e.tagName === 'STYLE' && /url\(/.test(v = e.textContent) && (n = trocaEstilo(v)) !== v) e.textContent = n;
  }
  new MutationObserver(function (l) {
    l.forEach(function (m) {
      if (m.type === 'attributes') return arruma(m.target);
      m.addedNodes.forEach(function (e) {
        arruma(e.nodeType === 3 && m.target.tagName === 'STYLE' ? m.target : e);
        if (e.querySelectorAll) e.querySelectorAll('[src],[srcset],[poster],link[href],[style*="url("],style').forEach(arruma);
      });
    });
  }).observe(document, {childList: true, subtree: true, attributes: true, attributeFilter: ['style']});
  ['Worker', 'SharedWorker', 'Audio'].forEach(function (n) {
    if (window[n] && window.Proxy) window[n] = new Proxy(window[n], {construct: function (T, a) { if (a.length) a[0] = troca(a[0]); return Reflect.construct(T, a); }});
  });
  if (window.FontFace && window.Proxy) window.FontFace = new Proxy(window.FontFace, {construct: function (T, a) { if (typeof a[1] === 'string') a[1] = trocaEstilo(a[1]); return Reflect.construct(T, a); }});

  // ── Ir de uma página a outra ──
  ['pushState', 'replaceState'].forEach(function (n) {
    var f = history[n];
    history[n] = function (e, t, x) {
      var u = x == null ? null : url(x);
      return f.call(this, e, t, u && u.origin !== aqui && meu(u) ? local(u) : x);
    };
  });
  // O endereço da cópia para um lugar deste site, ou nada se é de outro.
  function destino(x) {
    var u = url(x), a;
    if (!u || !/^https?:$/.test(u.protocol) || !meu(u)) return null;
    a = gravado(u);
    return (a ? a[0] : u.pathname + u.search) + u.hash;
  }
  var janela = window.open;
  window.open = function (x) { var d = x && destino(x), a = Array.from(arguments); if (d) a[0] = d; return janela.apply(window, a); };
  function aviso(t, link) {
    var c = document.createElement('div'), s = c.attachShadow ? c.attachShadow({mode: 'open'}) : c;
    c.style.cssText = 'all:initial;position:fixed;z-index:2147483647;left:12px;right:12px;bottom:12px;display:flex;justify-content:center;pointer-events:none';
    s.innerHTML = '<div style="pointer-events:auto;max-width:520px;padding:12px 16px;border-radius:12px;background:#222;color:#fff;font:15px/1.4 system-ui,sans-serif;box-shadow:0 4px 20px #0006"></div>';
    s.firstChild.textContent = t + ' ';
    if (link) {
      var a = document.createElement('a');
      a.href = link; a.target = '_blank'; a.rel = 'noopener'; a.textContent = pt ? 'Abrir no site original' : 'Open the original site';
      a.style.color = '#fff';
      s.firstChild.appendChild(a);
    }
    (document.body || document.documentElement).appendChild(c);
    setTimeout(function () { c.remove(); }, 7000);
  }
  // Um formulário sem programa por trás: a busca procura na cópia; o resto fica guardado aqui e não vai a lugar nenhum. Senha e cartão, nem guardados.
  function envia(f, botao) {
    var u = url(f.getAttribute('action') || location.href), g = String(botao && botao.getAttribute('formmethod') || f.getAttribute('method') || 'get').toLowerCase() !== 'post';
    if (!u || !/^https?:$/.test(u.protocol) || g && !meu(u)) return false;
    var dados = new FormData(f), pares = [], secreto = f.querySelector('input[type=password],[autocomplete^="cc-"],[name*="card" i],[name*="cvv" i],[name*="cartao" i]');
    dados.forEach(function (v, n) { if (typeof v === 'string') pares.push([n, v]); });
    if (secreto) aviso(pt ? 'Isto é uma cópia: entrar e pagar só funciona no site original.' : 'This is a copy: sign-in and payment only work on the original site.', M.original);
    else if (g) {
      var b = new URL(u.href);
      b.search = new URLSearchParams(pares).toString();
      var a = gravado(b), campo = f.querySelector('input[type=search],input[type=text],input:not([type])');
      if (a) location.href = a[0];
      else if (R[u.pathname] || !campo || !campo.value) location.href = local(b);
      else location.href = '/_copia/busca.html?q=' + encodeURIComponent(campo.value);
    } else {
      var gravados = [];
      try {
        gravados = JSON.parse(localStorage.getItem('_copia_envios') || '[]');
        gravados.push({quando: new Date().toISOString(), para: u.href, dados: pares});
        localStorage.setItem('_copia_envios', JSON.stringify(gravados.slice(-200)));
      } catch (e) { /* aparelho sem lugar para guardar */ }
      aviso(pt ? 'Isto é uma cópia: o que você enviou ficou guardado só neste aparelho.' : 'This is a copy: what you sent was only stored on this device.', M.original);
    }
    return true;
  }
  var sub = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () { if (!envia(this)) sub.call(this); };
  addEventListener('submit', function (e) { if (!e.defaultPrevented && envia(e.target, e.submitter)) e.preventDefault(); });
  addEventListener('click', function (e) {
    var a = e.target && e.target.closest && e.target.closest('a[href],area[href]'), d;
    if (!a || e.defaultPrevented || a.hasAttribute('download') || /^\s*(#|javascript:|mailto:|tel:)/i.test(a.getAttribute('href'))) return;
    d = destino(a.href);
    if (d === null || d === local(new URL(a.href)) && new URL(a.href).origin === aqui) return;
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button || (a.target && a.target !== '_self')) { a.href = d; return; }
    e.preventDefault();
    location.href = d;
  });
  if (window.navigation && navigation.addEventListener) {
    navigation.addEventListener('navigate', function (e) {
      var u = url(e.destination.url);
      if (u && e.cancelable && u.origin !== aqui && meu(u)) { e.preventDefault(); setTimeout(function () { location.href = destino(u.href); }, 0); }
    });
  }
})();
