package com.winlator.jogo;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.widget.Toast;

import com.winlator.MainActivity;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;

/** Vídeo, tela, toque e os jogos salvos. O que muda aqui vale na próxima vez que o jogo abrir. */
public final class AjustesActivity extends Activity {
    private static final int GUARDAR = 1, TRAZER = 2;
    private static final String[][] TELAS = {
            {"1280x720", "Como no computador (1280×720)"}, {"cheia:720", "Enchendo a tela do aparelho"},
            {"960x540", "Mais leve (960×540)"}, {"1920x1080", "Mais nítida (1920×1080)"}, {"cheia:1080", "Mais nítida, enchendo a tela"}};
    private static final String[][] TOQUES = {
            {Perfil.TOQUE_DIRETO, "O dedo é o mouse"}, {Perfil.TOQUE_MOUSE, "O dedo empurra o cursor"}, {Perfil.TOQUE_CONTROLE, "Controle na tela"}};
    private static final String[][] VELOCIDADES = {
            {"INTERMEDIATE", "Equilibrada"}, {"PERFORMANCE", "Mais rápida"}, {"CONSERVATIVE", "Mais estável"}, {"STABILITY", "A mais segura, e a mais lenta"}};
    private Perfil p;
    private SharedPreferences e;

    @Override
    protected void onCreate(Bundle estado) {
        super.onCreate(estado);
        p = Perfil.de(this);
        if (p == null) {
            finish();
            return;
        }
        e = Perfil.escolhas(this);
        desenhar();
    }

    private void desenhar() {
        Tela t = new Tela(this, false);
        t.titulo(p.nome);
        t.texto("O que mudar aqui vale na próxima vez que o jogo abrir.", 13, Tela.FRACO, 2);
        if (p.modos.size() > 1) {
            String[][] modos = new String[p.modos.size()][];
            for (int i = 0; i < modos.length; i++) modos[i] = new String[]{String.valueOf(i), p.modos.get(i).nome};
            String agora = String.valueOf(Math.floorMod(e.getInt("modo", 0), modos.length));
            t.linha("Vídeo", nome(modos, agora), () -> escolher("Vídeo", modos, agora, v -> e.edit().putInt("modo", Integer.parseInt(v)).apply()));
        }
        opcao(t, "Tela", "tela", TELAS, p.tela);
        opcao(t, "Toque", "toque", TOQUES, p.toque);
        opcao(t, "Velocidade", "box64", VELOCIDADES, p.box64);
        boolean fps = e.getBoolean("fps", false);
        t.linha("Quadros por segundo na tela", fps ? "Mostrando" : "Escondidos", () -> {
            e.edit().putBoolean("fps", !fps).apply();
            desenhar();
        });
        t.linha("Botões do controle na tela", "Mudar os botões de lugar", () ->
                startActivity(new Intent(this, MainActivity.class).putExtra("edit_input_controls", true).putExtra("selected_profile_id", 3)));

        t.titulo("Jogos salvos");
        File copia = Salvos.cofre(p);
        t.texto("Depois de cada partida uma cópia vai para " + copia.getParentFile().getName() + "/" + copia.getName()
                + ". Ela fica mesmo se o app for desinstalado e volta sozinha.", 13, Tela.FRACO, 2);
        t.linha("Guardar uma cópia agora", "Escolha onde: Drive, Download…", () ->
                pedir(new Intent(Intent.ACTION_CREATE_DOCUMENT).setType("application/zip").addCategory(Intent.CATEGORY_OPENABLE)
                        .putExtra(Intent.EXTRA_TITLE, p.nome + " - jogos salvos.zip"), GUARDAR));
        t.linha("Trazer uma cópia", "Troca os jogos salvos deste aparelho pelos da cópia", () -> {
            if (Sessao.aberta()) dizer("Feche o jogo antes de trazer uma cópia.");
            else pedir(new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE), TRAZER);
        });

        t.titulo("Se algo der errado");
        t.linha("Guardar o registro em Download", "O que o Windows disse na última vez", () -> guardarRegistro(this, p));
        if (!p.dentro) t.linha("Escolher de novo os arquivos do jogo", "Os jogos salvos ficam", () -> {
            e.edit().putBoolean(Preparo.PEDIR, true).apply();
            dizer("Na próxima vez que abrir, o app pede os arquivos.");
        });
    }

    private interface Escolha { void feita(String valor); }

    private void opcao(Tela t, String titulo, String chave, String[][] opcoes, String padrao) {
        String agora = e.getString(chave, padrao);
        t.linha(titulo, nome(opcoes, agora), () -> escolher(titulo, opcoes, agora, v -> e.edit().putString(chave, v).apply()));
    }

    private static String nome(String[][] opcoes, String valor) {
        for (String[] o : opcoes) if (o[0].equals(valor)) return o[1];
        return valor;
    }

    private void escolher(String titulo, String[][] opcoes, String agora, Escolha feita) {
        List<String> nomes = new ArrayList<>();
        int marcada = -1;
        for (int i = 0; i < opcoes.length; i++) {
            nomes.add(opcoes[i][1]);
            if (opcoes[i][0].equals(agora)) marcada = i;
        }
        new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert).setTitle(titulo)
                .setSingleChoiceItems(nomes.toArray(new String[0]), marcada, (d, i) -> {
                    feita.feita(opcoes[i][0]);
                    d.dismiss();
                    desenhar();
                }).show();
    }

    private void dizer(String texto) {
        Toast.makeText(this, texto, Toast.LENGTH_LONG).show();
    }

    private void pedir(Intent i, int qual) {
        try {
            startActivityForResult(i, qual);
        }
        catch (android.content.ActivityNotFoundException x) {
            dizer("Este aparelho não tem o seletor de arquivos.");
        }
    }

    @Override
    protected void onActivityResult(int pedido, int resposta, Intent dados) {
        Uri u = resposta == RESULT_OK && dados != null ? dados.getData() : null;
        if (u == null) return;
        new Thread(() -> {
            String fim;
            try {
                if (pedido == GUARDAR) {
                    try (OutputStream out = getContentResolver().openOutputStream(u)) {
                        fim = "Cópia guardada: " + Salvos.copiar(this, out) + " arquivos.";
                    }
                }
                else {
                    com.winlator.container.Container casa = Preparo.casa(this);
                    if (casa == null) throw new IOException("abra o jogo uma vez antes");
                    try (InputStream in = getContentResolver().openInputStream(u)) {
                        int n = Salvos.trazer(casa, in);
                        fim = n > 0 ? "Pronto: " + n + " arquivos de volta." : "Esse arquivo não é uma cópia dos jogos salvos.";
                    }
                }
            }
            catch (IOException x) {
                fim = "Não deu certo: " + x.getMessage();
            }
            String texto = fim;
            runOnUiThread(() -> dizer(texto));
        }).start();
    }

    static void guardarRegistro(Activity a, Perfil p) {
        File f = Registro.copiar(a, p);
        Toast.makeText(a, f != null ? "Está em Download: " + f.getName() : "Não consegui gravar em Download.", Toast.LENGTH_LONG).show();
    }
}
