package org.trecompi.web;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Properties;

/**
 * Mostra a página de assets/www numa WebView de tela cheia.
 *
 * Os arquivos saem por https://jogo.invalid/, que nunca vai para a rede: assim
 * a página tem uma origem fixa (os jogos salvos ficam) e fetch, WebAssembly e
 * áudio funcionam. Os nomes não diferenciam maiúsculas (os jogos de Windows
 * contam com isso); a lista deles está em assets/trecompi-arquivos.txt.
 *
 * Com site=1 em trecompi.properties, em vez de jogo é a cópia de um site: as
 * barras do aparelho ficam, a página rola e o Voltar vai à página anterior. Com
 * aovivo=ENDEREÇO, abre o site de verdade e só usa a cópia quando falta internet.
 */
public final class Principal extends Activity {
    private static final String HOST = "jogo.invalid";
    private static final int ESCOLHER = 1;
    /** O jogo de PC traz um formato de áudio e, no celular, às vezes pede o outro. */
    private static final String[][] TROCAS = {{".m4a", ".ogg"}, {".ogg", ".m4a"}, {".mp3", ".ogg"},
            {".rpgmvm", ".rpgmvo"}, {".rpgmvo", ".rpgmvm"}, {".m4a_", ".ogg_"}, {".ogg_", ".m4a_"}};

    private final Map<String, String> arquivos = new HashMap<>();
    private WebView tela;
    private FrameLayout raiz;
    private View cheia;
    private WebChromeClient.CustomViewCallback fecharCheia;
    private ValueCallback<Uri[]> escolha;
    private long ultimoVoltar;
    private boolean site;
    private String aoVivo = "";

    @Override
    protected void onCreate(Bundle estado) {
        Properties opcoes = new Properties();
        try (InputStream in = getAssets().open("trecompi.properties")) {
            opcoes.load(new InputStreamReader(in, "UTF-8"));
        } catch (IOException ignorado) {
            // Sem opções: vale o padrão.
        }
        site = "1".equals(opcoes.getProperty("site"));
        aoVivo = opcoes.getProperty("aovivo", "").trim();
        if (site) {
            setTheme(android.R.style.Theme_Material_Light_NoActionBar);
        }
        super.onCreate(estado);
        if (site) {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
            getWindow().setStatusBarColor(Build.VERSION.SDK_INT >= 23 ? 0xFFFFFFFF : 0xFF000000);
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
        if (!site && Build.VERSION.SDK_INT >= 28) {
            getWindow().getAttributes().layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }
        lerLista();

        tela = new WebView(this);
        tela.setBackgroundColor(site ? 0xFFFFFFFF : 0xFF000000);
        if (!site) {
            tela.setOverScrollMode(View.OVER_SCROLL_NEVER);
            tela.setVerticalScrollBarEnabled(false);
            tela.setHorizontalScrollBarEnabled(false);
        }
        WebSettings s = tela.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        if (site) {
            s.setBuiltInZoomControls(true);
            s.setDisplayZoomControls(false);
            tela.setDownloadListener((endereco, agente, disposicao, tipo, tamanho) -> baixar(Uri.parse(endereco), tipo));
        } else {
            s.setTextZoom(100);
        }
        if (!aoVivo.isEmpty()) {
            CookieManager.getInstance().setAcceptThirdPartyCookies(tela, true);
        }
        tela.setWebViewClient(new Cliente());
        tela.setWebChromeClient(new Janela());

        raiz = new FrameLayout(this);
        raiz.addView(tela, cheio());
        String teclas = opcoes.getProperty("teclas", "").trim();
        if (!teclas.isEmpty()) {
            raiz.addView(new Teclas(this, tela, teclas), cheio());
        }
        setContentView(raiz);
        tela.requestFocus();
        if (estado == null || tela.restoreState(estado) == null) {
            tela.loadUrl(aoVivo.isEmpty() ? "https://" + HOST + "/" + opcoes.getProperty("inicio", "index.html") : aoVivo);
        }
    }

    private static FrameLayout.LayoutParams cheio() {
        return new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
    }

    private void lerLista() {
        try (BufferedReader r = new BufferedReader(new InputStreamReader(getAssets().open("trecompi-arquivos.txt"), "UTF-8"))) {
            for (String nome = r.readLine(); nome != null; nome = r.readLine()) {
                arquivos.put(nome.toLowerCase(Locale.ROOT), nome);
            }
        } catch (IOException ignorado) {
            // Sem a lista, só os nomes exatos.
        }
    }

    @Override
    public void onWindowFocusChanged(boolean foco) {
        super.onWindowFocusChanged(foco);
        if (!foco || site) {
            return;
        }
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) {
                c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                c.hide(WindowInsets.Type.systemBars());
            }
        } else {
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    | View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }
    }

    @Override
    protected void onPause() {
        tela.onPause();
        tela.pauseTimers();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        tela.resumeTimers();
        tela.onResume();
    }

    @Override
    protected void onSaveInstanceState(Bundle estado) {
        super.onSaveInstanceState(estado);
        tela.saveState(estado);
    }

    @Override
    protected void onDestroy() {
        raiz.removeAllViews();
        tela.destroy();
        super.onDestroy();
    }

    /** Voltar vira a tecla Esc (menu ou cancelar nos jogos); duas vezes seguidas sai. */
    @Override
    public void onBackPressed() {
        if (cheia != null) {
            fecharCheia.onCustomViewHidden();
            return;
        }
        if (site) {
            if (tela.canGoBack()) {
                tela.goBack();
            } else {
                finish();
            }
            return;
        }
        long agora = SystemClock.uptimeMillis();
        if (agora - ultimoVoltar < 2000) {
            finish();
            return;
        }
        ultimoVoltar = agora;
        tecla(tela, KeyEvent.KEYCODE_ESCAPE, true);
        tecla(tela, KeyEvent.KEYCODE_ESCAPE, false);
        Toast.makeText(this, "Toque de novo para sair", Toast.LENGTH_SHORT).show();
    }

    static void tecla(View alvo, int codigo, boolean desce) {
        long t = SystemClock.uptimeMillis();
        alvo.dispatchKeyEvent(new KeyEvent(t, t, desce ? KeyEvent.ACTION_DOWN : KeyEvent.ACTION_UP, codigo, 0));
    }

    @Override
    protected void onActivityResult(int pedido, int resultado, Intent dados) {
        if (pedido == ESCOLHER && escolha != null) {
            escolha.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultado, dados));
            escolha = null;
        }
    }

    /** Um arquivo que a página não mostra (um PDF, um zip): vai para Downloads e abre no aplicativo dele. */
    private void baixar(Uri u, String tipo) {
        if (!HOST.equals(u.getHost()) || Build.VERSION.SDK_INT < 29) {
            abrirFora(HOST.equals(u.getHost()) && !aoVivo.isEmpty() ? Uri.parse(aoVivo).buildUpon().path(u.getPath()).build() : u);
            return;
        }
        String caminho = achar(u.getPath().replaceFirst("^/+", ""));
        ContentValues v = new ContentValues();
        v.put(MediaStore.MediaColumns.DISPLAY_NAME, caminho.substring(caminho.lastIndexOf('/') + 1));
        v.put(MediaStore.MediaColumns.MIME_TYPE, tipo);
        Uri dest = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
        try (InputStream in = getAssets().open("www/" + caminho); OutputStream out = getContentResolver().openOutputStream(dest)) {
            byte[] b = new byte[1 << 16];
            for (int n = in.read(b); n > 0; n = in.read(b)) {
                out.write(b, 0, n);
            }
            Toast.makeText(this, "Salvo em Downloads", Toast.LENGTH_SHORT).show();
            startActivity(new Intent(Intent.ACTION_VIEW).setDataAndType(dest, tipo).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
        } catch (IOException | ActivityNotFoundException | NullPointerException ignorado) {
            // Sem aplicativo para abrir: o arquivo fica em Downloads.
        }
    }

    private void abrirFora(Uri u) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, u));
        } catch (ActivityNotFoundException ignorado) {
            // Sem navegador: o link não faz nada.
        }
    }

    /** Dois endereços do mesmo dono: site.com, www.site.com e conta.site.com. */
    private static boolean parentes(String a, String b) {
        if (a == null || b == null) {
            return false;
        }
        String curto = a.replaceFirst("^www\\.", ""), outro = b.replaceFirst("^www\\.", "");
        return curto.equals(outro) || curto.endsWith("." + outro) || outro.endsWith("." + curto);
    }

    private String achar(String caminho) {
        String baixo = caminho.toLowerCase(Locale.ROOT);
        String real = arquivos.get(baixo);
        for (int i = 0; real == null && i < TROCAS.length; i++) {
            if (baixo.endsWith(TROCAS[i][0])) {
                real = arquivos.get(baixo.substring(0, baixo.length() - TROCAS[i][0].length()) + TROCAS[i][1]);
            }
        }
        return real == null ? caminho : real;
    }

    private WebResourceResponse arquivo(WebResourceRequest pedido) {
        String caminho = pedido.getUrl().getPath();
        caminho = caminho == null ? "" : caminho.replaceAll("/+", "/").replaceFirst("^/", "");
        if (caminho.isEmpty() || caminho.endsWith("/")) {
            caminho += "index.html";
        }
        if (site && !arquivos.containsKey(caminho.toLowerCase(Locale.ROOT)) && arquivos.containsKey(caminho.toLowerCase(Locale.ROOT) + "/index.html")) {
            caminho += "/index.html";
        }
        caminho = achar(caminho);
        Map<String, String> cab = new HashMap<>();
        cab.put("Access-Control-Allow-Origin", "*");
        cab.put("Accept-Ranges", "bytes");
        cab.put("Cache-Control", "no-cache");
        try {
            InputStream in = getAssets().open("www/" + caminho);
            long tamanho = in.available();
            String faixa = pedido.getRequestHeaders().get("Range");
            if (faixa == null) {
                faixa = pedido.getRequestHeaders().get("range");
            }
            if (faixa != null && faixa.startsWith("bytes=") && !faixa.contains(",") && tamanho > 0) {
                String[] p = faixa.substring(6).split("-", 2);
                long de = p[0].isEmpty() ? Math.max(0, tamanho - Long.parseLong(p[1])) : Long.parseLong(p[0]);
                long ate = p[0].isEmpty() || p.length < 2 || p[1].isEmpty() ? tamanho - 1 : Math.min(tamanho - 1, Long.parseLong(p[1]));
                if (de <= ate) {
                    for (long resta = de; resta > 0; ) {
                        long n = in.skip(resta);
                        if (n <= 0) {
                            break;
                        }
                        resta -= n;
                    }
                    cab.put("Content-Range", "bytes " + de + "-" + ate + "/" + tamanho);
                    cab.put("Content-Length", String.valueOf(ate - de + 1));
                    return new WebResourceResponse(tipo(caminho), null, 206, "Partial Content", cab, new Pedaco(in, ate - de + 1));
                }
            }
            cab.put("Content-Length", String.valueOf(tamanho));
            return new WebResourceResponse(tipo(caminho), texto(caminho) ? "utf-8" : null, 200, "OK", cab, in);
        } catch (IOException | NumberFormatException e) {
            if (site && pedido.isForMainFrame()) {
                try {
                    return new WebResourceResponse("text/html", "utf-8", 404, "Not Found", cab, getAssets().open("www/404.html"));
                } catch (IOException ignorado) {
                    // Sem página de erro: vai a resposta vazia.
                }
            }
            return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", cab, new ByteArrayInputStream(new byte[0]));
        }
    }

    private static boolean texto(String nome) {
        String t = tipo(nome);
        return t.startsWith("text/") || t.equals("application/json") || t.equals("image/svg+xml");
    }

    private static String tipo(String nome) {
        String ext = nome.substring(nome.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT);
        switch (ext) {
            case "html": case "htm": return "text/html";
            case "js": case "mjs": case "cjs": return "text/javascript";
            case "css": return "text/css";
            case "json": case "map": case "webmanifest": return "application/json";
            case "xml": return "text/xml";
            case "txt": case "csv": case "vtt": return "text/plain";
            case "wasm": return "application/wasm";
            case "png": return "image/png";
            case "jpg": case "jpeg": return "image/jpeg";
            case "gif": return "image/gif";
            case "webp": return "image/webp";
            case "svg": return "image/svg+xml";
            case "ico": return "image/x-icon";
            case "mp3": return "audio/mpeg";
            case "ogg": case "oga": case "opus": return "audio/ogg";
            case "m4a": case "aac": return "audio/mp4";
            case "wav": return "audio/wav";
            case "mp4": case "m4v": return "video/mp4";
            case "webm": return "video/webm";
            case "ttf": return "font/ttf";
            case "otf": return "font/otf";
            case "woff": return "font/woff";
            case "woff2": return "font/woff2";
            case "swf": return "application/x-shockwave-flash";
            default: return "application/octet-stream";
        }
    }

    private static final class Pedaco extends FilterInputStream {
        private long resta;

        Pedaco(InputStream in, long tamanho) {
            super(in);
            resta = tamanho;
        }

        @Override
        public int read() throws IOException {
            if (resta <= 0) {
                return -1;
            }
            int b = in.read();
            if (b >= 0) {
                resta--;
            }
            return b;
        }

        @Override
        public int read(byte[] b, int o, int n) throws IOException {
            if (resta <= 0) {
                return -1;
            }
            int lido = in.read(b, o, (int) Math.min(n, resta));
            if (lido > 0) {
                resta -= lido;
            }
            return lido;
        }

        @Override
        public int available() throws IOException {
            return (int) Math.min(in.available(), resta);
        }
    }

    private final class Cliente extends WebViewClient {
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest pedido) {
            return HOST.equals(pedido.getUrl().getHost()) ? arquivo(pedido) : null;
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest pedido) {
            Uri u = pedido.getUrl();
            if (!pedido.isForMainFrame() || HOST.equals(u.getHost()) || !aoVivo.isEmpty() && parentes(u.getHost(), Uri.parse(aoVivo).getHost())) {
                return false;
            }
            // Entrar com a conta de outro lugar começa num desvio do próprio site, e só funciona se continuar aqui dentro.
            if (!aoVivo.isEmpty() && pedido.isRedirect()) {
                return false;
            }
            abrirFora(u);
            return true;
        }

        /** O site de verdade não abriu: a mesma página, na cópia. */
        @Override
        public void onReceivedError(WebView v, WebResourceRequest pedido, WebResourceError erro) {
            Uri u = pedido.getUrl();
            if (!aoVivo.isEmpty() && pedido.isForMainFrame() && !HOST.equals(u.getHost())) {
                String consulta = u.getEncodedQuery();
                v.loadUrl("https://" + HOST + u.getEncodedPath() + (consulta == null ? "" : "?" + consulta));
                Toast.makeText(Principal.this, "Sem internet: esta é a cópia guardada", Toast.LENGTH_LONG).show();
            }
        }
    }

    private final class Janela extends WebChromeClient {
        @Override
        public void onShowCustomView(View v, CustomViewCallback fechar) {
            cheia = v;
            fecharCheia = fechar;
            raiz.addView(v, cheio());
        }

        @Override
        public void onHideCustomView() {
            if (cheia != null) {
                raiz.removeView(cheia);
                cheia = null;
            }
        }

        @Override
        public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> resposta, FileChooserParams p) {
            if (escolha != null) {
                escolha.onReceiveValue(null);
            }
            escolha = resposta;
            try {
                startActivityForResult(p.createIntent(), ESCOLHER);
            } catch (ActivityNotFoundException e) {
                escolha = null;
                return false;
            }
            return true;
        }
    }
}
