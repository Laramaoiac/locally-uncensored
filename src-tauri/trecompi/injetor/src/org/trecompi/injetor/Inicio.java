package org.trecompi.injetor;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.pm.ProviderInfo;
import android.database.Cursor;
import android.net.Uri;
import android.util.Log;

/**
 * Carrega uma biblioteca nativa quando o app abre, antes da primeira tela.
 *
 * O motor põe esta classe num .dex a mais do APK e a declara no manifesto com a
 * autoridade "pacote.trecompi.NOME": o fim da autoridade é a biblioteca. Assim
 * nada do código do app muda.
 */
public final class Inicio extends ContentProvider {
    @Override
    public void attachInfo(Context contexto, ProviderInfo info) {
        super.attachInfo(contexto, info);
        String nome = info.authority.substring(info.authority.lastIndexOf('.') + 1);
        try {
            System.loadLibrary(nome);
        } catch (Throwable x) {
            Log.e("Trecompi", nome + " não carregou", x);
        }
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public Cursor query(Uri uri, String[] colunas, String filtro, String[] valores, String ordem) {
        return null;
    }

    @Override
    public String getType(Uri uri) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues valores) {
        return null;
    }

    @Override
    public int delete(Uri uri, String filtro, String[] valores) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues valores, String filtro, String[] args) {
        return 0;
    }
}
