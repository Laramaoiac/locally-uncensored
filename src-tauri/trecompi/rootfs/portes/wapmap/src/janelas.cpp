// Aviso (MessageBox) e escolha de arquivo, desenhados dentro da janela do editor com as letras dele.
#include "tela.h"
#include <windows.h>
#include "WapMap/globals.h"
#include "WapMap/langID.h"
#include <algorithm>
#include <filesystem>
#include <hgefont.h>
namespace fs = std::filesystem;
extern HGE *hge;

namespace {
constexpr DWORD FUNDO = 0xff2a2a2a, BARRA = 0xff3a3a3a, LINHA = 0xff5e5e5e, BOTAO = 0xff474747, ACESO = 0xff666666, CAMPO = 0xff1c1c1c, LETRA = 0xffe8e8e8, FRACA = 0xffa0a0a0;

bool pronto() { return janela && GV && GV->fntMyriad16; }
hgeFont *fonte() { return GV->fntMyriad16; }

void caixa(int x, int y, int w, int h, DWORD cor, DWORD beira = 0) {
    hgeQuad q{};
    float X[4] = {(float) x, (float) (x + w), (float) (x + w), (float) x}, Y[4] = {(float) y, (float) y, (float) (y + h), (float) (y + h)};
    for (int i = 0; i < 4; i++) q.v[i].x = X[i], q.v[i].y = Y[i], q.v[i].col = cor;
    q.blend = BLEND_DEFAULT;
    hge->Gfx_RenderQuad(&q);
    if (beira) { caixa(x, y, w, 1, beira); caixa(x, y + h - 1, w, 1, beira); caixa(x, y, 1, h, beira); caixa(x + w - 1, y, 1, h, beira); }
}
int largura(const std::string &s) { return (int) fonte()->GetStringWidth(s.c_str(), false); }
void escreve(int x, int y, const std::string &s, DWORD cor = LETRA, int alinha = HGETEXT_LEFT) {
    fonte()->SetColor(cor);
    fonte()->Render((float) x, (float) y, alinha, s.c_str(), false);
    fonte()->SetColor(0xffffffff);
}
std::string encurta(std::string s, int max, bool fim = false) {
    if (largura(s) <= max) return s;
    while (!s.empty() && largura("..." + s) > max) fim ? s.pop_back() : (void) s.erase(0, 1);
    return fim ? s + "..." : "..." + s;
}

struct Botao {
    std::string nome;
    int id, x = 0, y = 0, w = 96, h = 28;
    bool dentro(int a, int b) const { return a >= x && a < x + w && b >= y && b < y + h; }
    void pinta(int mx, int my) const {
        caixa(x, y, w, h, dentro(mx, my) ? ACESO : BOTAO, LINHA);
        escreve(x + w / 2, y + 6, nome, LETRA, HGETEXT_CENTER);
    }
};

// Guarda o quadro atual, escurece o fundo e devolve tudo no fim.
struct Modal {
    Imagem fundo = tela;
    int w = tela.w, h = tela.h, mx = -1, my = -1, X = 0, Y = 0;
    bool focoTexto = SDL_IsTextInputActive();
    HCURSOR seta = LoadCursor(nullptr, IDC_ARROW);
    Modal() {
        SDL_CaptureMouse(SDL_FALSE);
        SetCursor(seta);
        SDL_FlushEvents(SDL_KEYDOWN, SDL_MOUSEWHEEL);
        SDL_GetMouseState(&mx, &my);
        for (uint32_t &p : fundo.px) p = 0xff000000 | (p >> 1 & 0x7f7f7f);
    }
    ~Modal() {
        solta_tudo();
        if (GV) GV->SetCursor(DEFAULT);
        SDL_FreeCursor((SDL_Cursor *) seta);
    }
    void comeca(int larg, int alt, const std::string &titulo) {
        hge->Gfx_BeginScene();
        if (w == tela.w && h == tela.h) tela.px = fundo.px;
        else hge->Gfx_Clear(0xff141414);
        X = (tela.w - larg) / 2; Y = std::max(0, (tela.h - alt) / 2);
        caixa(X, Y, larg, alt, FUNDO, LINHA);
        caixa(X + 1, Y + 1, larg - 2, 28, BARRA);
        escreve(X + 10, Y + 7, encurta(titulo, larg - 20, true));
    }
    void acaba() { hge->Gfx_EndScene(); }
};
}  // namespace

int MessageBox(HWND, const char *texto, const char *titulo, UINT tipo) {
    if (!pronto()) {
        fprintf(stderr, "%s: %s\n", titulo ? titulo : "WapMap", texto);
        return tipo & 15 ? IDCANCEL : IDOK;
    }
    std::vector<Botao> bs;
    switch (tipo & 15) {
        case MB_OKCANCEL: bs = {{"OK", IDOK}, {"Cancel", IDCANCEL}}; break;
        case MB_YESNO: bs = {{GETL(Lang_Yes), IDYES}, {GETL(Lang_No), IDNO}}; break;
        case MB_YESNOCANCEL: bs = {{GETL(Lang_Yes), IDYES}, {GETL(Lang_No), IDNO}, {GETL(Lang_Cancel), IDCANCEL}}; break;
        default: bs = {{"OK", IDOK}};
    }
    int larg = std::clamp((int) tela.w - 80, 320, 520);
    // Quebra o texto nas palavras, na largura da caixa.
    std::vector<std::string> ls(1);
    std::string palavra;
    for (const char *p = texto;; p++) {
        if (*p == ' ' || *p == '\n' || !*p) {
            if (!ls.back().empty() && largura(ls.back() + " " + palavra) > larg - 40) ls.emplace_back();
            ls.back() += (ls.back().empty() ? "" : " ") + palavra;
            palavra.clear();
            if (*p == '\n') ls.emplace_back();
            if (!*p) break;
        } else if (*p != '\r') palavra += *p;
    }
    int alt = 29 + 18 + (int) ls.size() * 18 + 18 + 28 + 14, r = 0;
    int esc = (tipo & 15) == MB_OK ? IDOK : (tipo & 15) == MB_YESNO ? IDNO : IDCANCEL;
    Modal m;
    while (!r) {
        m.comeca(larg, alt, titulo ? titulo : "WapMap");
        for (size_t i = 0; i < ls.size(); i++) escreve(m.X + 20, m.Y + 47 + (int) i * 18, ls[i]);
        int x = m.X + (larg - (int) bs.size() * 106 + 10) / 2;
        for (auto &b : bs) b.x = x, b.y = m.Y + alt - 42, x += 106, b.pinta(m.mx, m.my);
        m.acaba();
        SDL_Event e;
        if (!SDL_WaitEvent(&e)) break;
        do {
            if (e.type == SDL_MOUSEMOTION) m.mx = e.motion.x, m.my = e.motion.y;
            if (e.type == SDL_MOUSEBUTTONUP) for (auto &b : bs) if (b.dentro(e.button.x, e.button.y)) r = b.id;
            if (e.type == SDL_KEYDOWN) {
                int k = e.key.keysym.sym;
                if (k == SDLK_RETURN || k == SDLK_KP_ENTER) r = bs[0].id;
                if (k == SDLK_ESCAPE) r = esc;
            }
            if (e.type == SDL_QUIT) r = esc;
            if (e.type == SDL_WINDOWEVENT && e.window.event == SDL_WINDOWEVENT_SIZE_CHANGED) ajusta_tamanho();
        } while (!r && SDL_PollEvent(&e));
    }
    return r;
}

namespace {
struct Item { std::string nome; bool pasta; };

bool escolhe(OPENFILENAME *o, bool grava) {
    if (!pronto()) return false;
    std::vector<std::string> filtros;              // nome, máscara, nome, máscara...
    for (const char *p = o->lpstrFilter; p && *p; p += strlen(p) + 1) filtros.push_back(p);
    size_t filtro = 0;
    std::error_code ec;
    const char *casa = getenv("HOME");
    fs::path pasta = o->lpstrInitialDir && *o->lpstrInitialDir ? o->lpstrInitialDir : "";
    char cwd[MAX_PATH];
    if (pasta.empty() || !fs::is_directory(pasta, ec) || (getcwd(cwd, sizeof cwd) && fs::equivalent(pasta, cwd, ec))) pasta = casa && *casa ? casa : "/";
    pasta = fs::weakly_canonical(pasta, ec);
    std::string nome = o->lpstrFile ? fs::path(o->lpstrFile).filename().string() : "";
    std::vector<Item> itens;
    std::vector<char> sel;
    int rola = 0, ultimo = -1;
    bool relista = true, fim = false, ok = false, varios = !grava && o->Flags & OFN_ALLOWMULTISELECT;
    Modal m;
    Botao sobe{"..", 1}, casab{"Home", 2}, vai{grava ? "Save" : "Open", 3}, sai{GETL(Lang_Cancel), 4}, muda{"", 5};
    auto entra = [&](const fs::path &p) { pasta = p; relista = true; };
    auto confirma = [&]() {
        std::vector<std::string> nomes;
        if (!grava) for (size_t i = 0; i < itens.size(); i++) if (sel[i]) {
            if (itens[i].pasta) { entra(pasta / itens[i].nome); return; }
            nomes.push_back(itens[i].nome);
        }
        if (nomes.size() < 2) {
            if (nome.empty()) return;
            fs::path p = nome[0] == '~' && casa ? fs::path(casa + nome.substr(1)) : pasta / nome;
            // Ao gravar, um nome digitado vence a pasta igual: o WapMap cria uma por mapa.
            bool nomeNovo = grava && nome.find('/') == std::string::npos && nome[0] != '.' && nome[0] != '~';
            if (!nomeNovo && fs::is_directory(p, ec)) { nome.clear(); entra(fs::weakly_canonical(p, ec)); return; }
            if (grava && p.extension().empty() && o->lpstrDefExt) p += std::string(".") + o->lpstrDefExt;
            if (!grava && !fs::is_regular_file(p, ec)) return;
            if (grava && !fs::is_directory(p.parent_path(), ec)) return;
            if (grava && fs::exists(p, ec) && MessageBox(nullptr, (utf8_para_pagina(p.filename().string()) + " already exists. Replace it?").c_str(), "WapMap", MB_YESNO) != IDYES) return;
            if (p.string().size() + 2 > o->nMaxFile) return;
            memset(o->lpstrFile, 0, o->nMaxFile);
            strcpy(o->lpstrFile, p.c_str());
        } else {
            // Vários: a pasta, depois cada nome, separados por zero (formato do Windows).
            std::string r = pasta.string();
            r += '\0';
            for (auto &n : nomes) { r += n; r += '\0'; }
            if (r.size() + 1 > o->nMaxFile) return;
            memset(o->lpstrFile, 0, o->nMaxFile);
            memcpy(o->lpstrFile, r.data(), r.size());
        }
        ok = fim = true;
    };
    while (!fim) {
        if (relista) {
            relista = false; itens.clear(); rola = 0; ultimo = -1;
            std::string masc = filtro * 2 + 1 < filtros.size() ? filtros[filtro * 2 + 1] : "*.*";
            for (auto it = fs::directory_iterator(pasta, fs::directory_options::skip_permission_denied, ec); !ec && it != fs::directory_iterator(); it.increment(ec)) {
                std::string n = it->path().filename().string();
                std::error_code e2;
                bool d = it->is_directory(e2);
                if (n[0] == '.') continue;
                if (!d && masc != "*.*") {
                    std::string x = masc.substr(masc.rfind('.'));
                    if (n.size() < x.size() || strcasecmp(n.c_str() + n.size() - x.size(), x.c_str())) continue;
                }
                itens.push_back({n, d});
            }
            std::sort(itens.begin(), itens.end(), [](const Item &a, const Item &b) { return a.pasta != b.pasta ? a.pasta : strcasecmp(a.nome.c_str(), b.nome.c_str()) < 0; });
            sel.assign(itens.size(), 0);
        }
        int larg = std::min(720, tela.w - 20), alt = std::min(520, tela.h - 20), AL = 24;
        int ly = 68, lh = (alt - ly - 90) / AL * AL, cabem = lh / AL;
        rola = std::clamp(rola, 0, std::max(0, (int) itens.size() - cabem));
        m.comeca(larg, alt, o->lpstrTitle ? o->lpstrTitle : grava ? "Save as" : "Open");
        int X = m.X, Y = m.Y;
        sobe.x = X + 10; sobe.y = Y + 35; sobe.w = 40; casab.x = X + 55; casab.y = Y + 35; casab.w = 60;
        sobe.pinta(m.mx, m.my); casab.pinta(m.mx, m.my);
        escreve(X + 125, Y + 41, encurta(utf8_para_pagina(pasta.string()), larg - 140), FRACA);
        caixa(X + 10, Y + ly, larg - 20, lh, CAMPO, LINHA);
        for (int i = 0; i < cabem && i + rola < (int) itens.size(); i++) {
            auto &it = itens[i + rola];
            int y = Y + ly + i * AL;
            if (sel[i + rola]) caixa(X + 11, y + 1, larg - 34, AL - 2, 0xff2f5d8a);
            else if (m.mx > X + 10 && m.mx < X + larg - 24 && m.my >= y && m.my < y + AL) caixa(X + 11, y + 1, larg - 34, AL - 2, BARRA);
            escreve(X + 20, y + 4, encurta((it.pasta ? "[ ] " : "") + utf8_para_pagina(it.nome) + (it.pasta ? "/" : ""), larg - 60, true), it.pasta ? 0xffffd890 : LETRA);
        }
        if ((int) itens.size() > cabem) {
            int th = std::max(20, lh * cabem / (int) itens.size());
            caixa(X + larg - 21, Y + ly + (lh - th) * rola / ((int) itens.size() - cabem), 9, th, ACESO);
        }
        int cy = Y + ly + lh + 10;
        caixa(X + 10, cy, larg - 20, 28, CAMPO, LINHA);
        escreve(X + 18, cy + 6, encurta(utf8_para_pagina(nome), larg - 50) + (SDL_GetTicks() / 500 % 2 ? "|" : ""));
        vai.x = X + larg - 212; sai.x = X + larg - 106; vai.y = sai.y = cy + 38;
        vai.pinta(m.mx, m.my); sai.pinta(m.mx, m.my);
        if (filtros.size() >= 4) {
            muda.nome = encurta(utf8_para_pagina(filtros[filtro * 2]), 250, true); muda.x = X + 10; muda.y = cy + 38; muda.w = 270;
            muda.pinta(m.mx, m.my);
        }
        m.acaba();

        SDL_Event e;
        if (!SDL_WaitEventTimeout(&e, 500)) continue;
        do {
            if (e.type == SDL_MOUSEMOTION) {
                m.mx = e.motion.x; m.my = e.motion.y;
                if (e.motion.state & SDL_BUTTON_LMASK && m.mx >= X + larg - 24 && m.my >= Y + ly && (int) itens.size() > cabem)
                    rola = (m.my - Y - ly) * ((int) itens.size() - cabem) / std::max(1, lh);
            }
            if (e.type == SDL_MOUSEWHEEL) rola -= e.wheel.y * 3;
            if (e.type == SDL_MOUSEBUTTONDOWN && e.button.button == SDL_BUTTON_LEFT) {
                int a = e.button.x, b = e.button.y;
                if (sobe.dentro(a, b)) entra(pasta.parent_path());
                else if (casab.dentro(a, b)) entra(casa && *casa ? casa : "/");
                else if (vai.dentro(a, b)) confirma();
                else if (sai.dentro(a, b)) fim = true;
                else if (filtros.size() >= 4 && muda.dentro(a, b)) filtro = (filtro + 1) % (filtros.size() / 2), relista = true;
                else if (a > X + 10 && a < X + larg - 24 && b >= Y + ly && b < Y + ly + lh) {
                    int i = (b - Y - ly) / AL + rola;
                    if (i < (int) itens.size()) {
                        SDL_Keymod t = SDL_GetModState();
                        if (varios && t & KMOD_SHIFT && ultimo >= 0) for (int k = std::min(i, ultimo); k <= std::max(i, ultimo); k++) sel[k] = !itens[k].pasta;
                        else if (varios && t & KMOD_CTRL) sel[i] = !sel[i];
                        else { std::fill(sel.begin(), sel.end(), 0); sel[i] = 1; }
                        ultimo = i;
                        if (!itens[i].pasta) nome = itens[i].nome;
                        if (e.button.clicks == 2) { if (itens[i].pasta) entra(pasta / itens[i].nome); else confirma(); }
                    }
                }
            }
            if (e.type == SDL_TEXTINPUT) { nome += e.text.text; std::fill(sel.begin(), sel.end(), 0); }
            if (e.type == SDL_KEYDOWN) {
                int k = e.key.keysym.sym;
                if (k == SDLK_RETURN || k == SDLK_KP_ENTER) confirma();
                if (k == SDLK_ESCAPE) fim = true;
                if (k == SDLK_BACKSPACE && !nome.empty()) {
                    while (nome.size() > 1 && ((unsigned char) nome.back() & 0xc0) == 0x80) nome.pop_back();
                    nome.pop_back();
                    std::fill(sel.begin(), sel.end(), 0);
                }
                if (k == SDLK_PAGEDOWN) rola += cabem;
                if (k == SDLK_PAGEUP) rola -= cabem;
            }
            if (e.type == SDL_QUIT) fim = true;
            if (e.type == SDL_WINDOWEVENT && e.window.event == SDL_WINDOWEVENT_SIZE_CHANGED) ajusta_tamanho();
        } while (!fim && !relista && SDL_PollEvent(&e));
    }
    return ok;
}
}  // namespace

BOOL GetOpenFileName(OPENFILENAME *o) { return escolhe(o, false); }
BOOL GetSaveFileName(OPENFILENAME *o) { return escolhe(o, true); }
