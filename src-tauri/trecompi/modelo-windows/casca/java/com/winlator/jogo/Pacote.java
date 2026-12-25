package com.winlator.jogo;

import com.winlator.core.StreamUtils;

import java.io.BufferedReader;
import java.io.FileReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/**
 * O nome deste app. Os programas do Winlator levam a pasta /data/data/com.winlator escrita por dentro; ao sair
 * do pacote ela vira a pasta deste app. O nome novo tem o mesmo tamanho do velho, então nada muda de lugar.
 */
public final class Pacote {
    private static final String VELHO = "com.winlator";
    public static final String NOME = descobrir();
    private static final String PASTA = "/data/data/";
    private static final byte[] DE = (PASTA + VELHO).getBytes(StandardCharsets.US_ASCII);
    private static final byte[] PARA = (PASTA + NOME).getBytes(StandardCharsets.US_ASCII);
    private static final int[] PULO = new int[256];

    static {
        Arrays.fill(PULO, DE.length);
        for (int i = 0; i < DE.length - 1; i++) PULO[DE[i] & 0xFF] = DE.length - 1 - i;
        if (DE.length != PARA.length) throw new IllegalStateException("o nome do pacote precisa ter " + VELHO.length() + " letras: " + NOME);
    }

    private Pacote() {}

    /** O nome do processo é o do pacote. */
    private static String descobrir() {
        try (BufferedReader r = new BufferedReader(new FileReader("/proc/self/cmdline"))) {
            String linha = r.readLine();
            int fim = linha.indexOf('\0');
            String nome = fim >= 0 ? linha.substring(0, fim) : linha;
            return nome.contains(":") ? nome.substring(0, nome.indexOf(':')) : nome;
        }
        catch (IOException | RuntimeException e) {
            return VELHO;
        }
    }

    public static String trocar(String texto) {
        return texto.replace(PASTA + VELHO, PASTA + NOME);
    }

    private static void trocar(byte[] b, int fim) {
        int ultimo = DE.length - 1;
        for (int i = ultimo; i < fim; i += PULO[b[i] & 0xFF]) {
            int k = ultimo;
            while (k >= 0 && b[i - ultimo + k] == DE[k]) k--;
            if (k < 0) System.arraycopy(PARA, 0, b, i - ultimo, PARA.length);
        }
    }

    /** Copia trocando a pasta, mesmo quando ela cai entre dois pedaços lidos. */
    public static boolean copiar(InputStream in, OutputStream out) {
        if (NOME.equals(VELHO)) return StreamUtils.copy(in, out);
        try {
            byte[] b = new byte[StreamUtils.BUFFER_SIZE];
            int cheio = 0, sobra = DE.length - 1, n;
            while ((n = in.read(b, cheio, b.length - cheio)) != -1) {
                cheio += n;
                if (cheio <= sobra) continue;
                trocar(b, cheio);
                out.write(b, 0, cheio - sobra);
                System.arraycopy(b, cheio - sobra, b, 0, sobra);
                cheio = sobra;
            }
            out.write(b, 0, cheio);
            out.flush();
            return true;
        }
        catch (IOException e) {
            return false;
        }
    }
}
