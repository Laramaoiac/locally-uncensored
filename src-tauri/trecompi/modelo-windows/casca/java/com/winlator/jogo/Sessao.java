package com.winlator.jogo;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.os.SystemClock;

import com.winlator.core.ProcessHelper;

/** Uma partida: do Windows ligar até o app fechar. É o que a tela do Winlator chama quando há um jogo no APK. */
public final class Sessao {
    /** Se acabar antes disto sem ninguém pedir, o jogo não abriu. */
    private static final int CEDO = 45_000;
    private static volatile boolean aberta, encerrando;
    private static long comeco;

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
        Registro.abrir(a, p.nome + " (" + p.exe + "), modo: " + p.modo(a).nome);
        ProcessHelper.addDebugCallback(Registro::linha);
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

    /** Fecha o app depois de guardar os jogos salvos. Falso se este APK é o Winlator de sempre. */
    public static boolean encerrar(Activity a, boolean pediu) {
        if (Perfil.de(a) == null) return false;
        synchronized (Sessao.class) {
            if (encerrando) return true;
            encerrando = true;
        }
        long durou = SystemClock.elapsedRealtime() - comeco;
        new Thread(() -> {
            Salvos.automatico(a);
            Registro.linha("durou " + durou / 1000 + " s" + (pediu ? ", o jogador saiu" : ""));
            Registro.fechar();
            a.runOnUiThread(() -> {
                if (!pediu && durou < CEDO) {
                    Intent i = Intent.makeRestartActivityTask(new android.content.ComponentName(a, JogoActivity.class));
                    a.startActivity(i.putExtra(JogoActivity.FECHOU, durou));
                }
                else a.finishAndRemoveTask();
                a.getWindow().getDecorView().postDelayed(() -> Runtime.getRuntime().exit(0), 350);
            });
        }).start();
        return true;
    }
}
