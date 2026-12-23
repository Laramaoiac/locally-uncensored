// Abre num navegador as páginas que o motor gerou, como o APK faz (origem https://jogo.invalid/), e usa cada uma.
// uso: [CHROMIUM=/caminho/do/chromium] node navegador.cjs PASTA_DO_RODAR
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const PASTA = path.resolve(process.argv[2]);
const TIPOS = { html: 'text/html', js: 'text/javascript', css: 'text/css', json: 'application/json', png: 'image/png', wasm: 'application/wasm', swf: 'application/x-shockwave-flash' };

// Os arquivos de www/ de um APK, ou de um zip de página.
function abrir(saida) {
  const dir = path.join(PASTA, 'saidas', saida, 'pronto');
  const arq = path.join(dir, fs.readdirSync(dir).find((n) => /\.(apk|zip)$/.test(n)));
  const destino = path.join(PASTA, 'paginas', saida);
  fs.rmSync(destino, { recursive: true, force: true });
  execFileSync('python3', ['-I', '-m', 'zipfile', '-e', arq, destino]);
  return arq.endsWith('.apk') ? path.join(destino, 'assets/www') : destino;
}

async function pagina(nav, saida, usar) {
  const raiz = abrir(saida);
  const erros = [];
  const ctx = await nav.newContext({ viewport: { width: 412, height: 780 }, hasTouch: true });
  const p = await ctx.newPage();
  p.on('pageerror', (e) => erros.push(String(e)));
  await p.route('**/*', (r) => {
    const u = new URL(r.request().url());
    const c = path.join(raiz, decodeURIComponent(u.pathname === '/' ? '/index.html' : u.pathname));
    if (u.host !== 'jogo.invalid' || !fs.existsSync(c)) return r.fulfill({ status: 404, body: '' });
    return r.fulfill({ body: fs.readFileSync(c), contentType: TIPOS[path.extname(c).slice(1)] || 'application/octet-stream' });
  });
  const inicio = Date.now();
  try {
    await p.goto('https://jogo.invalid/index.html');
    await usar(p);
    if (erros.length) throw new Error('erros na página: ' + erros.join(' | '));
    console.log(`ok     ${saida} (${Date.now() - inicio} ms)`);
    return 0;
  } catch (e) {
    await p.screenshot({ path: path.join(PASTA, 'paginas', saida + '.png') });
    console.log(`ERRO   ${saida}: ${String(e).slice(0, 700)}\n       na tela: ${(await p.evaluate(() => document.body.innerText)).slice(-400)}`);
    return 1;
  } finally {
    await ctx.close();
  }
}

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
  'filme-swf-apk': async (p) => {
    await p.waitForFunction(() => document.querySelector('ruffle-player, ruffle-object, ruffle-embed'), null, { timeout: 20000 });
    for (let i = 0; i < 40; i++) {
      await p.waitForTimeout(500);
      const b = await p.screenshot({ type: 'png', clip: { x: 200, y: 380, width: 1, height: 1 } });
      const cor = await p.evaluate(async (s) => {
        const img = await createImageBitmap(await (await fetch('data:image/png;base64,' + s)).blob());
        const c = new OffscreenCanvas(1, 1).getContext('2d');
        c.drawImage(img, 0, 0);
        return [...c.getImageData(0, 0, 1, 1).data];
      }, b.toString('base64'));
      if (Math.abs(cor[0] - 32) < 6 && Math.abs(cor[1] - 64) < 6 && Math.abs(cor[2] - 160) < 6) return;
    }
    throw new Error('o filme não pintou o fundo azul');
  },
};

(async () => {
  const nav = await chromium.launch({ executablePath: process.env.CHROMIUM });
  const r = await Promise.all(Object.entries(CASOS).filter(([s]) => fs.existsSync(path.join(PASTA, 'saidas', s))).map(([s, f]) => pagina(nav, s, f)));
  await nav.close();
  process.exit(r.reduce((a, b) => a + b, 0) ? 1 : 0);
})();
