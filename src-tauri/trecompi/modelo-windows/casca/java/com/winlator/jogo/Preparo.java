package com.winlator.jogo;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.os.StatFs;

import com.winlator.container.Container;
import com.winlator.container.ContainerManager;
import com.winlator.container.GraphicsDrivers;
import com.winlator.core.AppUtils;
import com.winlator.core.FileUtils;
import com.winlator.core.WineRegistryEditor;
import com.winlator.core.WineThemeManager;
import com.winlator.xenvironment.RootFS;
import com.winlator.xenvironment.RootFSInstaller;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;

/**
 * Deixa tudo pronto para o jogo abrir: o Windows de dentro, os arquivos do jogo e os jogos salvos.
 * Cada parte só trabalha quando falta, então a segunda vez não faz nada.
 */
final class Preparo {
    interface Aviso { void passo(String texto, int por); }

    /** O texto é para o jogador ler. */
    static final class Falha extends Exception {
        Falha(String texto) { super(texto); }
    }

    /** Falta o jogador dizer onde estão os arquivos do jogo. */
    static final class FaltaJogo extends Exception {}

    /** Nas escolhas: o jogador quer apontar outros arquivos do jogo. */
    static final String PEDIR = "pedir";
    private static final String PASTA = ".wine/drive_c/Jogo", WINDOWS = ".wine/drive_c/windows";
    private static final long FOLGA = 300L << 20;
    private static final long AMBIENTE = 900L << 20;
    private final Context c;
    private final Perfil p;
    private final Aviso aviso;
    /** O .zip que acabou de ser usado e já pode ser apagado, se estiver ao alcance. */
    File usado;

    Preparo(Context c, Perfil p, Aviso aviso) {
        this.c = c;
        this.p = p;
        this.aviso = aviso;
    }

    // ── o que já está pronto ────────────────────────────────────────────────

    static boolean ambiente(Context c) {
        RootFS r = RootFS.find(c);
        return r.isValid() && r.getVersion() >= RootFSInstaller.LATEST_VERSION;
    }

    static Container casa(Context c) {
        List<Container> todos = new ContainerManager(c).getContainers();
        return todos.isEmpty() ? null : todos.get(0);
    }

    /** O programa do jogo, ou null se os arquivos não estão onde deviam. */
    static File programa(Context c, Perfil p, Container casa) {
        SharedPreferences e = Perfil.escolhas(c);
        if (e.getBoolean(PEDIR, false)) return null;
        String fora = e.getString("pasta", null);
        if (fora != null) return achar(new File(fora), p.exe);
        // Um APK novo com outra versão do jogo dentro traz os arquivos dela por cima.
        if (p.dentro && !p.versao.equals(e.getString("versao", ""))) return null;
        return achar(new File(casa.getRootDir(), PASTA), p.exe);
    }

    static boolean pronto(Context c, Perfil p) {
        Container casa = ambiente(c) ? casa(c) : null;
        return casa != null && janelas(c, p) && programa(c, p, casa) != null;
    }

    private static boolean janelas(Context c, Perfil p) {
        return p.janelas.equals(Perfil.escolhas(c).getString("windows", ""));
    }

    // ── o trabalho da primeira vez ──────────────────────────────────────────

    void tudo() throws Falha, FaltaJogo {
        try {
            if (!ambiente(c)) porAmbiente();
            Container casa = casa(c);
            if (casa == null) {
                casa = criarCasa();
                Salvos.trazerDepoisDeInstalar(c, p, casa);
            }
            if (!janelas(c, p)) porJanelas(casa);
            if (programa(c, p, casa) == null) porJogo(casa);
        }
        catch (IOException | JSONException e) {
            throw new Falha(livre(c.getFilesDir()) < FOLGA ? "Acabou o espaço no aparelho." : "Não consegui terminar: " + e.getMessage());
        }
    }

    private void porAmbiente() throws Falha {
        espaco(AMBIENTE);
        aviso.passo("Instalando o Windows do jogo", 0);
        if (!RootFSInstaller.instalar(c, por -> aviso.passo("Instalando o Windows do jogo", por))) {
            throw new Falha("Não consegui instalar o Windows do jogo.");
        }
    }

    private Container criarCasa() throws Falha, JSONException {
        aviso.passo("Criando o computador do jogo", -1);
        JSONObject d = new JSONObject();
        d.put("name", p.nome);
        d.put("screenSize", Container.DEFAULT_SCREEN_SIZE);
        d.put("envVars", Container.DEFAULT_ENV_VARS);
        d.put("graphicsDriver", GraphicsDrivers.getDefaultDriver(c));
        d.put("dxwrapper", Container.DEFAULT_DXWRAPPER);
        d.put("wincomponents", Container.DEFAULT_WINCOMPONENTS);
        d.put("audioDriver", Container.DEFAULT_AUDIO_DRIVER);
        d.put("drives", "D:" + AppUtils.DIRECTORY_DOWNLOADS);
        d.put("startupSelection", Container.STARTUP_SELECTION_ESSENTIAL);
        d.put("box64Preset", p.box64);
        d.put("desktopTheme", WineThemeManager.DEFAULT_DESKTOP_THEME);
        Container casa = new ContainerManager(c).createContainer(d);
        if (casa == null) throw new Falha("Não consegui criar o computador do jogo.");
        return casa;
    }

    /** As DLLs que o instalador que veio com o jogo poria no Windows. Sem dizer "native", o Wine continua usando as dele. */
    private void porJanelas(Container casa) throws IOException {
        try (Zip z = new Zip(new FileInputStream(c.getPackageCodePath()));
             WineRegistryEditor r = new WineRegistryEditor(new File(casa.getRootDir(), ".wine/user.reg"))) {
            for (String dll : z.abrir("assets/" + Perfil.JANELAS + "/", new File(casa.getRootDir(), WINDOWS), feito -> {})) {
                r.setStringValue("Software\\Wine\\DllOverrides", nome(dll).replaceFirst("\\.dll$", ""), "native,builtin");
            }
        }
        Perfil.escolhas(c).edit().putString("windows", p.janelas).apply();
    }

    private void porJogo(Container casa) throws Falha, FaltaJogo, IOException {
        if (p.dentro) {
            try (Zip z = new Zip(new FileInputStream(c.getPackageCodePath()))) {
                abrir(z, "assets/" + Perfil.DADOS + "/", casa);
            }
            return;
        }
        aviso.passo("Procurando os arquivos do jogo", -1);
        for (File onde : lugares()) {
            File[] coisas = onde.listFiles();
            if (coisas == null) continue;
            Arrays.sort(coisas, (a, b) -> Long.compare(parecido(b), parecido(a)));
            for (File f : coisas) {
                if (f.isDirectory() ? usarPasta(f, 3) : usarZip(f, casa)) return;
            }
        }
        throw new FaltaJogo();
    }

    private List<File> lugares() {
        List<File> r = new ArrayList<>();
        r.add(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS));
        r.add(c.getExternalFilesDir(null));
        r.add(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS));
        r.add(Environment.getExternalStorageDirectory());
        r.removeIf(f -> f == null || !f.isDirectory());
        return r;
    }

    /** O que tem o nome do jogo é olhado antes. */
    private long parecido(File f) {
        String a = letras(f.getName()), b = letras(p.nome), z = letras(p.arquivo);
        if (!z.isEmpty() && a.equals(z)) return 3;
        return !b.isEmpty() && a.contains(b) ? 2 : f.getName().toLowerCase(Locale.ROOT).endsWith(".zip") ? 1 : 0;
    }

    private static String letras(String t) {
        return t.toLowerCase(Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]", "");
    }

    /** Usa a pasta do jogo onde ela está, sem copiar. */
    boolean usarPasta(File pasta, int fundo) {
        if (achar(pasta, p.exe) != null) {
            Perfil.escolhas(c).edit().remove(PEDIR).putString("pasta", pasta.getPath()).apply();
            return true;
        }
        File[] dentro = fundo > 0 && !pasta.getName().equals("Android") ? pasta.listFiles(File::isDirectory) : null;
        if (dentro != null) for (File f : dentro) if (usarPasta(f, fundo - 1)) return true;
        return false;
    }

    private boolean usarZip(File f, Container casa) throws Falha, IOException {
        if (!f.getName().toLowerCase(Locale.ROOT).endsWith(".zip") || f.length() < p.tamanho / 20) return false;
        try (Zip z = new Zip(new FileInputStream(f))) {
            String pasta = z.pastaDe(p.exe);
            if (pasta == null) return false;
            abrir(z, pasta, casa);
        }
        catch (java.util.zip.ZipException e) {
            return false;
        }
        usado = f;
        return true;
    }

    /** O .zip que o jogador escolheu. */
    void usarZip(Uri uri) throws Falha, FaltaJogo {
        Container casa = casa(c);
        try (ParcelFileDescriptor d = c.getContentResolver().openFileDescriptor(uri, "r");
             Zip z = new Zip(new FileInputStream(d.getFileDescriptor()))) {
            String pasta = z.pastaDe(p.exe);
            if (pasta == null) throw new Falha("Este .zip não tem o jogo: procurei " + nome(p.exe) + " e não achei.");
            abrir(z, pasta, casa);
        }
        catch (IOException | NullPointerException e) {
            throw new Falha("Não consegui ler esse arquivo. Precisa ser um .zip com a pasta do jogo.");
        }
    }

    private void abrir(Zip z, String pasta, Container casa) throws Falha, IOException {
        long total = Math.max(1, z.tamanho(pasta));
        espaco(total);
        File certo = new File(casa.getRootDir(), PASTA), parte = new File(casa.getRootDir(), PASTA + ".parte");
        boolean novo = !certo.isDirectory();
        if (novo) FileUtils.delete(parte);
        File destino = novo ? parte : certo;  // por cima de uma versão antiga, os saves ao lado do jogo ficam
        destino.mkdirs();
        aviso.passo("Copiando o jogo", 0);
        int[] antes = {-1};
        z.abrir(pasta, destino, feito -> {
            int por = (int) (feito * 100 / total);
            if (por != antes[0]) aviso.passo("Copiando o jogo", antes[0] = por);
        });
        if (novo && !parte.renameTo(certo)) throw new IOException("a pasta do jogo não pôde ser criada");
        if (achar(certo, p.exe) == null) throw new IOException("a cópia do jogo veio incompleta");
        Perfil.escolhas(c).edit().remove(PEDIR).remove("pasta").putString("versao", p.versao).putLong("instalado", System.currentTimeMillis()).apply();
    }

    // ── miudezas ────────────────────────────────────────────────────────────

    private void espaco(long precisa) throws Falha {
        long livre = livre(c.getFilesDir());
        if (livre < precisa + FOLGA) {
            throw new Falha(String.format(new Locale("pt", "BR"), "Falta espaço: preciso de %.1f GB livres e o aparelho tem %.1f GB.",
                    (precisa + FOLGA) / 1e9, livre / 1e9));
        }
    }

    static long livre(File onde) {
        return new StatFs(onde.getPath()).getAvailableBytes();
    }

    static String nome(String caminho) {
        return caminho.substring(caminho.lastIndexOf('/') + 1);
    }

    /** RAIZ/CAMINHO sem diferenciar maiúsculas, como no Windows, ou null. */
    static File achar(File raiz, String caminho) {
        File direto = new File(raiz, caminho);
        if (direto.isFile()) return direto;
        File f = raiz;
        for (String parte : caminho.split("/")) {
            String[] nomes = f.list();
            if (nomes == null) return null;
            String certo = null;
            for (String n : nomes) if (n.equalsIgnoreCase(parte)) certo = n;
            if (certo == null) return null;
            f = new File(f, certo);
        }
        return f.isFile() ? f : null;
    }
}
