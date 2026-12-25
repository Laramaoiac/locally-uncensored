package com.winlator.jogo;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

/** As poucas telas do app, montadas aqui para não depender do visual do Winlator. */
final class Tela {
    static final int FUNDO = 0xFF0B0B0C, CARTAO = 0xFF1C1C1F, CLARO = 0xFFEDEDEF, FRACO = 0xFF9A9AA2;
    private final Activity a;
    final LinearLayout coluna;

    Tela(Activity a, boolean meio) {
        this.a = a;
        coluna = new LinearLayout(a);
        coluna.setOrientation(LinearLayout.VERTICAL);
        coluna.setGravity(meio ? Gravity.CENTER : Gravity.TOP);
        coluna.setPadding(dp(28), dp(24), dp(28), dp(24));
        ScrollView rola = new ScrollView(a);
        rola.setFillViewport(true);
        rola.setBackgroundColor(FUNDO);
        rola.setFitsSystemWindows(true);
        rola.addView(coluna, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        a.setContentView(rola);
    }

    int dp(int n) {
        return Math.round(n * a.getResources().getDisplayMetrics().density);
    }

    private LinearLayout.LayoutParams lugar(int larg, int alt, int acima) {
        LinearLayout.LayoutParams l = new LinearLayout.LayoutParams(larg, alt);
        l.topMargin = dp(acima);
        return l;
    }

    void icone() {
        ImageView v = new ImageView(a);
        v.setImageDrawable(a.getApplicationInfo().loadIcon(a.getPackageManager()));
        coluna.addView(v, lugar(dp(96), dp(96), 0));
    }

    TextView texto(String t, int tamanho, int cor, int acima) {
        TextView v = new TextView(a);
        v.setText(t);
        v.setTextSize(tamanho);
        v.setTextColor(cor);
        v.setGravity(coluna.getGravity() & Gravity.HORIZONTAL_GRAVITY_MASK);
        coluna.addView(v, lugar(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, acima));
        return v;
    }

    TextView titulo(String t) {
        TextView v = texto(t, 20, CLARO, 14);
        v.setTypeface(Typeface.DEFAULT_BOLD);
        return v;
    }

    ProgressBar barra() {
        ProgressBar b = new ProgressBar(a, null, android.R.attr.progressBarStyleHorizontal);
        b.setMax(100);
        b.setProgressTintList(ColorStateList.valueOf(CLARO));
        b.setIndeterminateTintList(ColorStateList.valueOf(CLARO));
        coluna.addView(b, lugar(dp(260), dp(6), 14));
        return b;
    }

    private RippleDrawable cartao() {
        GradientDrawable g = new GradientDrawable();
        g.setColor(CARTAO);
        g.setCornerRadius(dp(12));
        return new RippleDrawable(ColorStateList.valueOf(Color.DKGRAY), g, null);
    }

    void botao(String t, Runnable fazer) {
        TextView v = new TextView(a);
        v.setText(t);
        v.setTextSize(16);
        v.setTextColor(CLARO);
        v.setGravity(Gravity.CENTER);
        v.setPadding(dp(20), dp(13), dp(20), dp(13));
        v.setBackground(cartao());
        v.setFocusable(true);
        v.setOnClickListener(x -> fazer.run());
        coluna.addView(v, lugar(dp(320), ViewGroup.LayoutParams.WRAP_CONTENT, 10));
    }

    /** Uma linha de ajuste: o nome em cima e o que vale agora embaixo. */
    void linha(String nome, String valor, Runnable fazer) {
        LinearLayout l = new LinearLayout(a);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(dp(16), dp(12), dp(16), dp(12));
        l.setBackground(cartao());
        l.setFocusable(true);
        TextView n = new TextView(a), v = new TextView(a);
        n.setText(nome);
        n.setTextSize(16);
        n.setTextColor(CLARO);
        v.setText(valor);
        v.setTextSize(13);
        v.setTextColor(FRACO);
        v.setVisibility(valor.isEmpty() ? View.GONE : View.VISIBLE);
        l.addView(n);
        l.addView(v);
        l.setOnClickListener(x -> fazer.run());
        coluna.addView(l, lugar(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 8));
    }
}
