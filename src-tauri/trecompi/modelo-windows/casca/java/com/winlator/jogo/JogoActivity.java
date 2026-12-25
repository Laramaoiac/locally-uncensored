package com.winlator.jogo;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.view.WindowManager;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import com.winlator.MainActivity;

import java.io.File;
import java.util.Collections;
import java.util.Locale;

/** O ícone do jogo abre aqui. Se está tudo pronto, vai direto para o jogo, sem mostrar nada. */
public final class JogoActivity extends Activity {
    static final String FECHOU = "fechou";
    private static final int PERMISSAO = 1, ZIP = 2, PASTA = 3;
    private Perfil p;
    private TextView oque;
    private ProgressBar barra;
    private boolean trabalhando;

    @Override
    protected void onCreate(Bundle estado) {
        super.onCreate(estado);
        p = Perfil.de(this);
        if (p == null) {  // o modelo sem jogo dentro é o Winlator de sempre
            startActivity(new Intent(this, MainActivity.class));
            finish();
            return;
        }
        if (Sessao.aberta()) {  // o jogo está aberto embaixo desta tela
            finish();
            return;
        }
        porAtalho();
        if (getIntent().hasExtra(FECHOU)) fechouSozinho(getIntent().getLongExtra(FECHOU, 0));
        else if (Preparo.pronto(this, p)) abrir();
        else if (Perfil.escolhas(this).getBoolean(Preparo.PEDIR, false)) pedirJogo();
        else if (podeLer()) preparar();
        else requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE, Manifest.permission.READ_EXTERNAL_STORAGE}, PERMISSAO);
    }

    private boolean podeLer() {
        return checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED;
    }

    @Override
    public void onRequestPermissionsResult(int pedido, String[] quais, int[] respostas) {
        preparar();  // sem a permissão, o jogo de dentro do APK abre do mesmo jeito; só a cópia dos saves não vai
    }

    /** Segurar o ícone do app mostra "Ajustes e jogos salvos". */
    private void porAtalho() {
        ShortcutManager m = getSystemService(ShortcutManager.class);
        if (m == null || !m.getDynamicShortcuts().isEmpty()) return;
        m.setDynamicShortcuts(Collections.singletonList(new ShortcutInfo.Builder(this, "ajustes")
                .setShortLabel("Ajustes e saves")
                .setLongLabel("Ajustes e jogos salvos")
                .setIcon(Icon.createWithResource(this, com.winlator.R.drawable.icon_settings))
                .setIntent(new Intent(this, AjustesActivity.class).setAction(Intent.ACTION_MAIN))
                .build()));
    }

    // ── a primeira vez ──────────────────────────────────────────────────────

    private void telaDePreparo() {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        Tela t = new Tela(this, true);
        t.icone();
        t.titulo(p.nome);
        t.texto("Preparando… é só na primeira vez", 14, Tela.FRACO, 6);
        barra = t.barra();
        barra.setIndeterminate(true);
        oque = t.texto("", 13, Tela.FRACO, 10);
    }

    private void mostrar(String texto, int por) {
        barra.setIndeterminate(por < 0);
        if (por >= 0) barra.setProgress(por);
        oque.setText(por < 0 ? texto : texto + "  " + por + "%");
    }

    private interface Trabalho { void fazer(Preparo q) throws Preparo.Falha, Preparo.FaltaJogo; }

    private void trabalhar(Trabalho oque) {
        if (trabalhando) return;
        trabalhando = true;
        telaDePreparo();
        Preparo q = new Preparo(this, p, (texto, por) -> runOnUiThread(() -> mostrar(texto, por)));
        new Thread(() -> {
            Runnable depois;
            try {
                oque.fazer(q);
                depois = () -> pronto(q.usado);
            }
            catch (Preparo.FaltaJogo e) {
                depois = this::pedirJogo;
            }
            catch (Preparo.Falha e) {
                depois = () -> deuErrado(e.getMessage());
            }
            Runnable fim = depois;
            runOnUiThread(() -> {
                trabalhando = false;
                if (!isDestroyed()) fim.run();
            });
        }).start();
    }

    private void preparar() {
        trabalhar(Preparo::tudo);
    }

    private void pedirJogo() {
        Tela t = new Tela(this, true);
        t.icone();
        t.titulo("Faltam os arquivos do jogo");
        t.texto("Ponha em Download a pasta de " + p.nome + (p.arquivo.isEmpty() ? ", ou o .zip dela," : ", ou o arquivo " + p.arquivo + ",")
                + " e toque em Procurar. É só esta vez.", 14, Tela.FRACO, 6);
        t.botao("Procurar em Download", this::preparar);
        t.botao("Escolher o arquivo .zip", () -> escolher(new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE), ZIP));
        t.botao("Escolher a pasta do jogo", () -> escolher(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE), PASTA));
        if (Perfil.escolhas(this).getBoolean(Preparo.PEDIR, false)) t.botao("Deixar como estava", () -> {
            Perfil.escolhas(this).edit().remove(Preparo.PEDIR).apply();
            if (Preparo.pronto(this, p)) abrir();
            else pedirJogo();
        });
    }

    private void escolher(Intent i, int pedido) {
        try {
            startActivityForResult(i, pedido);
        }
        catch (android.content.ActivityNotFoundException e) {
            Toast.makeText(this, "Este aparelho não tem o seletor de arquivos: use a pasta Download.", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onActivityResult(int pedido, int resposta, Intent dados) {
        Uri u = resposta == RESULT_OK && dados != null ? dados.getData() : null;
        if (u == null) return;
        if (pedido == ZIP) trabalhar(q -> { q.usarZip(u); q.tudo(); });
        else if (pedido == PASTA) trabalhar(q -> {
            File pasta = pastaDe(u);
            if (pasta == null || !q.usarPasta(pasta, 3)) {
                throw new Preparo.Falha("Não achei o jogo nessa pasta: procurei " + Preparo.nome(p.exe) + ".");
            }
            q.tudo();
        });
    }

    /** O caminho de verdade da pasta escolhida no seletor do Android. */
    private static File pastaDe(Uri u) {
        String[] partes = android.provider.DocumentsContract.getTreeDocumentId(u).split(":", 2);
        if (!"com.android.externalstorage.documents".equals(u.getAuthority()) || partes.length < 2) return null;
        File raiz = partes[0].equalsIgnoreCase("primary") ? Environment.getExternalStorageDirectory() : new File("/storage/" + partes[0]);
        return new File(raiz, partes[1]);
    }

    private void deuErrado(String texto) {
        Tela t = new Tela(this, true);
        t.icone();
        t.titulo("Não deu certo");
        t.texto(texto, 14, Tela.FRACO, 6);
        t.botao("Tentar de novo", this::preparar);
        if (!p.dentro) t.botao("Escolher os arquivos do jogo", this::pedirJogo);
    }

    private void pronto(File zip) {
        if (zip == null || !zip.canWrite()) {
            abrir();
            return;
        }
        new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("O jogo já está no app")
                .setMessage(String.format(new Locale("pt", "BR"), "Apagar %s, que não faz mais falta, e liberar %.1f GB?", zip.getName(), zip.length() / 1e9))
                .setPositiveButton("Apagar", (d, b) -> zip.delete())
                .setNegativeButton("Deixar lá", null)
                .setOnDismissListener(d -> abrir())
                .show();
    }

    // ── abrir ───────────────────────────────────────────────────────────────

    private void abrir() {
        Intent i = Lancamento.pedido(this, p);
        if (i == null) {
            preparar();
            return;
        }
        startActivity(i);
        finish();
        overridePendingTransition(0, 0);
    }

    private void fechouSozinho(long durou) {
        int modo = Perfil.escolhas(this).getInt("modo", 0), quantos = p.modos.size();
        Tela t = new Tela(this, true);
        t.icone();
        t.titulo("O jogo fechou sozinho");
        t.texto("Ficou aberto por " + durou / 1000 + " segundos. Agora: " + p.modo(this).nome + ".", 14, Tela.FRACO, 6);
        if (quantos > 1) {
            String outro = p.modos.get(Math.floorMod(modo + 1, quantos)).nome;
            t.botao("Tentar com " + outro, () -> {
                Perfil.escolhas(this).edit().putInt("modo", Math.floorMod(modo + 1, quantos)).apply();
                abrir();
            });
        }
        t.botao("Abrir de novo", this::abrir);
        t.botao("Ajustes", () -> startActivity(new Intent(this, AjustesActivity.class)));
        t.botao("Guardar o registro em Download", () -> AjustesActivity.guardarRegistro(this, p));
    }
}
