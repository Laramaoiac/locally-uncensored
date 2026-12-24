// Abre num navegador as páginas que o motor gerou, como o APK faz (origem https://jogo.invalid/), e usa cada uma.
// uso: [CHROMIUM=/caminho/do/chromium] node navegador.cjs PASTA_DO_RODAR
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const PASTA = path.resolve(process.argv[2]);
const TIPOS = { html: 'text/html', js: 'text/javascript', css: 'text/css', json: 'application/json', png: 'image/png', wasm: 'application/wasm', swf: 'application/x-shockwave-flash' };

// Os arquivos de www/ de um APK, ou de um zip de página.
function abrir(saida, nome) {
  const dir = path.join(PASTA, 'saidas', saida, 'pronto');
  const arq = path.join(dir, fs.readdirSync(dir).find((n) => /\.(apk|zip)$/.test(n)));
  const destino = path.join(PASTA, 'paginas', nome);
  fs.rmSync(destino, { recursive: true, force: true });
  execFileSync('python3', ['-I', '-m', 'zipfile', '-e', arq, destino]);
  return arq.endsWith('.apk') ? path.join(destino, 'assets/www') : destino;
}

async function pagina(nav, nome, usar) {
  const [saida, antes] = nome.split(' ');
  const raiz = abrir(saida, nome.replace(/[ /]/g, '-'));
  const erros = [];
  const ctx = await nav.newContext({ viewport: { width: 412, height: 780 }, hasTouch: true });
  const p = await ctx.newPage();
  if (antes) await p.addInitScript(ANTES[antes]);
  else p.on('pageerror', (e) => erros.push(String(e)));
  await p.route('**/*', (r) => {
    const u = new URL(r.request().url());
    const c = path.join(raiz, decodeURIComponent(u.pathname === '/' ? '/index.html' : u.pathname));
    if (u.host !== 'jogo.invalid' || !fs.existsSync(c)) return r.fulfill({ status: 404, body: '' });
    return r.fulfill({ body: fs.readFileSync(c), contentType: TIPOS[path.extname(c).slice(1)] || 'application/octet-stream' });
  });
  const respostas = ['Ana', '2 3'];
  p.prompts = [];
  p.on('dialog', (d) => { p.prompts.push(d.message()); return d.accept(respostas.shift()); });
  const inicio = Date.now();
  try {
    await p.goto('https://jogo.invalid/index.html');
    await usar(p);
    if (erros.length) throw new Error('erros na página: ' + erros.join(' | '));
    console.log(`ok     ${nome} (${Date.now() - inicio} ms)`);
    return 0;
  } catch (e) {
    await p.screenshot({ path: path.join(PASTA, 'paginas', nome.replace(/[ /]/g, '-') + '.png') });
    console.log(`ERRO   ${nome}: ${String(e).slice(0, 700)}\n       na tela: ${(await p.evaluate(() => document.body.innerText)).slice(-400)}`);
    return 1;
  } finally {
    await ctx.close();
  }
}

// O que muda no navegador antes de a página abrir.
const ANTES = {
  // Uma placa que recusa os programas do WebGL 2, como a do emulador do Android.
  'sem-webgl2': () => {
    const g = WebGL2RenderingContext.prototype, liga = g.getProgramParameter, log = g.getProgramInfoLog;
    g.getProgramParameter = function (p, q) { return q === this.LINK_STATUS ? false : liga.call(this, p, q); };
    g.getProgramInfoLog = function (p) { return log.call(this, p) || 'Vertex shader active uniforms exceed GL_MAX_VERTEX_UNIFORM_VECTORS (256)'; };
  },
  'sem-placa': () => {
    const c = HTMLCanvasElement.prototype, abre = c.getContext;
    c.getContext = function (t, ...r) { return /webgl|webgpu/.test(t) ? null : abre.call(this, t, ...r); };
  },
  // Um WebView antigo, que não para o programa no meio: a entrada é pelo prompt.
  'sem-espera': () => { delete WebAssembly.Suspending; delete WebAssembly.promising; },
};

const tela = (p, texto) => p.waitForFunction((t) => document.body.innerText.includes(t), texto, { timeout: 15000 });
const fim = (p, codigo) => p.waitForFunction((c) => window.CODIGO === c, codigo, { timeout: 15000 });

const CASOS = {
  'ola-c-apk': async (p) => {
    await tela(p, 'Nome:');
    await p.keyboard.type('Ana');
    await p.keyboard.press('Enter');
    await tela(p, 'Dois numeros:');
    await p.keyboard.type('2 3');
    await p.keyboard.press('Enter');
    await tela(p, 'Oi, Ana! 2 + 3 = 5');
    await fim(p, 0);
  },
  'conio-c-web': async (p) => {
    await tela(p, 'Use A e D, Q sai');
    for (const t of 'ddaq') await p.keyboard.press(t, { delay: 60 });
    await tela(p, 'fim em x=11');
    await fim(p, 0);
  },
  'placar-zip-web': async (p) => {
    await tela(p, 'melhor: ana com 7');
    await fim(p, 0);
  },
  'site-zip-apk': async (p) => {
    await p.click('#b');
    await p.click('#b');
    await p.waitForFunction(() => document.getElementById('p').textContent === '2' && document.title === 'Clique na bola');
    if (!(await p.evaluate(() => document.getElementById('b').naturalWidth))) throw new Error('a imagem não carregou');
  },
  'ola-c-apk sem-espera': async (p) => {
    await tela(p, 'Oi, Ana! 2 + 3 = 5');
    if (!p.prompts[0].endsWith('Nome:') || !p.prompts[1].includes('Dois numeros:')) throw new Error('o prompt não mostra o console: ' + JSON.stringify(p.prompts));
  },
  // O projeto que o "Refazer do zero" cria: joga uma partida inteira por toques e abre um pacote pelo leitor.
  'parede/limpo.apk.saida': async (p) => {
    const tocar = async (x, y) => { const e = await p.evaluate(() => Tela.escala); await p.touchscreen.tap(x * e, y * e); };
    await p.waitForFunction(() => Tela.a > 0);
    await tocar(270, (await p.evaluate(() => Tela.a)) * 0.55 + 32);
    await p.waitForFunction(() => Tabuleiro.eu);
    for (let n = 0; n < 60 && !(await p.evaluate(() => Tabuleiro.fim)); n++) {
      const [x, y] = await p.evaluate(() => {
        const t = Tabuleiro, { colunas, linhas } = REGRAS.tabuleiro, l = Math.min((Tela.l - 40) / colunas, (Tela.a - 190) / linhas);
        const perto = [...t.inimigos].sort((a, b) => t.dist(a, t.eu) - t.dist(b, t.eu))[0];
        let alvo = perto;
        if (t.dist(t.eu, perto) > 1) {
          const casas = [];
          for (let c = 0; c < colunas; c++) for (let k = 0; k < linhas; k++) if (t.dist(t.eu, { c, l: k }) <= REGRAS.passos && t.dist(t.eu, { c, l: k }) && !t.inimigos.some((i) => i.c === c && i.l === k)) casas.push({ c, l: k });
          alvo = casas.sort((a, b) => t.dist(a, perto) - t.dist(b, perto))[0];
        }
        return [(Tela.l - l * colunas) / 2 + (alvo.c + 0.5) * l, 80 + (alvo.l + 0.5) * l];
      });
      await tocar(x, y);
      await p.waitForTimeout(30);
    }
    if (!(await p.evaluate(() => Tabuleiro.fim))) throw new Error('a partida não acabou');
    await p.addScriptTag({ url: 'leitor.js' });
    const zip = execFileSync('python3', ['-I', '-c', 'import io,sys,zipfile\nb=io.BytesIO()\nz=zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED)\nz.writestr("a/b.txt","ola "*500)\nz.writestr("ç.txt","1",zipfile.ZIP_STORED)\nz.close()\nsys.stdout.buffer.write(b.getvalue())']);
    const abre = (b) => p.evaluate(async (s) => {
      const k = await abrirPacote(new File([Uint8Array.from(atob(s), (c) => c.charCodeAt(0))], 'x'));
      return Promise.all(k.nomes.map(async (n) => [n, await (await k.ler(n)).text()]));
    }, b.toString('base64'));
    const g = Object.fromEntries(await abre(fs.readFileSync(path.join(PASTA, 'amostras/resources.gpak')))), z = Object.fromEntries(await abre(zip));
    if (g['data/classes.gon'] !== 'vida 30\n' || g['vazio.txt'] !== '' || z['a/b.txt'] !== 'ola '.repeat(500) || z['ç.txt'] !== '1') throw new Error('o leitor abriu errado: ' + JSON.stringify([g, z]).slice(0, 300));
    const cortado = await abre(fs.readFileSync(path.join(PASTA, 'amostras/cortado.gpak'))).catch((e) => String(e));
    if (!String(cortado).includes('cortado')) throw new Error('o pacote cortado passou: ' + JSON.stringify(cortado).slice(0, 200));
  },
  'filme-swf-apk sem-webgl2': (p) => azul(p),
  'filme-swf-apk sem-placa': (p) => azul(p),
  'filme-swf-apk': (p) => azul(p),
};

async function azul(p) {
  for (let i = 0; i < 60; i++) {
    await p.waitForTimeout(500);
    try {
      await p.waitForFunction(() => document.querySelector('ruffle-player, ruffle-object, ruffle-embed'), null, { timeout: 20000 });
      const b = await p.screenshot({ type: 'png', clip: { x: 200, y: 380, width: 1, height: 1 }, timeout: 3000 });
      const cor = await p.evaluate(async (s) => {
        const img = await createImageBitmap(await (await fetch('data:image/png;base64,' + s)).blob());
        const c = new OffscreenCanvas(1, 1).getContext('2d');
        c.drawImage(img, 0, 0);
        return [...c.getImageData(0, 0, 1, 1).data];
      }, b.toString('base64'));
      if (Math.abs(cor[0] - 32) < 6 && Math.abs(cor[1] - 64) < 6 && Math.abs(cor[2] - 160) < 6) return;
    } catch (e) {
      // A página pode recarregar, para trocar de desenho, no meio da foto.
      if (!/context was destroyed|navigation|screenshot: Timeout/i.test(String(e))) throw e;
    }
  }
  throw new Error('o filme não pintou o fundo azul');
}

(async () => {
  const nav = await chromium.launch({ executablePath: process.env.CHROMIUM, args: ['--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND'] });
  const r = await Promise.all(Object.entries(CASOS).filter(([s]) => fs.existsSync(path.join(PASTA, 'saidas', s.split(' ')[0]))).map(([s, f]) => pagina(nav, s, f)));
  await nav.close();
  process.exit(r.reduce((a, b) => a + b, 0) ? 1 : 0);
})();
