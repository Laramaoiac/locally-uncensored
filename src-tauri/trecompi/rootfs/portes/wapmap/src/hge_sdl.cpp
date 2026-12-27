// A HGE que o WapMap usa, refeita sobre a SDL2: janela, teclado, mouse, imagens e som.
// Mesma interface (hge.h); no lugar do Direct3D 9 o desenho é feito na CPU (desenho.cpp).
#include "tela.h"
#include <windows.h>
#include <algorithm>
#include <cmath>
#include <map>
#define STB_IMAGE_IMPLEMENTATION
#include "stb_image.h"

SDL_Window *janela;
Imagem tela;

namespace {
struct Som { std::vector<int16_t> pcm; };          // 44100 Hz, dois canais
struct Canal { int som = 0; double pos = 0; float passo = 1; int vol = 100, pan = 0; bool pausa = false, repete = false, vivo = false; };
struct Evento { hgeInputEvent e; };

constexpr int HZ = 44100;
std::map<HTEXTURE, Imagem> texturas;
std::map<HEFFECT, Som> sons;
std::map<HCHANNEL, Canal> canais;
DWORD proximo = 1;
SDL_AudioDeviceID audio;

hgeCallback funcoes[64];
std::vector<std::string> arrastados;
int solto_x, solto_y;
int borda = 5, fps_fixo = 0;
bool foco = true, sobre = true, sair = false;
std::string titulo = "HGE", erro;

Uint64 t0;
float delta = 0.01f, tempo = 0;
int fps, cfps;
Uint64 t_fps;
unsigned semente = 1;

unsigned char tabela[256];
bool apertado[256];              // na ordem dos eventos, como o GetKeyState do Windows
std::vector<hgeInputEvent> fila;
int tecla = 0, letra = 0;
float mx, my;
int roda = 0;

Imagem *alvo = &tela;
Corte corte{0, 0, 0, 0};
bool transforma = false;
float mt[6];
std::vector<hgeVertex> lote;
int lote_tipo, lote_modo;
HTEXTURE lote_tex;

void corta_tudo() { corte = {0, 0, alvo->w, alvo->h}; }

const Imagem *tex(HTEXTURE t) {
    if (!t) return nullptr;
    auto i = texturas.find(t);
    return i == texturas.end() ? nullptr : &i->second;
}
hgeVertex passa(hgeVertex v) {
    if (transforma) {
        float x = v.x * mt[0] + v.y * mt[2] + mt[4], y = v.x * mt[1] + v.y * mt[3] + mt[5];
        v.x = x; v.y = y;
    }
    return v;
}

void SDLCALL mistura(void *, Uint8 *para, int n) {
    int16_t *o = (int16_t *) para;
    int quadros = n / 4;
    std::vector<int> soma(quadros * 2);
    for (auto &[id, c] : canais) {
        if (!c.vivo || c.pausa) continue;
        auto s = sons.find(c.som);
        if (s == sons.end()) { c.vivo = false; continue; }
        const auto &p = s->second.pcm;
        size_t total = p.size() / 2;
        int e = c.vol * std::min(100, 100 - c.pan) / 100, d = c.vol * std::min(100, 100 + c.pan) / 100;
        for (int i = 0; i < quadros; i++) {
            size_t k = (size_t) c.pos;
            if (k >= total) {
                if (!c.repete || !total) { c.vivo = false; break; }
                c.pos = 0; k = 0;
            }
            soma[i * 2] += p[k * 2] * e / 100;
            soma[i * 2 + 1] += p[k * 2 + 1] * d / 100;
            c.pos += c.passo;
        }
    }
    for (int i = 0; i < quadros * 2; i++) o[i] = (int16_t) std::clamp(soma[i], -32768, 32767);
}
struct TravaSom {
    TravaSom() { if (audio) SDL_LockAudioDevice(audio); }
    ~TravaSom() { if (audio) SDL_UnlockAudioDevice(audio); }
};
Canal *canal(HCHANNEL c) { auto i = canais.find(c); return i == canais.end() ? nullptr : &i->second; }

// O que o Windows (ToAscii) daria: a letra na página 1252, com Ctrl virando controle.
int letra_de(const SDL_KeyboardEvent &k) {
    int s = k.keysym.sym, m = k.keysym.mod;
    bool maius = m & KMOD_SHIFT, caps = m & KMOD_CAPS;
    switch (s) {
        case SDLK_RETURN: case SDLK_KP_ENTER: return '\r';
        case SDLK_BACKSPACE: return 8;
        case SDLK_TAB: return '\t';
        case SDLK_ESCAPE: return 27;
        case SDLK_KP_DIVIDE: return '/';
        case SDLK_KP_MULTIPLY: return '*';
        case SDLK_KP_MINUS: return '-';
        case SDLK_KP_PLUS: return '+';
        case SDLK_KP_PERIOD: return m & KMOD_NUM ? '.' : 0;
    }
    if (s >= SDLK_KP_1 && s <= SDLK_KP_9) return m & KMOD_NUM ? '1' + s - SDLK_KP_1 : 0;
    if (s == SDLK_KP_0) return m & KMOD_NUM ? '0' : 0;
    if (s < 32 || s > 255) return 0;
    if (m & KMOD_CTRL && !(m & KMOD_ALT)) return s >= 'a' && s <= 'z' ? s - 'a' + 1 : 0;
    return s >= 'a' && s <= 'z' && maius != caps ? s - 32 : s;
}

// Shift, Ctrl e Alt como estavam na hora do evento: o SDL_GetModState já está no fim da fila.
int sinais(int f) {
    SDL_Keymod m = SDL_GetModState();
    if (apertado[HGEK_SHIFT]) f |= HGEINP_SHIFT;
    if (apertado[HGEK_CTRL]) f |= HGEINP_CTRL;
    if (apertado[HGEK_ALT]) f |= HGEINP_ALT;
    if (m & KMOD_CAPS) f |= HGEINP_CAPSLOCK;
    if (m & KMOD_NUM) f |= HGEINP_NUMLOCK;
    return f;
}
void entra(int tipo, int k, int f, int chr, int px, int py) {
    hgeInputEvent e{tipo, tipo == INPUT_MOUSEWHEEL ? 0 : k, sinais(f), chr, tipo == INPUT_MOUSEWHEEL ? k : 0, mx, my};
    if (px != -1) {
        e.x = (float) std::clamp(px, 0, std::max(0, tela.w - 1));
        e.y = (float) std::clamp(py, 0, std::max(0, tela.h - 1));
    }
    if ((tipo == INPUT_KEYDOWN && !(f & HGEINP_REPEAT)) || tipo == INPUT_MBUTTONDOWN) tabela[k & 255] |= 1;
    if (tipo == INPUT_KEYUP || tipo == INPUT_MBUTTONUP) tabela[k & 255] |= 2;
    if (tipo == INPUT_KEYDOWN && k) apertado[k & 255] = true;
    if (tipo == INPUT_MBUTTONDOWN) apertado[k & 255] = true;
    if (tipo == INPUT_KEYUP || tipo == INPUT_MBUTTONUP) apertado[k & 255] = false;
    if (tipo == INPUT_KEYDOWN || tipo == INPUT_MBUTTONDOWN) tecla = e.key, letra = e.chr;
    if (tipo == INPUT_MOUSEMOVE || tipo == INPUT_MBUTTONDOWN || tipo == INPUT_MBUTTONUP) mx = e.x, my = e.y;
    if (tipo == INPUT_MOUSEWHEEL) roda += k;
    fila.push_back(e);
}
void limpa_fila() {
    fila.clear();
    memset(tabela, 0, sizeof tabela);
    tecla = letra = roda = 0;
}
bool chama(int f) { return funcoes[f] ? funcoes[f]() : false; }

// Texto que chega sozinho (acento composto, teclado do celular); o comum vem junto com a tecla.
void texto(const char *t) {
    std::string s = utf8_para_pagina(t);
    for (unsigned char c : s) if (c >= 32) entra(INPUT_KEYDOWN, 0, HGEINP_REPEAT, c, -1, -1);
}

void trata(const SDL_Event &e) {
    switch (e.type) {
        case SDL_QUIT:
            if (!funcoes[HGE_EXITFUNC] || chama(HGE_EXITFUNC)) sair = true;
            break;
        case SDL_KEYDOWN: {
            int s = e.key.keysym.sym, m = e.key.keysym.mod;
            if (m & KMOD_ALT && s == SDLK_F4) { SDL_Event q{}; q.type = SDL_QUIT; trata(q); break; }
            if (m & KMOD_ALT && s == SDLK_RETURN) { chama(HGE_FULLSCREENTOGGLEFUNC); break; }
            int k = tecla_hge(s);
            // As teclas de símbolo e de letra ganham o caractere certo do teclado em uso.
            int c = letra_de(e.key);
            if (c >= 32 && !(m & KMOD_CTRL)) {
                SDL_Event t;
                SDL_PumpEvents();
                if (SDL_PeepEvents(&t, 1, SDL_GETEVENT, SDL_TEXTINPUT, SDL_TEXTINPUT) == 1) {
                    std::string p = utf8_para_pagina(t.text.text);
                    if (!p.empty()) c = (unsigned char) p[0];
                }
            }
            entra(INPUT_KEYDOWN, k, e.key.repeat ? HGEINP_REPEAT : 0, c, -1, -1);
            break;
        }
        case SDL_TEXTINPUT: texto(e.text.text); break;
        case SDL_KEYUP: entra(INPUT_KEYUP, tecla_hge(e.key.keysym.sym), 0, letra_de(e.key), -1, -1); break;
        case SDL_MOUSEBUTTONDOWN: case SDL_MOUSEBUTTONUP: {
            int b = e.button.button == SDL_BUTTON_LEFT ? HGEK_LBUTTON : e.button.button == SDL_BUTTON_RIGHT ? HGEK_RBUTTON : e.button.button == SDL_BUTTON_MIDDLE ? HGEK_MBUTTON : 0;
            if (!b) break;
            bool desce = e.type == SDL_MOUSEBUTTONDOWN;
            SDL_CaptureMouse(desce ? SDL_TRUE : SDL_FALSE);
            entra(desce ? INPUT_MBUTTONDOWN : INPUT_MBUTTONUP, b, desce && e.button.clicks == 2 ? HGEINP_REPEAT : 0, 0, e.button.x, e.button.y);
            break;
        }
        case SDL_MOUSEMOTION: entra(INPUT_MOUSEMOVE, 0, 0, 0, e.motion.x, e.motion.y); break;
        case SDL_MOUSEWHEEL: if (e.wheel.y) entra(INPUT_MOUSEWHEEL, e.wheel.y, 0, 0, (int) mx, (int) my); break;
        case SDL_DROPBEGIN: arrastados.clear(); break;
        case SDL_DROPFILE:
            arrastados.push_back(e.drop.file);
            SDL_free(e.drop.file);
            break;
        case SDL_DROPCOMPLETE:
            if (arrastados.empty()) break;
            chama(HGE_FILEDRAGINFUNC);
            SDL_GetGlobalMouseState(&solto_x, &solto_y);
            chama(HGE_FILEDROPFUNC);
            arrastados.clear();
            break;
        case SDL_WINDOWEVENT:
            switch (e.window.event) {
                case SDL_WINDOWEVENT_SIZE_CHANGED: ajusta_tamanho(); break;
                case SDL_WINDOWEVENT_ENTER: sobre = true; break;
                case SDL_WINDOWEVENT_LEAVE: sobre = false; break;
                case SDL_WINDOWEVENT_FOCUS_GAINED: if (!foco) foco = true, chama(HGE_FOCUSGAINFUNC); break;
                case SDL_WINDOWEVENT_FOCUS_LOST: if (foco) foco = false, chama(HGE_FOCUSLOSTFUNC); break;
            }
    }
}

SDL_HitTestResult SDLCALL borda_janela(SDL_Window *w, const SDL_Point *p, void *) {
    int lw, lh, b = borda;
    SDL_GetWindowSize(w, &lw, &lh);
    bool e = p->x < b, d = p->x > lw - b, c = p->y < b, f = p->y > lh - b;
    return c && e ? SDL_HITTEST_RESIZE_TOPLEFT : c && d ? SDL_HITTEST_RESIZE_TOPRIGHT : f && d ? SDL_HITTEST_RESIZE_BOTTOMRIGHT :
           f && e ? SDL_HITTEST_RESIZE_BOTTOMLEFT : e ? SDL_HITTEST_RESIZE_LEFT : c ? SDL_HITTEST_RESIZE_TOP : d ? SDL_HITTEST_RESIZE_RIGHT :
           f ? SDL_HITTEST_RESIZE_BOTTOM : SDL_HITTEST_NORMAL;
}

void conta_tempo() {
    Uint64 agora = SDL_GetTicks64(), dt = std::max<Uint64>(1, agora - t0);
    delta = std::min(dt / 1000.0f, 0.2f);
    tempo += delta;
    t0 = agora;
    if (agora - t_fps <= 1000) cfps++;
    else fps = cfps, cfps = 0, t_fps = agora;
}
}  // namespace

int tecla_hge(SDL_Keycode k) {
    if (k >= 'a' && k <= 'z') return k - 32;
    if (k >= '0' && k <= '9') return k;
    if (k >= SDLK_F1 && k <= SDLK_F12) return HGEK_F1 + k - SDLK_F1;
    if (k >= SDLK_KP_1 && k <= SDLK_KP_9) return HGEK_NUMPAD1 + k - SDLK_KP_1;
    switch (k) {
        case SDLK_ESCAPE: return HGEK_ESCAPE; case SDLK_BACKSPACE: return HGEK_BACKSPACE; case SDLK_TAB: return HGEK_TAB;
        case SDLK_RETURN: case SDLK_KP_ENTER: return HGEK_ENTER; case SDLK_SPACE: return HGEK_SPACE;
        case SDLK_LSHIFT: case SDLK_RSHIFT: return HGEK_SHIFT; case SDLK_LCTRL: case SDLK_RCTRL: return HGEK_CTRL;
        case SDLK_LALT: case SDLK_RALT: return HGEK_ALT; case SDLK_LGUI: return HGEK_LWIN; case SDLK_RGUI: return HGEK_RWIN;
        case SDLK_APPLICATION: return HGEK_APPS; case SDLK_PAUSE: return HGEK_PAUSE; case SDLK_CAPSLOCK: return HGEK_CAPSLOCK;
        case SDLK_NUMLOCKCLEAR: return HGEK_NUMLOCK; case SDLK_SCROLLLOCK: return HGEK_SCROLLLOCK;
        case SDLK_PAGEUP: return HGEK_PGUP; case SDLK_PAGEDOWN: return HGEK_PGDN; case SDLK_HOME: return HGEK_HOME; case SDLK_END: return HGEK_END;
        case SDLK_INSERT: return HGEK_INSERT; case SDLK_DELETE: return HGEK_DELETE;
        case SDLK_LEFT: return HGEK_LEFT; case SDLK_UP: return HGEK_UP; case SDLK_RIGHT: return HGEK_RIGHT; case SDLK_DOWN: return HGEK_DOWN;
        case SDLK_BACKQUOTE: return HGEK_GRAVE; case SDLK_MINUS: return HGEK_MINUS; case SDLK_EQUALS: return HGEK_EQUALS;
        case SDLK_BACKSLASH: return HGEK_BACKSLASH; case SDLK_LEFTBRACKET: return HGEK_LBRACKET; case SDLK_RIGHTBRACKET: return HGEK_RBRACKET;
        case SDLK_SEMICOLON: return HGEK_SEMICOLON; case SDLK_QUOTE: return HGEK_APOSTROPHE; case SDLK_COMMA: return HGEK_COMMA;
        case SDLK_PERIOD: return HGEK_PERIOD; case SDLK_SLASH: return HGEK_SLASH; case SDLK_KP_0: return HGEK_NUMPAD0;
        case SDLK_KP_MULTIPLY: return HGEK_MULTIPLY; case SDLK_KP_DIVIDE: return HGEK_DIVIDE; case SDLK_KP_PLUS: return HGEK_ADD;
        case SDLK_KP_MINUS: return HGEK_SUBTRACT; case SDLK_KP_PERIOD: return HGEK_DECIMAL;
    }
    return 0;
}

void solta_tudo() {
    limpa_fila();
    memset(apertado, 0, sizeof apertado);
    SDL_FlushEvents(SDL_KEYDOWN, SDL_MOUSEWHEEL);
    // Quem estava apertado antes da janela modal recebe a soltura.
    for (int b : {HGEK_LBUTTON, HGEK_RBUTTON, HGEK_MBUTTON}) entra(INPUT_MBUTTONUP, b, 0, 0, -1, -1);
    t0 = SDL_GetTicks64();
}

bool ajusta_tamanho() {
    int w, h;
    SDL_GetWindowSize(janela, &w, &h);
    if (w == tela.w && h == tela.h) return false;
    tela.cria(w, h, 0xff000000);
    if (alvo == &tela) corta_tudo();
    chama(HGE_GFXRESTOREFUNC);
    chama(HGE_RESIZEFUNC);
    return true;
}

void mostra_tela() {
    static std::vector<uint32_t> antes;
    static int aw, ah;
    // Quadro igual ao anterior não é mandado de novo: poupa a tela remota.
    if (aw == tela.w && ah == tela.h && antes == tela.px) return;
    SDL_Surface *s = SDL_GetWindowSurface(janela);
    if (!s) return;
    SDL_Surface *o = SDL_CreateRGBSurfaceWithFormatFrom(tela.px.data(), tela.w, tela.h, 32, tela.w * 4, SDL_PIXELFORMAT_ARGB8888);
    SDL_SetSurfaceBlendMode(o, SDL_BLENDMODE_NONE);
    SDL_BlitSurface(o, nullptr, s, nullptr);
    SDL_FreeSurface(o);
    if (SDL_UpdateWindowSurface(janela) == 0) antes = tela.px, aw = tela.w, ah = tela.h;
}

class HgeSdl : public HGE {
public:
    void Release() override {}
    bool System_Initiate() override {
        SDL_SetHint(SDL_HINT_VIDEO_X11_NET_WM_BYPASS_COMPOSITOR, "0");
        SDL_SetHint(SDL_HINT_MOUSE_FOCUS_CLICKTHROUGH, "1");
        if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_TIMER) < 0) { erro = SDL_GetError(); return false; }
        SDL_Rect r{0, 0, 1024, 768};
        SDL_GetDisplayUsableBounds(0, &r);
        int w = std::min(tela.w ? tela.w : 1024, std::max(r.w, 640)), h = std::min(tela.h ? tela.h : 768, std::max(r.h, 480));
        janela = SDL_CreateWindow(titulo.c_str(), SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED, w, h, SDL_WINDOW_BORDERLESS | SDL_WINDOW_RESIZABLE);
        if (!janela) { erro = SDL_GetError(); return false; }
        SDL_SetWindowMinimumSize(janela, std::min(1024, w), std::min(550, h));
        SDL_SetWindowHitTest(janela, borda_janela, nullptr);
        SDL_EventState(SDL_DROPFILE, SDL_ENABLE);
        SDL_StartTextInput();
        SDL_GetWindowSize(janela, &w, &h);
        tela.cria(w, h, 0xff000000);
        corta_tudo();
        // Sem placa de som, o relógio do som continua andando em silêncio.
        if (SDL_InitSubSystem(SDL_INIT_AUDIO) < 0) { SDL_setenv("SDL_AUDIODRIVER", "dummy", 1); SDL_InitSubSystem(SDL_INIT_AUDIO); }
        SDL_AudioSpec q{};
        q.freq = HZ; q.format = AUDIO_S16SYS; q.channels = 2; q.samples = 1024; q.callback = mistura;
        audio = SDL_OpenAudioDevice(nullptr, 0, &q, nullptr, 0);
        if (!audio) {
            SDL_QuitSubSystem(SDL_INIT_AUDIO);
            SDL_setenv("SDL_AUDIODRIVER", "dummy", 1);
            if (SDL_InitSubSystem(SDL_INIT_AUDIO) == 0) audio = SDL_OpenAudioDevice(nullptr, 0, &q, nullptr, 0);
        }
        if (audio) SDL_PauseAudioDevice(audio, 0);
        t0 = t_fps = SDL_GetTicks64();
        return true;
    }
    void System_Shutdown() override {
        if (audio) SDL_CloseAudioDevice(audio);
        audio = 0;
        if (janela) SDL_DestroyWindow(janela);
        janela = nullptr;
        SDL_Quit();
    }
    bool System_Start() override {
        while (!sair) {
            Uint64 ini = SDL_GetTicks64();
            passo();
            if (sair) break;
            conta_tempo();
            if (chama(HGE_FRAMEFUNC)) break;
            chama(HGE_RENDERFUNC);
            bool agitado = !fila.empty();
            limpa_fila();
            // 60 quadros enquanto a pessoa mexe, 30 parado.
            static Uint64 mexeu;
            if (agitado) mexeu = ini;
            Uint64 meta = fps_fixo > 0 ? 1000 / fps_fixo : ini - mexeu < 2000 ? 16 : 33, foi = SDL_GetTicks64() - ini;
            if (foi < meta) SDL_WaitEventTimeout(nullptr, (int) (meta - foi));
        }
        return true;
    }
    void System_DoManualMainLoop() override {
        passo();
        conta_tempo();
        chama(HGE_FRAMEFUNC);
        chama(HGE_RENDERFUNC);
        limpa_fila();
    }
    char *System_GetErrorMessage() override { return erro.data(); }
    void System_Log(const char *f, ...) override { va_list a; va_start(a, f); vfprintf(stderr, f, a); fputc('\n', stderr); va_end(a); }
    bool System_Launch(const char *u) override { return ShellExecute(nullptr, "open", u, nullptr, nullptr, 0) != nullptr; }
    void System_Snapshot(const char *) override {}
    std::vector<std::string> &System_GetDraggedFiles() override { return arrastados; }
    void System_GetDroppedFilesPosition(int *x, int *y) override { *x = solto_x; *y = solto_y; }

    void System_SetStateBool(hgeBoolState, bool) override {}
    void System_SetStateFunc(hgeFuncState s, hgeCallback f) override { if ((unsigned) s < 64) funcoes[s] = f; }
    void System_SetStateHwnd(hgeHwndState, HWND) override {}
    void System_SetStateInt(hgeIntState s, int v) override {
        if (s == HGE_SCREENWIDTH && !janela) tela.w = v;
        if (s == HGE_SCREENHEIGHT && !janela) tela.h = v;
        if (s == HGE_FPS) fps_fixo = v;
        if (s == HGE_BORDER_WIDTH) borda = v;
    }
    void System_SetStateString(hgeStringState s, const char *v) override {
        if (s == HGE_TITLE && v) { titulo = v; if (janela) SDL_SetWindowTitle(janela, v); }
    }
    bool System_GetStateBool(hgeBoolState s) override { return s == HGE_WINDOWED || s == HGE_USESOUND || s == HGE_DONTSUSPEND || s == HGE_ACCEPTFILES; }
    hgeCallback System_GetStateFunc(hgeFuncState s) override { return (unsigned) s < 64 ? funcoes[s] : nullptr; }
    HWND System_GetStateHwnd(hgeHwndState) override { return janela; }
    int System_GetStateInt(hgeIntState s) override {
        switch (s) {
            case HGE_SCREENWIDTH: return tela.w;
            case HGE_SCREENHEIGHT: return tela.h;
            case HGE_SCREENBPP: return 32;
            case HGE_SAMPLERATE: return HZ;
            case HGE_FXVOLUME: case HGE_MUSVOLUME: case HGE_STREAMVOLUME: return 100;
            case HGE_FPS: return fps_fixo;
            case HGE_POWERSTATUS: return HGEPWR_UNSUPPORTED;
            case HGE_BORDER_WIDTH: return borda;
            default: return 0;
        }
    }
    const char *System_GetStateString(hgeStringState s) override { return s == HGE_TITLE ? titulo.c_str() : ""; }

    void *Resource_Load(const char *n, DWORD *tam) override {
        FILE *f = fopen(n, "rb");
        if (!f) return nullptr;
        fseek(f, 0, SEEK_END);
        long k = ftell(f);
        rewind(f);
        char *p = (char *) calloc(1, k + 1);
        k = (long) fread(p, 1, k, f);
        fclose(f);
        if (tam) *tam = (DWORD) k;
        return p;
    }
    void Resource_Free(void *r) override { free(r); }
    bool Resource_AttachPack(const char *, const char *) override { return false; }
    void Resource_RemovePack(const char *) override {}
    void Resource_RemoveAllPacks() override {}
    char *Resource_MakePath(const char *n) override { snprintf(cam, sizeof cam, "%s", n ? n : ""); return cam; }
    char *Resource_EnumFiles(const char *) override { return nullptr; }
    char *Resource_EnumFolders(const char *) override { return nullptr; }
    void Ini_SetInt(const char *, const char *, int) override {}
    int Ini_GetInt(const char *, const char *, int d) override { return d; }
    void Ini_SetFloat(const char *, const char *, float) override {}
    float Ini_GetFloat(const char *, const char *, float d) override { return d; }
    void Ini_SetString(const char *, const char *, const char *) override {}
    char *Ini_GetString(const char *, const char *, const char *d) override { snprintf(cam, sizeof cam, "%s", d); return cam; }

    void Random_Seed(int s) override { semente = s ? s : (unsigned) SDL_GetTicks64(); }
    int Random_Int(int a, int b) override { semente = 214013 * semente + 2531011; return a + (semente ^ semente >> 15) % (b - a + 1); }
    float Random_Float(float a, float b) override { semente = 214013 * semente + 2531011; return a + (semente >> 16) * (1.0f / 65535.0f) * (b - a); }
    float Timer_GetTime() override { return tempo; }
    float Timer_GetDelta() override { return delta; }
    float Timer_GetDeltaRealtime() override { return (float) (SDL_GetTicks64() - t0) / 1000.0f; }
    int Timer_GetFPS() override { return fps; }

    // Som
    HEFFECT Effect_Load(const char *n, DWORD tam) override {
        SDL_AudioSpec s;
        Uint8 *b;
        Uint32 k;
        if (!SDL_LoadWAV_RW(tam ? SDL_RWFromConstMem(n, (int) tam) : SDL_RWFromFile(n, "rb"), 1, &s, &b, &k)) return 0;
        SDL_AudioCVT c;
        Som som;
        if (SDL_BuildAudioCVT(&c, s.format, s.channels, s.freq, AUDIO_S16SYS, 2, HZ) >= 0) {
            c.len = (int) k;
            std::vector<Uint8> m((size_t) k * std::max(1, c.len_mult));
            memcpy(m.data(), b, k);
            c.buf = m.data();
            int n2 = (int) k;
            if (c.needed) { SDL_ConvertAudio(&c); n2 = c.len_cvt; }
            som.pcm.assign((int16_t *) m.data(), (int16_t *) m.data() + n2 / 4 * 2);
        }
        SDL_FreeWAV(b);
        if (som.pcm.empty()) return 0;
        TravaSom t;
        sons[proximo] = std::move(som);
        return proximo++;
    }
    void Effect_Free(HEFFECT e) override { TravaSom t; sons.erase(e); }
    HCHANNEL Effect_Play(HEFFECT e) override { return Effect_PlayEx(e); }
    HCHANNEL Effect_PlayEx(HEFFECT e, int vol = 100, int pan = 0, float tom = 1, bool repete = false) override {
        TravaSom t;
        if (!sons.count(e)) return 0;
        for (auto i = canais.begin(); i != canais.end();) i = i->second.vivo ? std::next(i) : canais.erase(i);
        canais[proximo] = Canal{(int) e, 0, tom, vol, pan, false, repete, true};
        return proximo++;
    }
    HMUSIC Music_Load(const char *, DWORD) override { return 0; }
    void Music_Free(HMUSIC) override {}
    HCHANNEL Music_Play(HMUSIC, bool, int, int, int) override { return 0; }
    void Music_SetAmplification(HMUSIC, int) override {}
    int Music_GetAmplification(HMUSIC) override { return 0; }
    int Music_GetLength(HMUSIC) override { return 0; }
    void Music_SetPos(HMUSIC, int, int) override {}
    bool Music_GetPos(HMUSIC, int *, int *) override { return false; }
    void Music_SetInstrVolume(HMUSIC, int, int) override {}
    int Music_GetInstrVolume(HMUSIC, int) override { return 0; }
    void Music_SetChannelVolume(HMUSIC, int, int) override {}
    int Music_GetChannelVolume(HMUSIC, int) override { return 0; }
    HSTREAM Stream_Load(const char *n, DWORD t) override { return Effect_Load(n, t); }
    void Stream_Free(HSTREAM s) override { Effect_Free(s); }
    HCHANNEL Stream_Play(HSTREAM s, bool r, int v) override { return Effect_PlayEx(s, v, 0, 1, r); }
    void Channel_SetPanning(HCHANNEL c, int p) override { TravaSom t; if (auto *k = canal(c)) k->pan = p; }
    void Channel_SetVolume(HCHANNEL c, int v) override { TravaSom t; if (auto *k = canal(c)) k->vol = v; }
    void Channel_SetPitch(HCHANNEL c, float p) override { TravaSom t; if (auto *k = canal(c)) k->passo = p; }
    void Channel_Pause(HCHANNEL c) override { TravaSom t; if (auto *k = canal(c)) k->pausa = true; }
    void Channel_Resume(HCHANNEL c) override { TravaSom t; if (auto *k = canal(c)) k->pausa = false; }
    void Channel_Stop(HCHANNEL c) override { TravaSom t; canais.erase(c); }
    void Channel_PauseAll() override { TravaSom t; for (auto &c : canais) c.second.pausa = true; }
    void Channel_ResumeAll() override { TravaSom t; for (auto &c : canais) c.second.pausa = false; }
    void Channel_StopAll() override { TravaSom t; canais.clear(); }
    bool Channel_IsPlaying(HCHANNEL c) override { TravaSom t; auto *k = canal(c); return k && k->vivo; }
    float Channel_GetLength(HCHANNEL c) override {
        TravaSom t;
        auto *k = canal(c);
        return k && sons.count(k->som) ? sons[k->som].pcm.size() / 2 / (float) HZ : -1;
    }
    float Channel_GetPos(HCHANNEL c) override { TravaSom t; auto *k = canal(c); return k ? (float) (k->pos / HZ) : -1; }
    void Channel_SetPos(HCHANNEL c, float s) override { TravaSom t; if (auto *k = canal(c)) k->pos = std::max(0.f, s) * HZ; }
    void Channel_SlideTo(HCHANNEL c, float, int v, int, float) override { Channel_SetVolume(c, v); }
    bool Channel_IsSliding(HCHANNEL) override { return false; }

    // Entrada
    void Input_GetMousePos(float *x, float *y) override { *x = mx; *y = my; }
    void Input_SetMousePos(float x, float y) override { mx = x; my = y; SDL_WarpMouseInWindow(janela, (int) x, (int) y); }
    int Input_GetMouseWheel() override { return roda; }
    bool Input_IsMouseOver() override { return sobre; }
    bool Input_KeyDown(int k) override { return tabela[k & 255] & 1; }
    bool Input_KeyUp(int k) override { return tabela[k & 255] & 2; }
    bool Input_GetKeyState(int k) override {
        return apertado[k & 255];
    }
    char *Input_GetKeyName(int) override { return cam + sizeof cam - 1; }
    int Input_GetKey() override { return tecla; }
    int Input_GetChar() override { return letra; }
    bool Input_GetEvent(hgeInputEvent *e) override {
        if (fila.empty()) return false;
        *e = fila.front();
        fila.erase(fila.begin());
        return true;
    }

    // Desenho
    bool Gfx_BeginScene(HTARGET t) override {
        alvo = &tela;
        if (t) { auto i = texturas.find(t); if (i == texturas.end()) return false; alvo = &i->second; }
        corta_tudo();
        transforma = false;
        return true;
    }
    void Gfx_EndScene() override {
        if (alvo == &tela && janela) mostra_tela();
        alvo = &tela;
        corta_tudo();
    }
    void Gfx_Clear(DWORD c) override {
        for (int y = corte.y; y < corte.y + corte.h; y++) std::fill_n(&alvo->px[(size_t) y * alvo->w + corte.x], corte.w, c);
    }
    void Gfx_RenderLine(float x1, float y1, float x2, float y2, DWORD cor, float) override {
        hgeVertex a{x1, y1}, b{x2, y2};
        a = passa(a); b = passa(b);
        desenha_linha(*alvo, corte, a.x, a.y, b.x, b.y, cor);
    }
    void Gfx_RenderTriple(const hgeTriple *t) override {
        desenha_triangulo(*alvo, corte, tex(t->tex), passa(t->v[0]), passa(t->v[1]), passa(t->v[2]), t->blend);
    }
    void Gfx_RenderQuad(const hgeQuad *q, bool cheio) override {
        const hgeVertex *v = q->v;
        if (!cheio) {
            Gfx_RenderLine(v[0].x - 1, v[0].y, v[1].x, v[1].y, v->col, 0);
            for (int i = 1; i < 4; i++) Gfx_RenderLine(v[i].x, v[i].y, v[(i + 1) & 3].x, v[(i + 1) & 3].y, v->col, 0);
            return;
        }
        hgeVertex p[4] = {passa(v[0]), passa(v[1]), passa(v[2]), passa(v[3])};
        desenha_quad(*alvo, corte, tex(q->tex), p, q->blend);
    }
    hgeVertex *Gfx_StartBatch(int tipo, HTEXTURE t, int modo, int *max) override {
        lote.resize(12000);
        lote_tipo = tipo; lote_tex = t; lote_modo = modo;
        *max = 12000 / tipo;
        return lote.data();
    }
    void Gfx_FinishBatch(int n) override {
        for (int i = 0; i < n; i++) {
            const hgeVertex *v = &lote[(size_t) i * lote_tipo];
            if (lote_tipo == HGEPRIM_LINES) Gfx_RenderLine(v[0].x, v[0].y, v[1].x, v[1].y, v[0].col, 0);
            else if (lote_tipo == HGEPRIM_TRIPLES) desenha_triangulo(*alvo, corte, tex(lote_tex), passa(v[0]), passa(v[1]), passa(v[2]), lote_modo);
            else { hgeVertex p[4] = {passa(v[0]), passa(v[1]), passa(v[2]), passa(v[3])}; desenha_quad(*alvo, corte, tex(lote_tex), p, lote_modo); }
        }
    }
    void Gfx_SetClipping(int x, int y, int w, int h) override {
        if (!w) { corta_tudo(); return; }
        int x1 = std::clamp(x + w, 0, alvo->w), y1 = std::clamp(y + h, 0, alvo->h);
        x = std::clamp(x, 0, alvo->w); y = std::clamp(y, 0, alvo->h);
        corte = {x, y, std::max(0, x1 - x), std::max(0, y1 - y)};
    }
    void Gfx_GetClipping(int *x, int *y, int *w, int *h) override {
        if (x) *x = corte.x;
        if (y) *y = corte.y;
        if (w) *w = corte.w;
        if (h) *h = corte.h;
    }
    void Gfx_SetTransform(float x, float y, float dx, float dy, float rot, float eh, float ev) override {
        transforma = ev != 0;
        if (!transforma) return;
        float c = std::cos(rot), s = std::sin(rot);
        // desloca, escala, gira e volta
        mt[0] = eh * c; mt[1] = -eh * s; mt[2] = ev * s; mt[3] = ev * c;
        mt[4] = -x * mt[0] - y * mt[2] + x + dx;
        mt[5] = -x * mt[1] - y * mt[3] + y + dy;
    }
    IDirect3DDevice9 *Gfx_GetDevice() override { return nullptr; }

    HSHADER Shader_Create(const char *, DWORD) override { return 0; }
    HSHTECH Shader_GetTechnique(HSHADER, const char *) override { return 0; }
    void Shader_SetTechnique(HSHADER, HSHTECH) override {}
    int Shader_Begin(HSHADER, int) override { return 0; }
    void Shader_End(HSHADER) override {}
    void Shader_BeginPass(HSHADER, int) override {}
    void Shader_EndPass(HSHADER) override {}
    void Shader_CommitChanges(HSHADER) override {}
    HSHPARAM Shader_GetParam(HSHADER, const char *) override { return 0; }
    void Shader_SetValue(HSHADER, HSHPARAM, void *, int) override {}
    void Shader_GetValue(HSHADER, HSHPARAM, void *, int) override {}
    void Shader_SetBool(HSHADER, HSHPARAM, bool) override {}
    bool Shader_GetBool(HSHADER, HSHPARAM) override { return false; }
    void Shader_SetFloat(HSHADER, HSHPARAM, float) override {}
    float Shader_GetFloat(HSHADER, HSHPARAM) override { return 0; }
    void Shader_SetInt(HSHADER, HSHPARAM, int) override {}
    int Shader_GetInt(HSHADER, HSHPARAM) override { return 0; }
    void Shader_SetTexture(HSHADER, HSHPARAM, HTEXTURE) override {}
    HTEXTURE Shader_GetTexture(HSHADER, HSHPARAM) override { return 0; }
    void Shader_SetVector(HSHADER, HSHPARAM, float, float, float, float) override {}
    void Shader_GetVector(HSHADER, HSHPARAM, float *, float *, float *, float *) override {}

    HTARGET Target_Create(int w, int h, bool) override { return Texture_Create(w, h); }
    void Target_Free(HTARGET t) override { Texture_Free(t); }
    HTEXTURE Target_GetTexture(HTARGET t) override { return t; }
    HSURFACE Target_GetSurface(HTARGET t) override { return t; }
    void Surface_Free(HSURFACE) override {}
    DWORD *Surface_Lock(HSURFACE s, bool r, int x, int y, int w, int h) override { return Texture_Lock(s, r, x, y, w, h); }
    void Surface_Unlock(HSURFACE) override {}

    HTEXTURE Texture_Create(int w, int h) override {
        if (w < 1 || h < 1 || w > 16384 || h > 16384) return 0;
        texturas[proximo].cria(w, h);
        return proximo++;
    }
    HTEXTURE Texture_Load(const char *n, DWORD tam, bool) override {
        int w, h, c;
        unsigned char *p = tam ? stbi_load_from_memory((const unsigned char *) n, (int) tam, &w, &h, &c, 4) : stbi_load(n, &w, &h, &c, 4);
        if (!p) { erro = std::string("Texture_Load: ") + stbi_failure_reason(); return 0; }
        Imagem &m = texturas[proximo];
        m.cria(w, h);
        for (size_t i = 0; i < m.px.size(); i++) m.px[i] = (uint32_t) p[i * 4 + 3] << 24 | p[i * 4] << 16 | p[i * 4 + 1] << 8 | p[i * 4 + 2];
        stbi_image_free(p);
        return proximo++;
    }
    void Texture_Free(HTEXTURE t) override {
        auto i = texturas.find(t);
        if (i == texturas.end()) return;
        if (alvo == &i->second) alvo = &tela, corta_tudo();
        texturas.erase(i);
    }
    int Texture_GetWidth(HTEXTURE t, bool) override { auto *i = tex(t); return i ? i->w : 0; }
    int Texture_GetHeight(HTEXTURE t, bool) override { auto *i = tex(t); return i ? i->h : 0; }
    DWORD *Texture_Lock(HTEXTURE t, bool leitura, int x, int y, int w, int h) override {
        auto i = texturas.find(t);
        if (i == texturas.end()) return nullptr;
        Imagem &m = i->second;
        if (!w || !h) return m.px.data();
        if (x < 0 || y < 0 || w < 0 || h < 0 || x + w > m.w || y + h > m.h) return nullptr;
        return m.px.data() + (size_t) y * m.w + x;
    }
    void Texture_Unlock(HTEXTURE) override {}

private:
    char cam[MAX_PATH]{};
    void passo() {
        SDL_Event e;
        // Um toque rápido (ou a tela remota) aperta e solta no mesmo quadro: o soltar
        // espera o próximo, senão o clique ou o atalho some.
        bool apertou = false;
        SDL_PumpEvents();
        while (SDL_PeepEvents(&e, 1, SDL_PEEKEVENT, SDL_FIRSTEVENT, SDL_LASTEVENT) > 0) {
            if (apertou && (e.type == SDL_KEYUP || e.type == SDL_MOUSEBUTTONUP)) break;
            apertou |= e.type == SDL_KEYDOWN || e.type == SDL_MOUSEBUTTONDOWN;
            if (!SDL_PollEvent(&e)) break;
            trata(e);
        }
    }
};

HGE *hgeCreate(int) { static HgeSdl h; return &h; }
