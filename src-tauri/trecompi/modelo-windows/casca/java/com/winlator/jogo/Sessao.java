package com.winlator.jogo;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.AlertDialog;
import android.app.ApplicationExitInfo;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.SystemClock;

import com.winlator.core.ProcessHelper;
import com.winlator.xserver.Window;

/** Uma partida: do Windows ligar até o app fechar. É o que a tela do Winlator chama quando há um jogo no APK. */
public final class Sessao {
    /** Quem ficou este tempo com imagem na tela jogou: fechar depois disso é sair do jogo. */
    private static final int JOGOU = 4000, QUADROS = 100;
    /** Como termina um programa que o Android matou (128 + SIGKILL). */
    private static final int MORTO = 137;
    private static final String ABERTA = "aberta", FECHOU = "fechou";
    private static volatile boolean aberta, encerrando;
    private static long comeco, primeiro, ultimo;
    private static int quadros;

    private Sessao() {}

    public static boolean aberta() {
        return aberta;
    }

    public static boolean temJogo(Activity a) {
        return Perfil.de(a) != null;
    }

    public static void comecar(Activity a) {
        Perfil p = Perfil.de(a);
        if (p == null) return;
        aberta = true;
        encerrando = false;
        comeco = SystemClock.elapsedRealtime();
        Perfil.escolhas(a).edit().putLong(ABERTA, System.currentTimeMillis()).commit();
        Registro.abrir(a, p.nome + " (" + p.exe + "), modo: " + p.modo(a).nome);
        ProcessHelper.addDebugCallback(Registro::linha);
    }

    /** Uma janela do jogo mudou na tela. */
    public static void desenhou(Window w) {
        if (w.isDesktopWindow()) return;
        quadros++;
        if (!w.isSurface()) return;  // as telas de erro e de abertura não passam pela placa de vídeo
        ultimo = SystemClock.elapsedRealtime();
        if (primeiro == 0) primeiro = ultimo;
    }

    public static ToqueDireto toque(Activity a, com.winlator.xserver.XServer x, Runnable menu) {
        Perfil p = Perfil.de(a);
        return p != null && Lancamento.toque(a, p).equals(Perfil.TOQUE_DIRETO) ? new ToqueDireto(x, menu) : null;
    }

    public static void ajustes(Activity a) {
        a.startActivity(new Intent(a, AjustesActivity.class));
    }

    /** "Sair" no menu: o que o jogo não salvou se perde, então pergunta. */
    public static void perguntarSair(Activity a, Runnable sair) {
        new AlertDialog.Builder(a, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("Sair do jogo?")
                .setMessage("O que o jogo ainda não salvou se perde.")
                .setPositiveButton("Sair", (d, b) -> sair.run())
                .setNegativeButton("Continuar", null)
                .show();
    }

    /** Fecha o app depois de guardar os jogos salvos. STATUS é o do programa, ou null se foi o jogador que pediu. Falso se este APK é o Winlator de sempre. */
    public static boolean encerrar(Activity a, Integer status) {
        if (Perfil.de(a) == null) return false;
        synchronized (Sessao.class) {
            if (encerrando) return true;
            encerrando = true;
        }
        long durou = SystemClock.elapsedRealtime() - comeco;
        boolean mal = status != null && (status == MORTO || ultimo - primeiro < JOGOU && quadros < QUADROS);
        new Thread(() -> {
            Salvos.automatico(a);
            Registro.linha("durou " + durou / 1000 + " s, " + (status == null ? "o jogador saiu" : "terminou com " + status)
                    + ", " + (ultimo - primeiro) / 1000 + " s com imagem, " + quadros + " mudanças na tela");
            Registro.fechar();
            SharedPreferences.Editor e = Perfil.escolhas(a).edit().remove(ABERTA);
            if (mal) e.putString(FECHOU, status == MORTO ? "O Android fechou o jogo para liberar memória." : "Ficou aberto por " + durou / 1000 + " segundos.");
            e.commit();
            a.runOnUiThread(() -> {
                if (mal) {  // sai já, e o Android abre a tela do aviso noutro processo; se não abrir, ela vem no próximo toque no ícone
                    a.startActivity(Intent.makeRestartActivityTask(new ComponentName(a, JogoActivity.class)));
                    Runtime.getRuntime().exit(0);
                }
                a.finishAndRemoveTask();
                a.getWindow().getDecorView().postDelayed(() -> Runtime.getRuntime().exit(0), 350);
            });
        }).start();
        return true;
    }

    /** Se a última partida não acabou bem, o que dizer dela. Só responde uma vez. */
    static String comoAcabou(Context c) {
        SharedPreferences e = Perfil.escolhas(c);
        String fechou = e.getString(FECHOU, null);
        long desde = e.getLong(ABERTA, 0);
        if (fechou == null && desde == 0) return null;
        e.edit().remove(FECHOU).remove(ABERTA).apply();
        return fechou == null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R ? queda(c, desde) : fechou;
    }

    /** O app inteiro caiu com o jogo na tela: o Android guarda o motivo. */
    @androidx.annotation.RequiresApi(Build.VERSION_CODES.R)
    private static String queda(Context c, long desde) {
        for (ApplicationExitInfo i : c.getSystemService(ActivityManager.class).getHistoricalProcessExitReasons(null, 0, 4)) {
            if (i.getTimestamp() < desde || i.getImportance() > ActivityManager.RunningAppProcessInfo.IMPORTANCE_FOREGROUND) continue;
            switch (i.getReason()) {
                case ApplicationExitInfo.REASON_LOW_MEMORY:
                    return "Faltou memória e o Android fechou o jogo. Feche os outros aplicativos antes de abrir.";
                case ApplicationExitInfo.REASON_CRASH:
                case ApplicationExitInfo.REASON_CRASH_NATIVE:
                case ApplicationExitInfo.REASON_ANR:
                case ApplicationExitInfo.REASON_SIGNALED:
                    return "O app parou no meio do jogo.";
            }
        }
        return null;
    }
}
