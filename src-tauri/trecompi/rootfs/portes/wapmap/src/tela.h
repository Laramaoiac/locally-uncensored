// Desenho na CPU e estado da janela, usados pela HGE e pelas janelas de aviso.
#pragma once
#include <SDL.h>
#include <cstdint>
#include <vector>
#include <string>
#include <hge.h>

struct Imagem {
    int w = 0, h = 0;
    std::vector<uint32_t> px;
    void cria(int nw, int nh, uint32_t cor = 0) { w = nw; h = nh; px.assign((size_t) w * h, cor); }
};
struct Corte { int x, y, w, h; };

void desenha_quad(Imagem &d, const Corte &c, const Imagem *t, const hgeVertex v[4], int modo);
void desenha_triangulo(Imagem &d, const Corte &c, const Imagem *t, const hgeVertex &a, const hgeVertex &b, const hgeVertex &e, int modo);
void desenha_linha(Imagem &d, const Corte &c, float x1, float y1, float x2, float y2, uint32_t cor);

extern SDL_Window *janela;
extern Imagem tela;
void mostra_tela();
// Um evento da SDL traduzido para as teclas da HGE (0 = nada a fazer).
int tecla_hge(SDL_Keycode k);
void solta_tudo();          // depois de uma janela modal: nada fica apertado
bool ajusta_tamanho();      // a janela mudou de tamanho durante uma modal
int modal(const char *texto, const char *titulo, unsigned tipo);
std::string utf8_para_pagina(const std::string &s, int pagina = 1252);
