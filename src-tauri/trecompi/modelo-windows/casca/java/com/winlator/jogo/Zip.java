package com.winlator.jogo;

import org.apache.commons.compress.archivers.zip.ZipArchiveEntry;
import org.apache.commons.compress.archivers.zip.ZipFile;

import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/** O .zip do jogo, do jeito que ele vier: com ou sem uma pasta por fora, com mais de 4 GB, feito no Windows ou não. */
final class Zip implements AutoCloseable {
    interface Andamento { void feito(long bytes); }

    private final FileInputStream arquivo;
    private final ZipFile zip;

    Zip(FileInputStream arquivo) throws IOException {
        this.arquivo = arquivo;
        zip = ZipFile.builder().setSeekableByteChannel(arquivo.getChannel()).get();
    }

    /** A pasta do .zip em que EXE está ("" se estiver na raiz), ou null se ele não estiver ali. */
    String pastaDe(String exe) {
        String fim = exe.toLowerCase(Locale.ROOT);
        String melhor = null;
        for (ZipArchiveEntry e : Collections.list(zip.getEntries())) {
            String n = e.getName().replace('\\', '/');
            if (!n.toLowerCase(Locale.ROOT).endsWith(fim)) continue;
            String antes = n.substring(0, n.length() - fim.length());
            if ((antes.isEmpty() || antes.endsWith("/")) && (melhor == null || antes.length() < melhor.length())) melhor = antes;
        }
        return melhor;
    }

    long tamanho(String pasta) {
        long soma = 0;
        for (ZipArchiveEntry e : dentroDe(pasta)) soma += Math.max(0, e.getSize());
        return soma;
    }

    private List<ZipArchiveEntry> dentroDe(String pasta) {
        List<ZipArchiveEntry> r = new ArrayList<>();
        for (ZipArchiveEntry e : Collections.list(zip.getEntriesInPhysicalOrder())) {
            if (e.getName().replace('\\', '/').startsWith(pasta)) r.add(e);
        }
        return r;
    }

    /** Abre PASTA em DESTINO e devolve o que saiu, com o caminho a partir dela. */
    List<String> abrir(String pasta, File destino, Andamento andamento) throws IOException {
        List<String> sairam = new ArrayList<>();
        String raiz = destino.getCanonicalPath() + File.separator;
        byte[] b = new byte[256 * 1024];
        long feito = 0;
        for (ZipArchiveEntry e : dentroDe(pasta)) {
            String rel = e.getName().replace('\\', '/').substring(pasta.length());
            if (rel.isEmpty()) continue;
            File f = new File(destino, rel);
            if (!(f.getCanonicalPath() + File.separator).startsWith(raiz)) continue;  // "../" no nome: não sai da pasta
            if (e.isDirectory() || rel.endsWith("/")) {
                f.mkdirs();
                continue;
            }
            File pai = f.getParentFile();
            if (pai != null) pai.mkdirs();
            try (InputStream in = zip.getInputStream(e); OutputStream out = new BufferedOutputStream(new FileOutputStream(f), b.length)) {
                int n;
                while ((n = in.read(b)) > 0) {
                    out.write(b, 0, n);
                    andamento.feito(feito += n);
                }
            }
            sairam.add(rel);
        }
        return sairam;
    }

    @Override
    public void close() throws IOException {
        zip.close();
        arquivo.close();
    }
}
