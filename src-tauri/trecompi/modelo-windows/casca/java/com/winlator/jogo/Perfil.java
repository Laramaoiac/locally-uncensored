package com.winlator.jogo;

import android.content.Context;
import android.content.SharedPreferences;

import com.winlator.core.FileUtils;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/** O que o motor escreveu em assets/jogo.json: qual é o jogo deste APK e como ele abre. */
public final class Perfil {
    public static final String ARQUIVO = "jogo.json";
    /** Onde o jogo vai dentro do APK, quando vai. */
    public static final String DADOS = "jogo";
    /** O que vai para a pasta do Windows: as DLLs dos instaladores que vieram com o jogo. */
    public static final String JANELAS = "windows";
    public static final String TOQUE_DIRETO = "direto", TOQUE_MOUSE = "mouse", TOQUE_CONTROLE = "controle";
    private static Perfil atual;
    private static boolean lido;

    /** Um jeito de abrir o jogo. Se o primeiro não servir neste aparelho, o jogador passa para o próximo. */
    public static final class Modo {
        public final String nome, dxwrapper, dxwrapperConfig, driver, driverConfig, argumentos, ambiente;

        Modo(JSONObject o) {
            nome = o.optString("nome", "Normal");
            dxwrapper = o.optString("dxwrapper", "dxvk");
            dxwrapperConfig = o.optString("dxwrapperConfig");
            driver = o.optString("driver");
            driverConfig = o.optString("driverConfig");
            argumentos = o.optString("argumentos");
            ambiente = o.optString("ambiente");
        }
    }

    public final String nome, exe, versao, argumentos, ambiente, arquivo, tela, toque, box64, janelas;
    public final boolean dentro;
    /** Quanto o jogo ocupa aberto, em bytes. */
    public final long tamanho;
    public final List<Modo> modos = new ArrayList<>();

    private Perfil(JSONObject o) throws JSONException {
        nome = o.getString("nome");
        exe = o.getString("exe").replace('\\', '/');
        versao = o.optString("versao", "1");
        argumentos = o.optString("argumentos");
        ambiente = o.optString("ambiente");
        arquivo = o.optString("arquivo");
        tela = o.optString("tela", "1280x720");
        toque = o.optString("toque", TOQUE_DIRETO);
        box64 = o.optString("box64", "INTERMEDIATE");
        janelas = o.optString("windows");
        dentro = o.optBoolean("dentro");
        tamanho = o.optLong("tamanho");
        JSONArray lista = o.optJSONArray("modos");
        for (int i = 0; lista != null && i < lista.length(); i++) modos.add(new Modo(lista.getJSONObject(i)));
        if (modos.isEmpty()) modos.add(new Modo(new JSONObject()));
    }

    /** O jogo deste APK, ou null se for o Winlator de sempre. */
    public static synchronized Perfil de(Context c) {
        if (!lido) {
            lido = true;
            try {
                String texto = FileUtils.readString(c, ARQUIVO);
                if (texto != null && !texto.isEmpty()) atual = new Perfil(new JSONObject(texto));
            }
            catch (JSONException e) {
                throw new IllegalStateException("jogo.json com defeito", e);
            }
        }
        return atual;
    }

    public static SharedPreferences escolhas(Context c) {
        return c.getSharedPreferences("jogo", Context.MODE_PRIVATE);
    }

    public Modo modo(Context c) {
        return modos.get(Math.floorMod(escolhas(c).getInt("modo", 0), modos.size()));
    }
}
