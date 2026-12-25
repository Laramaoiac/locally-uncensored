package com.winlator.jogo;

import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.MotionEvent;

import com.winlator.math.XForm;
import com.winlator.xserver.Pointer;
import com.winlator.xserver.XServer;

/**
 * O dedo é o mouse: encostou, apertou; arrastou, arrastou; soltou, soltou.
 * Dois dedos: toque é o botão direito, arrastar é a rodinha. Quatro dedos abrem o menu.
 */
public final class ToqueDireto {
    /** Entre o cursor chegar e o botão descer: o jogo precisa ver o cursor ali um quadro antes. */
    private static final int ATRASO = 45;
    /** O botão fica embaixo pelo menos isto: um toque rápido não some entre dois quadros. */
    private static final int MINIMO = 80;
    private static final int TOQUE = 350, FOLGA = 14, DENTE = 36;
    private final Handler relogio = new Handler(Looper.getMainLooper());
    private final XServer x;
    private final Runnable menu;
    private final Runnable descer = this::apertar;
    private final Runnable subir = this::soltar;
    private boolean embaixo;
    private long desde, comeco;
    private int dedos, maisDedos;
    private float x0, y0, ultimoX, ultimoY, rodaY;
    private boolean andou, rodou;

    public ToqueDireto(XServer x, Runnable menu) {
        this.x = x;
        this.menu = menu;
    }

    private void apertar() {
        relogio.removeCallbacks(descer);
        relogio.removeCallbacks(subir);
        if (embaixo) return;
        embaixo = true;
        desde = SystemClock.uptimeMillis();
        x.injectPointerButtonPress(Pointer.Button.BUTTON_LEFT);
    }

    private void soltar() {
        relogio.removeCallbacks(subir);
        if (!embaixo) return;
        embaixo = false;
        x.injectPointerButtonRelease(Pointer.Button.BUTTON_LEFT);
    }

    private void soltarJa() {
        relogio.removeCallbacks(descer);
        soltar();
    }

    private void toque(Pointer.Button botao) {
        x.injectPointerButtonPress(botao);
        relogio.postDelayed(() -> x.injectPointerButtonRelease(botao), botao == Pointer.Button.BUTTON_RIGHT ? MINIMO : 0);
    }

    public boolean tocar(MotionEvent e, float[] tela) {
        float[] p = XForm.transformPoint(tela, e.getX(), e.getY());
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                soltarJa();
                dedos = maisDedos = 1;
                andou = rodou = false;
                comeco = SystemClock.uptimeMillis();
                x0 = ultimoX = p[0];
                y0 = ultimoY = p[1];
                x.injectPointerMove((int) x0, (int) y0);
                relogio.postDelayed(descer, ATRASO);
                break;
            case MotionEvent.ACTION_POINTER_DOWN:
                dedos = e.getPointerCount();
                maisDedos = Math.max(maisDedos, dedos);
                soltarJa();  // era o começo de um gesto, não um clique
                rodaY = meio(e, tela);
                break;
            case MotionEvent.ACTION_MOVE:
                if (maisDedos == 1) mover(p);
                else if (maisDedos == 2 && e.getPointerCount() == 2) rodar(meio(e, tela));
                break;
            case MotionEvent.ACTION_POINTER_UP:
                dedos--;
                break;
            case MotionEvent.ACTION_UP:
                boolean rapido = SystemClock.uptimeMillis() - comeco < TOQUE;
                if (maisDedos == 1) {
                    mover(p);  // o arrasto acaba onde o dedo saiu, não na última amostra
                    if (!embaixo) apertar();
                    relogio.postDelayed(subir, Math.max(0, desde + MINIMO - SystemClock.uptimeMillis()));
                }
                else if (maisDedos == 2 && rapido && !rodou) toque(Pointer.Button.BUTTON_RIGHT);
                else if (maisDedos >= 4 && rapido) menu.run();
                dedos = 0;
                break;
            case MotionEvent.ACTION_CANCEL:
                soltarJa();
                dedos = 0;
                break;
        }
        return true;
    }

    private void mover(float[] p) {
        if (!andou && Math.hypot(p[0] - x0, p[1] - y0) < FOLGA) return;  // o dedo treme: o clique sai onde encostou
        if (!embaixo) apertar();  // arrastar começa de onde o dedo encostou
        andou = true;
        if ((int) p[0] == (int) ultimoX && (int) p[1] == (int) ultimoY) return;
        ultimoX = p[0];
        ultimoY = p[1];
        x.injectPointerMove((int) p[0], (int) p[1]);
    }

    private void rodar(float y) {
        while (Math.abs(y - rodaY) >= DENTE) {
            boolean cima = y > rodaY;
            toque(cima ? Pointer.Button.BUTTON_SCROLL_UP : Pointer.Button.BUTTON_SCROLL_DOWN);
            rodaY += cima ? DENTE : -DENTE;
            rodou = true;
        }
    }

    private static float meio(MotionEvent e, float[] tela) {
        float soma = 0;
        for (int i = 0; i < e.getPointerCount(); i++) soma += XForm.transformPoint(tela, e.getX(i), e.getY(i))[1];
        return soma / e.getPointerCount();
    }
}
