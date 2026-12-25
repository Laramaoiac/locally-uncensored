package com.winlator.jogo;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Point;
import android.view.WindowManager;

import com.winlator.XServerDisplayActivity;
import com.winlator.container.Container;
import com.winlator.container.GraphicsDrivers;
import com.winlator.core.AppUtils;
import com.winlator.core.FileUtils;
import com.winlator.widget.FrameRating;

import java.io.File;
import java.util.Locale;

/** Escreve o atalho do Windows para o jogo, com as escolhas do jogador, e devolve o pedido que abre a tela dele. */
final class Lancamento {
    private static final String CONTROLE = "3";  // "Virtual Gamepad", dos controles que vêm com o Winlator
    /** Só os erros: dizem por que um jogo não abriu e não pesam. */
    private static final String AVISOS = "WINEDEBUG=-all,err+all DXVK_LOG_LEVEL=info DXVK_LOG_PATH=none VKD3D_DEBUG=err";

    private Lancamento() {}

    static Intent pedido(Context c, Perfil p) {
        SharedPreferences e = Perfil.escolhas(c);
        Perfil.Modo m = p.modo(c);
        Container casa = Preparo.casa(c);
        File exe = casa != null ? Preparo.programa(c, p, casa) : null;
        if (exe == null) return null;

        String fora = e.getString("pasta", null);
        casa.setDrives((fora != null ? "G:" + fora : "") + "D:" + AppUtils.DIRECTORY_DOWNLOADS);
        casa.setHUDMode((byte) (e.getBoolean("fps", false) ? FrameRating.Mode.SIMPLE : FrameRating.Mode.DISABLED).ordinal());
        casa.saveData();

        String base = fora != null ? fora : new File(casa.getRootDir(), ".wine/drive_c").getPath();
        String dos = (fora != null ? "G:" : "C:") + exe.getPath().substring(base.length()).replace('/', '\\');
        String tela = tela(c, e.getString("tela", p.tela));
        String[] lado = tela.split("x");
        String argumentos = (p.argumentos + " " + m.argumentos).trim().replace("{largura}", lado[0]).replace("{altura}", lado[1]);

        StringBuilder t = new StringBuilder("[Desktop Entry]\nType=Application\n");
        t.append("Name=").append(p.nome.replace('\n', ' ')).append('\n');
        t.append("Exec=wine ").append(dos.replace("\\", "\\\\\\\\").replace(" ", "\\\\ ")).append('\n');
        t.append("StartupWMClass=").append(exe.getName().toLowerCase(Locale.ENGLISH)).append("\n\n[Extra Data]\n");
        por(t, "execArgs", argumentos);
        por(t, "screenSize", tela);
        por(t, "graphicsDriver", driver(c, m.driver));
        por(t, "graphicsDriverConfig", m.driverConfig);
        por(t, "dxwrapper", m.dxwrapper);
        por(t, "dxwrapperConfig", m.dxwrapperConfig);
        por(t, "envVars", (AVISOS + " " + p.ambiente + " " + m.ambiente).trim().replaceAll(" +", " "));
        por(t, "box64Preset", e.getString("box64", p.box64));
        if (toque(c, p).equals(Perfil.TOQUE_CONTROLE)) por(t, "controlsProfile", CONTROLE);

        File mesa = new File(casa.getUserDir(), "Desktop");
        mesa.mkdirs();
        File atalho = new File(mesa, "Jogo.desktop");
        FileUtils.writeString(atalho, t.toString());

        Intent i = new Intent(c, XServerDisplayActivity.class);
        i.putExtra("container_id", casa.id);
        i.putExtra("shortcut_path", atalho.getPath());
        return i;
    }

    /** Com só o OpenGL escolhido ("zink"), o Vulkan por baixo dele é o melhor deste aparelho. */
    private static String driver(Context c, String d) {
        return GraphicsDrivers.isOpenGLDriver(d) ? GraphicsDrivers.getDefaultDriver(c).split(",")[0] + "," + d : d;
    }

    static String toque(Context c, Perfil p) {
        return Perfil.escolhas(c).getString("toque", p.toque);
    }

    private static void por(StringBuilder t, String chave, String valor) {
        if (valor != null && !valor.isEmpty()) t.append(chave).append('=').append(valor.replace('\n', ' ')).append('\n');
    }

    /** "1280x720" fica como está; "cheia:720" ganha a largura que enche a tela deste aparelho. */
    static String tela(Context c, String escolha) {
        if (!escolha.startsWith("cheia:")) return escolha;
        int alt = Integer.parseInt(escolha.substring(6));
        Point t = new Point();
        ((WindowManager) c.getSystemService(Context.WINDOW_SERVICE)).getDefaultDisplay().getRealSize(t);
        float aspecto = (float) Math.max(t.x, t.y) / Math.min(t.x, t.y);
        return Math.round(alt * aspecto / 8) * 8 + "x" + alt;
    }
}
