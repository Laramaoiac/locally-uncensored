package com.winlator.jogo;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Environment;

import com.winlator.container.Container;
import com.winlator.core.FileUtils;
import com.winlator.core.StreamUtils;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipOutputStream;

/**
 * Os jogos salvos. Depois de cada partida vai uma cópia para Documentos, que sobra mesmo se o app
 * for desinstalado; quando ele é instalado de novo, a cópia volta sozinha.
 */
final class Salvos {
    private static final String COPIA = "jogos-salvos.zip";
    private static final String USUARIO = ".wine/drive_c/users/";
    private static final String JOGO = ".wine/drive_c/Jogo/";
    private static final String REGISTRO = ".wine/user.reg";  // é onde os jogos em Unity salvam as preferências
    private static final long MAIOR = 64L << 20, TOTAL = 512L << 20;
    /** O que o jogo refaz sozinho e o que é do Windows. */
    private static final Pattern FORA = Pattern.compile(
            "(^|/)(temp|[^/]*cache[^/]*|crash[^/]*|logs?|webview[^/]*|microsoft|inet[^/]*|desktop|downloads|links|searches|contacts|favorites)(/|$)|\\.(dmp|log|lnk|desktop)$",
            Pattern.CASE_INSENSITIVE);

    private Salvos() {}

    static File cofre(Perfil p) {
        String nome = p.nome.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "").trim();
        return new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOCUMENTS), nome.isEmpty() ? "Jogo" : nome);
    }

    /** {nome no .zip: arquivo} de tudo o que o jogo escreveu e vale guardar. */
    private static Map<String, File> achar(Context c, Container casa) {
        Map<String, File> r = new TreeMap<>();
        File raiz = casa.getRootDir();
        juntar(new File(raiz, USUARIO), USUARIO, 0, r);
        long instalado = Perfil.escolhas(c).getLong("instalado", 0);
        if (instalado > 0) juntar(new File(raiz, JOGO), JOGO, instalado + 2000, r);
        if (!r.isEmpty() || instalado > 0) {
            File reg = new File(raiz, REGISTRO);
            if (reg.isFile()) r.put(REGISTRO, reg);
        }
        return r;
    }

    private static void juntar(File pasta, String nome, long desde, Map<String, File> r) {
        File[] coisas = pasta.listFiles();
        if (coisas == null) return;
        for (File f : coisas) {
            String n = nome + f.getName();
            if (FORA.matcher(n.substring(n.indexOf("drive_c/") + 8)).find() || FileUtils.isSymlink(f)) continue;
            if (f.isDirectory()) juntar(f, n + "/", desde, r);
            else if (f.length() <= MAIOR && f.lastModified() > desde) r.put(n, f);
        }
    }

    /** Muda quando algum jogo salvo muda; o registro do Windows sozinho não conta. */
    private static String marca(Map<String, File> salvos) {
        long quando = 0, bytes = 0;
        int n = 0;
        for (Map.Entry<String, File> s : salvos.entrySet()) {
            if (s.getKey().equals(REGISTRO)) continue;
            quando = Math.max(quando, s.getValue().lastModified());
            bytes += s.getValue().length();
            n++;
        }
        return n + "/" + bytes + "/" + quando;
    }

    private static int gravar(Map<String, File> salvos, OutputStream saida) throws IOException {
        long soma = 0;
        int n = 0;
        try (ZipOutputStream z = new ZipOutputStream(new BufferedOutputStream(saida))) {
            for (Map.Entry<String, File> s : salvos.entrySet()) {
                if ((soma += s.getValue().length()) > TOTAL) break;
                ZipEntry e = new ZipEntry(s.getKey());
                e.setTime(s.getValue().lastModified());
                z.putNextEntry(e);
                try (InputStream in = new FileInputStream(s.getValue())) {
                    if (!StreamUtils.copy(in, z)) throw new IOException("faltou espaço");
                }
                z.closeEntry();
                n++;
            }
        }
        return n;
    }

    /** A cópia de depois da partida. Não faz nada se nada mudou. */
    static synchronized boolean automatico(Context c) {
        Perfil p = Perfil.de(c);
        Container casa = p != null ? Preparo.casa(c) : null;
        if (casa == null) return false;
        Map<String, File> salvos = achar(c, casa);
        String marca = marca(salvos);
        SharedPreferences e = Perfil.escolhas(c);
        File pasta = cofre(p), certa = new File(pasta, COPIA);
        if (marca.startsWith("0/") || (marca.equals(e.getString("copia", "")) && certa.isFile())) return false;
        if (!pasta.isDirectory() && !pasta.mkdirs()) return false;
        File parte = new File(pasta, COPIA + ".parte");
        try {
            gravar(salvos, new FileOutputStream(parte));
        }
        catch (IOException x) {
            parte.delete();
            return false;
        }
        if (certa.isFile()) {
            // Uma cópia que não é desta instalação nunca é trocada: fica guardada com a data dela.
            boolean nossa = !e.getString("copia", "").isEmpty();
            String data = new SimpleDateFormat("yyyy-MM-dd-HHmm", Locale.ROOT).format(new Date(certa.lastModified()));
            File antiga = new File(pasta, nossa ? "jogos-salvos-anterior.zip" : "jogos-salvos-" + data + ".zip");
            if (nossa) antiga.delete();
            certa.renameTo(antiga);
        }
        if (!parte.renameTo(certa)) return false;
        e.edit().putString("copia", marca).apply();
        return true;
    }

    /** A cópia que o jogador pediu, no lugar que ele escolheu. Devolve quantos arquivos foram. */
    static int copiar(Context c, OutputStream saida) throws IOException {
        Container casa = Preparo.casa(c);
        if (casa == null) throw new IOException("o jogo ainda não foi aberto");
        return gravar(achar(c, casa), saida);
    }

    /** Põe de volta os jogos salvos de uma cópia. Devolve quantos arquivos voltaram. */
    static int trazer(Container casa, InputStream entrada) throws IOException {
        File raiz = casa.getRootDir();
        String dentro = new File(raiz, ".wine").getCanonicalPath() + File.separator;
        int n = 0;
        try (ZipInputStream z = new ZipInputStream(new BufferedInputStream(entrada))) {
            ZipEntry e;
            while ((e = z.getNextEntry()) != null) {
                String nome = e.getName();
                if (e.isDirectory() || !(nome.startsWith(USUARIO) || nome.startsWith(JOGO) || nome.equals(REGISTRO))) continue;
                File f = new File(raiz, nome);
                if (!f.getCanonicalPath().startsWith(dentro)) continue;
                File pai = f.getParentFile();
                if (pai != null) pai.mkdirs();
                try (OutputStream out = new BufferedOutputStream(new FileOutputStream(f))) {
                    if (!StreamUtils.copy(z, out)) throw new IOException("faltou espaço");
                }
                if (e.getTime() > 0) f.setLastModified(e.getTime());
                n++;
            }
        }
        return n;
    }

    static void trazerDepoisDeInstalar(Context c, Perfil p, Container casa) {
        File copia = new File(cofre(p), COPIA);
        if (!copia.isFile()) return;
        try {
            if (trazer(casa, new FileInputStream(copia)) > 0) Perfil.escolhas(c).edit().putString("copia", "trazida").apply();
        }
        catch (IOException e) {
            // Sem permissão ou com a cópia estragada, o jogo começa do zero e a cópia fica onde está.
        }
    }
}
