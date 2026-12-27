// O comportamento das funções do Windows que o WapMap chama.
#include <windows.h>
#include "tela.h"
#include "paginas.h"
#include "WapMap/version.h"
#include <chrono>
#include <condition_variable>
#include <dirent.h>
#include <filesystem>
#include <fnmatch.h>
#include <fstream>
#include <mutex>
#include <spawn.h>
#include <sys/wait.h>
#include <thread>
#include <SFML/Graphics/Image.hpp>
#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "stb_image_write.h"
namespace fs = std::filesystem;
extern char **environ;

// ---------- arquivos
static fs::path dados;

static fs::path pasta_dados() {
    if (const char *d = getenv("WAPMAP_DADOS")) return d;
    if (const char *x = getenv("XDG_DATA_HOME"); x && *x) return fs::path(x) / "wapmap";
    const char *h = getenv("HOME");
    return fs::path(h && *h ? h : "/tmp") / ".local/share/wapmap";
}
static fs::path recursos() {
    if (const char *r = getenv("WAPMAP_RECURSOS")) return r;
    std::error_code ec;
    return fs::read_symlink("/proc/self/exe", ec).parent_path() / "recursos";
}

bool PreparaDados() {
    std::error_code ec;
    dados = fs::absolute(pasta_dados(), ec);
    fs::path de = recursos(), marca = dados / ".versao";
    fs::create_directories(dados, ec);
    std::string tem;
    std::getline(std::ifstream(marca), tem);
    std::string quer = WA_VERSTRING;
    if (tem != quer || !fs::exists(dados / "data.sfs")) {
        // Só os arquivos do programa são trocados; configurações e pincéis do usuário ficam.
        fs::copy(de, dados, fs::copy_options::recursive | fs::copy_options::overwrite_existing, ec);
        if (ec || !fs::exists(dados / "data.sfs")) {
            fprintf(stderr, "WapMap: nao consegui copiar os recursos de %s para %s: %s\n", de.c_str(), dados.c_str(), ec.message().c_str());
            return false;
        }
        std::ofstream(marca) << quer << '\n';
    }
    return chdir(dados.c_str()) == 0;
}

DWORD GetModuleFileName(HMODULE, char *para, DWORD tam) { return (DWORD) snprintf(para, tam, "%s/%s", dados.c_str(), EXENAME); }

std::string AcharArquivo(const std::string &c) {
    std::error_code ec;
    if (fs::exists(c, ec)) return c;
    fs::path p(c);
    for (auto &e : fs::directory_iterator(p.parent_path(), ec))
        if (!strcasecmp(e.path().filename().c_str(), p.filename().c_str())) return e.path().string();
    return c;
}

static FILETIME hora(time_t t, long ns = 0) {
    ULONGLONG v = ((ULONGLONG) t + 11644473600ULL) * 10000000ULL + ns / 100;
    return {(DWORD) v, (DWORD) (v >> 32)};
}
struct Busca { DIR *d; std::string pasta, mascara; };

static bool preenche(const std::string &c, WIN32_FIND_DATA *f) {
    struct stat s;
    if (stat(c.c_str(), &s)) return false;
    f->dwFileAttributes = S_ISDIR(s.st_mode) ? FILE_ATTRIBUTE_DIRECTORY : FILE_ATTRIBUTE_NORMAL;
    f->ftLastWriteTime = f->ftCreationTime = hora(s.st_mtim.tv_sec, s.st_mtim.tv_nsec);
    f->ftLastAccessTime = hora(s.st_atim.tv_sec, s.st_atim.tv_nsec);
    f->nFileSizeLow = (DWORD) s.st_size;
    f->nFileSizeHigh = (DWORD) ((ULONGLONG) s.st_size >> 32);
    return true;
}
BOOL FindNextFile(HANDLE h, WIN32_FIND_DATA *f) {
    auto *b = (Busca *) h;
    while (dirent *e = readdir(b->d)) {
        if (fnmatch(b->mascara.c_str(), e->d_name, FNM_CASEFOLD)) continue;
        if (!preenche(b->pasta + "/" + e->d_name, f)) continue;
        snprintf(f->cFileName, MAX_PATH, "%s", e->d_name);
        return TRUE;
    }
    return FALSE;
}
HANDLE FindFirstFile(const char *m, WIN32_FIND_DATA *f) {
    std::string s = m;
    for (char &c : s) if (c == '\\') c = '/';
    size_t p = s.rfind('/');
    std::string pasta = p == std::string::npos ? "." : p ? s.substr(0, p) : "/", masc = p == std::string::npos ? s : s.substr(p + 1);
    if (masc == "*.*") masc = "*";
    DIR *d = opendir(pasta.c_str());
    if (!d) return INVALID_HANDLE_VALUE;
    auto *b = new Busca{d, pasta, masc};
    if (FindNextFile(b, f)) return b;
    FindClose(b);
    return INVALID_HANDLE_VALUE;
}
BOOL FindClose(HANDLE h) {
    if (!h || h == INVALID_HANDLE_VALUE) return FALSE;
    closedir(((Busca *) h)->d);
    delete (Busca *) h;
    return TRUE;
}
DWORD GetFileAttributes(const char *a) { WIN32_FIND_DATA f; return preenche(a, &f) ? f.dwFileAttributes : INVALID_FILE_ATTRIBUTES; }
BOOL GetFileAttributesEx(const char *a, int, void *d) {
    WIN32_FIND_DATA f;
    if (!preenche(a, &f)) return FALSE;
    *(WIN32_FILE_ATTRIBUTE_DATA *) d = {f.dwFileAttributes, f.ftCreationTime, f.ftLastAccessTime, f.ftLastWriteTime, f.nFileSizeHigh, f.nFileSizeLow};
    return TRUE;
}
LONG CompareFileTime(const FILETIME *a, const FILETIME *b) {
    auto v = [](const FILETIME *t) { return (ULONGLONG) t->dwHighDateTime << 32 | t->dwLowDateTime; };
    return v(a) < v(b) ? -1 : v(a) > v(b);
}
BOOL CreateDirectory(const char *d, void *) { return mkdir(d, 0755) == 0; }
BOOL CopyFile(const char *de, const char *para, BOOL nao) {
    std::error_code ec;
    return fs::copy_file(de, para, nao ? fs::copy_options::none : fs::copy_options::overwrite_existing, ec);
}
BOOL DeleteFile(const char *a) { return unlink(a) == 0; }

// A versão fica no recurso VS_VERSION_INFO; a assinatura 0xFEEF04BD marca o bloco.
bool VersaoDoExe(const char *exe, int v[3]) {
    std::ifstream f(exe, std::ios::binary);
    std::string s((std::istreambuf_iterator<char>(f)), {});
    size_t p = s.find(std::string("\xbd\x04\xef\xfe\0\0\1\0", 8));
    if (p == std::string::npos || p + 16 > s.size()) return false;
    uint32_t ms, ls;
    memcpy(&ms, &s[p + 8], 4);
    memcpy(&ls, &s[p + 12], 4);
    v[0] = HIWORD(ms); v[1] = LOWORD(ms); v[2] = HIWORD(ls);
    return true;
}

// ---------- tempo e linhas de execução
void Sleep(DWORD ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }
DWORD GetTickCount() { return (DWORD) SDL_GetTicks64(); }
void GetLocalTime(SYSTEMTIME *t) {
    timespec s;
    clock_gettime(CLOCK_REALTIME, &s);
    tm l;
    localtime_r(&s.tv_sec, &l);
    *t = {(WORD) (l.tm_year + 1900), (WORD) (l.tm_mon + 1), (WORD) l.tm_wday, (WORD) l.tm_mday, (WORD) l.tm_hour, (WORD) l.tm_min, (WORD) l.tm_sec, (WORD) (s.tv_nsec / 1000000)};
}
uintptr_t _beginthread(void (*f)(void *), unsigned, void *d) {
    std::thread(f, d).detach();
    return 1;
}
#define TRAVA(c) ((std::recursive_mutex *) (c)->dentro)
void InitializeCriticalSection(CRITICAL_SECTION *c) { c->dentro = new std::recursive_mutex; }
void DeleteCriticalSection(CRITICAL_SECTION *c) { delete TRAVA(c); c->dentro = nullptr; }
void EnterCriticalSection(CRITICAL_SECTION *c) { TRAVA(c)->lock(); }
void LeaveCriticalSection(CRITICAL_SECTION *c) { TRAVA(c)->unlock(); }
BOOL TryEnterCriticalSection(CRITICAL_SECTION *c) { return TRAVA(c)->try_lock(); }

// ---------- texto
int wsprintfW(wchar_t *para, const wchar_t *f, ...) {
    wchar_t t[1024];
    va_list a;
    va_start(a, f);
    int n = vswprintf(t, 1024, f, a);
    va_end(a);
    wcscpy(para, n < 0 ? L"" : t);
    return n;
}
static int linha_pagina(UINT p) { return p == 1250 ? 0 : p == 1251 ? 1 : 2; }
int WideCharToMultiByte(UINT pag, DWORD, const wchar_t *de, int n, char *para, int cabe, const char *, BOOL *) {
    if (n < 0) n = (int) wcslen(de) + 1;
    if (!cabe) return n;
    const unsigned short *t = PAGINAS[linha_pagina(pag)];
    n = std::min(n, cabe);
    for (int i = 0; i < n; i++) {
        unsigned c = (unsigned) de[i];
        char r = '?';
        if (c < 128) r = (char) c;
        else {
            bool achou = false;
            for (int k = 0; k < 128 && !achou; k++) if (t[k] == c) r = (char) (k + 128), achou = true;
            // O Windows passa os códigos 80-FF sem dono como vieram (o editor usa para as letras extras da fonte).
            if (!achou && c < 256) r = (char) c;
        }
        para[i] = r;
    }
    return n;
}
int MultiByteToWideChar(UINT, DWORD, const char *de, int n, wchar_t *para, int cabe) {
    if (n < 0) n = (int) strlen(de) + 1;
    n = std::min(n, cabe);
    for (int i = 0; i < n; i++) para[i] = (unsigned char) de[i];
    return n;
}
std::string utf8_para_pagina(const std::string &s, int pagina) {
    std::string r;
    const unsigned short *t = PAGINAS[linha_pagina(pagina)];
    for (size_t i = 0; i < s.size();) {
        unsigned char c = s[i];
        int n = c < 0x80 ? 1 : c >= 0xf0 ? 4 : c >= 0xe0 ? 3 : c >= 0xc0 ? 2 : 0;
        if (!n || i + n > s.size()) { r += (char) c; i++; continue; }
        unsigned u = n == 1 ? c : c & (0xff >> (n + 1));
        for (int k = 1; k < n; k++) u = u << 6 | (s[i + k] & 63);
        i += n;
        if (u < 128) { r += (char) u; continue; }
        char o = '?';
        for (int k = 0; k < 128; k++) if (t[k] == u) o = (char) (k + 128);
        r += o;
    }
    return r;
}

// ---------- janela, mouse e área de transferência
int GetSystemMetrics(int n) {
    SDL_DisplayMode m{};
    if (!SDL_WasInit(SDL_INIT_VIDEO)) SDL_InitSubSystem(SDL_INIT_VIDEO);
    if (SDL_GetDesktopDisplayMode(0, &m)) return n == SM_CXSCREEN ? 1024 : 768;
    return n == SM_CXSCREEN ? m.w : m.h;
}
HWND GetDesktopWindow() { return nullptr; }
BOOL GetWindowRect(HWND h, RECT *r) {
    if (!h) { *r = {0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)}; return TRUE; }
    int x, y, w, a;
    SDL_GetWindowPosition(janela, &x, &y);
    SDL_GetWindowSize(janela, &w, &a);
    *r = {x, y, x + w, y + a};
    return TRUE;
}
BOOL GetClientRect(HWND h, RECT *r) { GetWindowRect(h, r); *r = {0, 0, r->right - r->left, r->bottom - r->top}; return TRUE; }
BOOL GetCursorPos(POINT *p) { SDL_GetGlobalMouseState(&p->x, &p->y); return TRUE; }
BOOL ShowWindow(HWND, int c) {
    if (c == SW_MINIMIZE) SDL_MinimizeWindow(janela);
    else if (c == SW_MAXIMIZE) SDL_MaximizeWindow(janela);
    else SDL_RestoreWindow(janela);
    return TRUE;
}
BOOL IsZoomed(HWND) { return (SDL_GetWindowFlags(janela) & SDL_WINDOW_MAXIMIZED) != 0; }
BOOL IsIconic(HWND) { return (SDL_GetWindowFlags(janela) & SDL_WINDOW_MINIMIZED) != 0; }
BOOL SetWindowText(HWND, const char *t) { SDL_SetWindowTitle(janela, t); return TRUE; }
void GetWorkArea(RECT *r) {
    SDL_Rect b{0, 0, 1024, 768};
    SDL_GetDisplayUsableBounds(std::max(0, SDL_GetWindowDisplayIndex(janela)), &b);
    *r = {b.x, b.y, b.x + b.w, b.y + b.h};
}
BOOL SetWindowPos(HWND, HWND, int x, int y, int w, int h, UINT como) {
    if (!(como & SWP_NOSIZE)) SDL_SetWindowSize(janela, w, h);
    SDL_SetWindowPosition(janela, x, y);
    ajusta_tamanho();
    return TRUE;
}
HANDLE GetClipboardData(UINT) {
    static std::string s;
    char *t = SDL_GetClipboardText();
    s = utf8_para_pagina(t ? t : "");
    SDL_free(t);
    return s.empty() ? nullptr : s.data();
}
HANDLE SetClipboardData(UINT, HANDLE h) {
    std::string r;
    for (const unsigned char *p = (const unsigned char *) h; p && *p; p++) {
        unsigned u = *p < 128 ? *p : PAGINAS[2][*p - 128];
        if (u < 0x80) r += (char) u;
        else if (u < 0x800) { r += (char) (0xc0 | u >> 6); r += (char) (0x80 | (u & 63)); }
        else { r += (char) (0xe0 | u >> 12); r += (char) (0x80 | (u >> 6 & 63)); r += (char) (0x80 | (u & 63)); }
    }
    SDL_SetClipboardText(r.c_str());
    free(h);
    return h;
}

// Um .cur do Windows: cabeçalho, imagem de baixo para cima e a máscara de 1 bit.
static SDL_Cursor *le_cur(const fs::path &arq) {
    std::ifstream f(arq, std::ios::binary);
    std::vector<unsigned char> b((std::istreambuf_iterator<char>(f)), {});
    auto u16 = [&](size_t p) { return p + 2 <= b.size() ? b[p] | b[p + 1] << 8 : 0; };
    auto u32 = [&](size_t p) { return (uint32_t) u16(p) | (uint32_t) u16(p + 2) << 16; };
    size_t o = u32(18);
    int w = (int) u32(o + 4), h = (int) u32(o + 8) / 2, bpp = u16(o + 14), nc = (int) u32(o + 32);
    if (w < 1 || h < 1 || w > 256 || h > 256 || bpp > 32) return nullptr;
    if (!nc && bpp <= 8) nc = 1 << bpp;
    size_t pal = o + u32(o), xo = pal + nc * 4, lx = (size_t) (w * bpp + 31) / 32 * 4, an = xo + lx * h, la = (size_t) (w + 31) / 32 * 4;
    if (an + la * h > b.size()) return nullptr;
    std::vector<uint32_t> px((size_t) w * h);
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        size_t l = xo + (size_t) (h - 1 - y) * lx;
        uint32_t c;
        if (bpp <= 8) c = u32(pal + 4 * (b[l + x * bpp / 8] >> (8 - bpp - x * bpp % 8) & ((1 << bpp) - 1))) | 0xff000000;
        else if (bpp == 32) c = u32(l + x * 4);
        else c = 0xff000000 | b[l + x * 3] | b[l + x * 3 + 1] << 8 | b[l + x * 3 + 2] << 16;
        if (bpp < 32 && b[an + (size_t) (h - 1 - y) * la + x / 8] >> (7 - x % 8) & 1) c = 0;
        px[(size_t) y * w + x] = c;
    }
    SDL_Surface *s = SDL_CreateRGBSurfaceWithFormatFrom(px.data(), w, h, 32, w * 4, SDL_PIXELFORMAT_ARGB8888);
    SDL_Cursor *c = SDL_CreateColorCursor(s, u16(10), u16(12));
    SDL_FreeSurface(s);
    return c;
}
HCURSOR LoadCursor(HINSTANCE, const char *n) {
    if (n == IDC_IBEAM) return SDL_CreateSystemCursor(SDL_SYSTEM_CURSOR_IBEAM);
    if (n == IDC_SIZEALL) return SDL_CreateSystemCursor(SDL_SYSTEM_CURSOR_SIZEALL);
    if (n != IDC_ARROW) if (auto *c = le_cur(recursos() / "cursores" / (std::to_string((uintptr_t) n) + ".cur"))) return c;
    return SDL_CreateSystemCursor(SDL_SYSTEM_CURSOR_ARROW);
}
HCURSOR SetCursor(HCURSOR c) {
    static HCURSOR atual;
    if (c != atual) SDL_SetCursor((SDL_Cursor *) c), atual = c;
    return c;
}

// ---------- abrir programas: pasta e endereço no sistema; .exe do jogo no Wine, se houver
static bool roda(std::vector<std::string> a, const char *dir) {
    std::vector<char *> v;
    for (auto &s : a) v.push_back(s.data());
    v.push_back(nullptr);
    pid_t p = fork();
    if (p < 0) return false;
    if (!p) {
        setsid();
        if (fork()) _exit(0);
        if (dir && *dir && chdir(dir)) _exit(1);
        execvp(v[0], v.data());
        _exit(127);
    }
    waitpid(p, nullptr, 0);
    return true;
}
static bool existe(const char *prog) {
    std::string p = getenv("PATH") ? getenv("PATH") : "";
    for (size_t i = 0; i <= p.size();) {
        size_t f = std::min(p.find(':', i), p.size());
        if (!access((p.substr(i, f - i) + "/" + prog).c_str(), X_OK)) return true;
        i = f + 1;
    }
    return false;
}
HINSTANCE ShellExecute(HWND, const char *, const char *arq, const char *par, const char *dir, int) {
    std::string a = arq;
    if (a.size() > 4 && !strcasecmp(a.c_str() + a.size() - 4, ".exe")) {
        if (!existe("wine")) {
            MessageBox(nullptr, "The game is a Windows program and needs Wine (or Winlator) to run. The map was saved; open it from the game.", "WapMap", MB_OK | MB_ICONINFORMATION);
            return nullptr;
        }
        std::vector<std::string> v{"wine", a};
        std::string t;
        bool aspas = false;
        for (const char *p = par ? par : ""; *p; p++) {
            if (*p == '"') aspas = !aspas;
            else if (*p == ' ' && !aspas) { if (!t.empty()) v.push_back(t), t.clear(); }
            else t += *p;
        }
        if (!t.empty()) v.push_back(t);
        return roda(v, dir) ? (HINSTANCE) 42 : nullptr;
    }
    if (!existe("xdg-open")) {
        MessageBox(nullptr, a.c_str(), "WapMap", MB_OK | MB_ICONINFORMATION);
        return nullptr;
    }
    return roda({"xdg-open", a}, dir) ? (HINSTANCE) 42 : nullptr;
}

// ---------- gravar imagem
bool sf::Image::saveToFile(const std::string &a) const {
    std::string e = fs::path(a).extension().string();
    if (!w || !h) return false;
    if (!strcasecmp(e.c_str(), ".bmp")) return stbi_write_bmp(a.c_str(), w, h, 4, pontos.data());
    if (!strcasecmp(e.c_str(), ".tga")) return stbi_write_tga(a.c_str(), w, h, 4, pontos.data());
    if (!strcasecmp(e.c_str(), ".jpg") || !strcasecmp(e.c_str(), ".jpeg")) return stbi_write_jpg(a.c_str(), w, h, 4, pontos.data(), 90);
    return stbi_write_png(a.c_str(), w, h, 4, pontos.data(), w * 4);
}
