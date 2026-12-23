package org.trecompi.web;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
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

    @Override
    protected void onCreate(Bundle estado) {
        super.onCreate(estado);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= 28) {
            getWindow().getAttributes().layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }
        Properties opcoes = new Properties();
        try (InputStream in = getAssets().open("trecompi.properties")) {
            opcoes.load(new InputStreamReader(in, "UTF-8"));
        } catch (IOException ignorado) {
            // Sem opções: vale o padrão.
        }
        lerLista();

        tela = new WebView(this);
        tela.setBackgroundColor(0xFF000000);
        tela.setOverScrollMode(View.OVER_SCROLL_NEVER);
        tela.setVerticalScrollBarEnabled(false);
        tela.setHorizontalScrollBarEnabled(false);
        WebSettings s = tela.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);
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
            tela.loadUrl("https://" + HOST + "/" + opcoes.getProperty("inicio", "index.html"));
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
        if (!foco) {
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
            if (!pedido.isForMainFrame() || HOST.equals(u.getHost())) {
                return false;
            }
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, u));
            } catch (ActivityNotFoundException ignorado) {
                // Sem navegador: o link não faz nada.
            }
            return true;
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
