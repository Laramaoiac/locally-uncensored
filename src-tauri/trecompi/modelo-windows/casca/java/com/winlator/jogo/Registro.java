package com.winlator.jogo;

import android.content.Context;
import android.os.Build;
import android.os.Environment;

import androidx.preference.PreferenceManager;

import com.winlator.core.FileUtils;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;

/** O que o Windows e o jogo disseram na última vez, para descobrir por que um jogo não abriu. */
final class Registro {
    private static final long MAIOR = 1 << 20;
    private static Writer saida;
    private static long escrito;

    private Registro() {}

    private static File arquivo(Context c) {
        return new File(c.getFilesDir(), "registro.txt");
    }

    static synchronized void abrir(Context c, String sobre) {
        fechar();
        try {
            saida = new BufferedWriter(new OutputStreamWriter(new FileOutputStream(arquivo(c)), StandardCharsets.UTF_8));
            escrito = 0;
        }
        catch (IOException e) {
            saida = null;
        }
        String placa = PreferenceManager.getDefaultSharedPreferences(c).getString("gpu_renderer", "");
        linha(Build.MANUFACTURER + " " + Build.MODEL + ", Android " + Build.VERSION.RELEASE + ", " + placa);
        linha(sobre);
    }

    static synchronized void linha(String texto) {
        if (saida == null || escrito > MAIOR) return;
        try {
            saida.write(texto);
            saida.write('\n');
            escrito += texto.length() + 1;
            if (escrito < 65536) saida.flush();
        }
        catch (IOException e) {
            saida = null;
        }
    }

    static synchronized void fechar() {
        try {
            if (saida != null) saida.close();
        }
        catch (IOException e) {
            // O que já foi gravado basta.
        }
        saida = null;
    }

    /** Uma cópia em Download, para mandar a quem vai arrumar. */
    static synchronized File copiar(Context c, Perfil p) {
        try {
            if (saida != null) saida.flush();
        }
        catch (IOException e) {
            // Vai o que já foi gravado.
        }
        File destino = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                p.nome.replaceAll("[\\\\/:*?\"<>|]", "") + " - registro.txt");
        return FileUtils.copy(arquivo(c), destino) ? destino : null;
    }
}
