package org.trecompi.web;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Controle na tela para jogos que só usam o teclado: setas à esquerda e
 * botões à direita. A opção "teclas" lista os botões ("Z X SPACE ENTER"). O
 * botão "teclas", no alto, mostra e esconde; fora dos botões o toque passa
 * para o jogo.
 */
final class Teclas extends View {
    private static final class Botao {
        final String nome;
        final int codigo;
        float x;
        float y;
        float r;

        Botao(String nome, int codigo) {
            this.nome = nome;
            this.codigo = codigo;
        }
    }

    private static final int[] SETAS = {KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_UP,
            KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_DPAD_DOWN};

    private final View alvo;
    private final List<Botao> botoes = new ArrayList<>();
    private final Set<Integer> apertadas = new HashSet<>();
    private final Paint tinta = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float dp;
    private final RectF chave = new RectF();
    private boolean visivel = true;
    private boolean meu;
    private float cx;
    private float cy;
    private float raio;

    Teclas(Context c, View alvo, String lista) {
        super(c);
        this.alvo = alvo;
        dp = getResources().getDisplayMetrics().density;
        for (String n : lista.split("[ ,]+")) {
            int k = KeyEvent.keyCodeFromString("KEYCODE_" + n);
            if (k != KeyEvent.KEYCODE_UNKNOWN) {
                botoes.add(new Botao(n.equals("SPACE") ? "espaço" : n.equals("ENTER") ? "enter" : n, k));
            }
        }
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        float lado = Math.min(w, h);
        raio = Math.min(lado * 0.2f, 88 * dp);
        cx = raio + 20 * dp;
        cy = h - raio - 20 * dp;
        float r = Math.min(lado * 0.085f, 36 * dp);
        for (int i = 0; i < botoes.size(); i++) {
            Botao b = botoes.get(i);
            b.r = r;
            b.x = w - 20 * dp - r - (i % 2) * r * 2.4f;
            b.y = h - 20 * dp - r - (i / 2) * r * 2.4f;
        }
        chave.set(w / 2f - 34 * dp, 0, w / 2f + 34 * dp, 26 * dp);
    }

    @Override
    protected void onDraw(Canvas c) {
        tinta.setTextAlign(Paint.Align.CENTER);
        tinta.setTextSize(12 * dp);
        tinta.setColor(0x33FFFFFF);
        c.drawRoundRect(chave, 8 * dp, 8 * dp, tinta);
        tinta.setColor(0xB3FFFFFF);
        c.drawText("teclas", chave.centerX(), 17 * dp, tinta);
        if (!visivel) {
            return;
        }
        tinta.setColor(0x26FFFFFF);
        c.drawCircle(cx, cy, raio, tinta);
        for (int i = 0; i < 4; i++) {
            float dx = i == 0 ? -1 : i == 2 ? 1 : 0;
            float dy = i == 1 ? -1 : i == 3 ? 1 : 0;
            tinta.setColor(apertadas.contains(SETAS[i]) ? 0xB3FFFFFF : 0x59FFFFFF);
            c.drawCircle(cx + dx * raio * 0.64f, cy + dy * raio * 0.64f, raio * 0.26f, tinta);
        }
        for (Botao b : botoes) {
            tinta.setColor(apertadas.contains(b.codigo) ? 0x99FFFFFF : 0x40FFFFFF);
            c.drawCircle(b.x, b.y, b.r, tinta);
            tinta.setColor(0xCCFFFFFF);
            c.drawText(b.nome, b.x, b.y + 4 * dp, tinta);
        }
    }

    private void somar(Set<Integer> agora, float x, float y) {
        float dx = x - cx;
        float dy = y - cy;
        float d = (float) Math.hypot(dx, dy);
        if (d < raio * 1.35f && d > raio * 0.18f) {
            if (Math.abs(dx) > d * 0.38f) {
                agora.add(dx < 0 ? SETAS[0] : SETAS[2]);
            }
            if (Math.abs(dy) > d * 0.38f) {
                agora.add(dy < 0 ? SETAS[1] : SETAS[3]);
            }
        }
        for (Botao b : botoes) {
            if (Math.hypot(x - b.x, y - b.y) < b.r * 1.2f) {
                agora.add(b.codigo);
            }
        }
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        int acao = e.getActionMasked();
        if (acao == MotionEvent.ACTION_DOWN) {
            if (chave.contains(e.getX(), e.getY())) {
                visivel = !visivel;
                invalidate();
                return true;
            }
            Set<Integer> toque = new HashSet<>();
            if (visivel) {
                somar(toque, e.getX(), e.getY());
            }
            meu = !toque.isEmpty();
        }
        if (!meu) {
            return false;
        }
        Set<Integer> agora = new HashSet<>();
        if (acao != MotionEvent.ACTION_UP && acao != MotionEvent.ACTION_CANCEL) {
            for (int i = 0; i < e.getPointerCount(); i++) {
                if (acao == MotionEvent.ACTION_POINTER_UP && i == e.getActionIndex()) {
                    continue;
                }
                somar(agora, e.getX(i), e.getY(i));
            }
        }
        for (int k : new ArrayList<>(apertadas)) {
            if (!agora.contains(k)) {
                Principal.tecla(alvo, k, false);
            }
        }
        for (int k : agora) {
            if (!apertadas.contains(k)) {
                Principal.tecla(alvo, k, true);
            }
        }
        if (!agora.equals(apertadas)) {
            apertadas.clear();
            apertadas.addAll(agora);
            invalidate();
        }
        return true;
    }
}
