// Um joguinho de Windows feito só para os testes: Direct3D 11 (ou OpenGL, com -opengl), mouse, jogo salvo
// e registro, no mesmo formato de pastas de um jogo em Unreal. Não tem nada de jogo nenhum de verdade.
#define COBJMACROS
#include <windows.h>
#include <windowsx.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <GL/gl.h>
#include <shlobj.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>

typedef struct { float x, y, r, g, b; } Ponto;
#define MAX_PONTOS 6000

static ID3D11Device *placa;
static ID3D11DeviceContext *ctx;
static IDXGISwapChain *troca;
static ID3D11RenderTargetView *alvo;
static ID3D11Buffer *pontos, *medida;
static Ponto v[MAX_PONTOS];
static int nv, larg = 1280, alt = 720;
static int moedas, barra = 50, cor, rato_x = -100, rato_y = -100, na_barra, fim;
static wchar_t pasta[MAX_PATH];
static FILE *registro;

static void dizer(const char *f, ...) {
    va_list a;
    va_start(a, f);
    if (registro) { vfprintf(registro, f, a); fputc('\n', registro); fflush(registro); }
    va_end(a);
}

static void pastas(void) {
    wchar_t base[MAX_PATH], t[MAX_PATH];
    const wchar_t *partes[] = {L"Joguinho", L"Joguinho\\Saved", L"Joguinho\\Saved\\SaveGames", L"Joguinho\\Saved\\Logs"};
    SHGetFolderPathW(NULL, CSIDL_LOCAL_APPDATA, NULL, 0, base);
    for (int i = 0; i < 4; i++) { swprintf(t, MAX_PATH, L"%ls\\%ls", base, partes[i]); CreateDirectoryW(t, NULL); }
    swprintf(pasta, MAX_PATH, L"%ls\\Joguinho\\Saved", base);
    swprintf(t, MAX_PATH, L"%ls\\Logs\\Joguinho.log", pasta);
    registro = _wfopen(t, L"a");
}

static void salvar(void) {
    wchar_t t[MAX_PATH];
    swprintf(t, MAX_PATH, L"%ls\\SaveGames\\jogo.sav", pasta);
    FILE *f = _wfopen(t, L"w");
    if (f) { fprintf(f, "moedas=%d\nbarra=%d\n", moedas, barra); fclose(f); }
}

static void carregar(void) {
    wchar_t t[MAX_PATH];
    swprintf(t, MAX_PATH, L"%ls\\SaveGames\\jogo.sav", pasta);
    FILE *f = _wfopen(t, L"r");
    if (f) { if (fscanf(f, "moedas=%d\nbarra=%d", &moedas, &barra) != 2) moedas = 0; fclose(f); }
}

// ── desenho ────────────────────────────────────────────────────────────────

static void ret(float x, float y, float w, float h, float r, float g, float b) {
    if (nv + 6 > MAX_PONTOS) return;
    const float c[6][2] = {{x, y}, {x + w, y}, {x, y + h}, {x, y + h}, {x + w, y}, {x + w, y + h}};
    for (int i = 0; i < 6; i++) v[nv++] = (Ponto){c[i][0], c[i][1], r, g, b};
}

static void numero(int n, float x, float y, float s) {
    static const unsigned char seg[10] = {0x3f, 0x06, 0x5b, 0x4f, 0x66, 0x6d, 0x7d, 0x07, 0x7f, 0x6f};
    char t[12];
    snprintf(t, sizeof t, "%d", n);
    for (char *p = t; *p; p++, x += s * 1.5f) {
        int m = seg[*p - '0'];
        float e = s * 0.2f;
        if (m & 1) ret(x, y, s, e, 1, 1, 1);
        if (m & 2) ret(x + s - e, y, e, s, 1, 1, 1);
        if (m & 4) ret(x + s - e, y + s, e, s, 1, 1, 1);
        if (m & 8) ret(x, y + 2 * s - e, s, e, 1, 1, 1);
        if (m & 16) ret(x, y + s, e, s, 1, 1, 1);
        if (m & 32) ret(x, y, e, s, 1, 1, 1);
        if (m & 64) ret(x, y + s - e / 2, s, e, 1, 1, 1);
    }
}

static const char *PROGRAMA =
    "cbuffer c : register(b0) { float4 t; };\n"
    "struct S { float4 p : SV_Position; float3 c : COLOR; };\n"
    "S vs(float2 p : POSITION, float3 c : COLOR) { S s; s.p = float4(p.x / t.x * 2 - 1, 1 - p.y / t.y * 2, 0, 1); s.c = c; return s; }\n"
    "float4 ps(S s) : SV_Target { return float4(s.c, 1); }\n";

static ID3DBlob *compilar(const char *nome, const char *alvo_) {
    ID3DBlob *b = NULL, *e = NULL;
    HRESULT r = D3DCompile(PROGRAMA, strlen(PROGRAMA), "joguinho", NULL, NULL, nome, alvo_, 0, 0, &b, &e);
    if (FAILED(r)) dizer("ERRO shader %s 0x%08lx %s", nome, r, e ? (char *) ID3D10Blob_GetBufferPointer(e) : "");
    return b;
}

static int abrir_placa(HWND j) {
    DXGI_SWAP_CHAIN_DESC d = {0};
    d.BufferDesc.Width = larg;
    d.BufferDesc.Height = alt;
    d.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    d.SampleDesc.Count = 1;
    d.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    d.BufferCount = 2;
    d.OutputWindow = j;
    d.Windowed = TRUE;
    d.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
    const D3D_FEATURE_LEVEL quero[] = {D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_0};
    D3D_FEATURE_LEVEL veio = 0;
    HRESULT r = D3D11CreateDeviceAndSwapChain(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0, quero, 2, D3D11_SDK_VERSION, &d, &troca, &placa, &veio, &ctx);
    if (FAILED(r)) { dizer("ERRO placa 0x%08lx", r); return 0; }
    IDXGIDevice *dx; IDXGIAdapter *ad; DXGI_ADAPTER_DESC desc;
    if (SUCCEEDED(ID3D11Device_QueryInterface(placa, &IID_IDXGIDevice, (void **) &dx)) && SUCCEEDED(IDXGIDevice_GetAdapter(dx, &ad))
        && SUCCEEDED(IDXGIAdapter_GetDesc(ad, &desc))) dizer("placa %ls, nivel 0x%x, memoria %lu MB", desc.Description, veio, (unsigned long) (desc.DedicatedVideoMemory >> 20));

    ID3D11Texture2D *fundo;
    IDXGISwapChain_GetBuffer(troca, 0, &IID_ID3D11Texture2D, (void **) &fundo);
    ID3D11Device_CreateRenderTargetView(placa, (ID3D11Resource *) fundo, NULL, &alvo);
    ID3DBlob *bv = compilar("vs", "vs_4_0"), *bp = compilar("ps", "ps_4_0");
    if (!bv || !bp) return 0;
    ID3D11VertexShader *vs; ID3D11PixelShader *ps; ID3D11InputLayout *forma; ID3D11RasterizerState *rs;
    ID3D11Device_CreateVertexShader(placa, ID3D10Blob_GetBufferPointer(bv), ID3D10Blob_GetBufferSize(bv), NULL, &vs);
    ID3D11Device_CreatePixelShader(placa, ID3D10Blob_GetBufferPointer(bp), ID3D10Blob_GetBufferSize(bp), NULL, &ps);
    const D3D11_INPUT_ELEMENT_DESC e[] = {
        {"POSITION", 0, DXGI_FORMAT_R32G32_FLOAT, 0, 0, D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"COLOR", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 8, D3D11_INPUT_PER_VERTEX_DATA, 0}};
    ID3D11Device_CreateInputLayout(placa, e, 2, ID3D10Blob_GetBufferPointer(bv), ID3D10Blob_GetBufferSize(bv), &forma);
    D3D11_BUFFER_DESC b = {sizeof v, D3D11_USAGE_DYNAMIC, D3D11_BIND_VERTEX_BUFFER, D3D11_CPU_ACCESS_WRITE, 0, 0};
    ID3D11Device_CreateBuffer(placa, &b, NULL, &pontos);
    float tela[4] = {(float) larg, (float) alt, 0, 0};
    D3D11_BUFFER_DESC c = {sizeof tela, D3D11_USAGE_DEFAULT, D3D11_BIND_CONSTANT_BUFFER, 0, 0, 0};
    D3D11_SUBRESOURCE_DATA dados = {tela, 0, 0};
    ID3D11Device_CreateBuffer(placa, &c, &dados, &medida);
    D3D11_RASTERIZER_DESC rd = {.FillMode = D3D11_FILL_SOLID, .CullMode = D3D11_CULL_NONE, .DepthClipEnable = TRUE};
    ID3D11Device_CreateRasterizerState(placa, &rd, &rs);

    UINT passo = sizeof(Ponto), zero = 0;
    D3D11_VIEWPORT vp = {0, 0, (float) larg, (float) alt, 0, 1};
    ID3D11DeviceContext_IASetInputLayout(ctx, forma);
    ID3D11DeviceContext_IASetPrimitiveTopology(ctx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    ID3D11DeviceContext_IASetVertexBuffers(ctx, 0, 1, &pontos, &passo, &zero);
    ID3D11DeviceContext_VSSetShader(ctx, vs, NULL, 0);
    ID3D11DeviceContext_VSSetConstantBuffers(ctx, 0, 1, &medida);
    ID3D11DeviceContext_PSSetShader(ctx, ps, NULL, 0);
    ID3D11DeviceContext_RSSetState(ctx, rs);
    ID3D11DeviceContext_RSSetViewports(ctx, 1, &vp);
    return 1;
}

// O OpenGL entra por LoadLibrary: o jogo continua sendo, para quem olha de fora, um jogo de Direct3D 11.
static HDC tela_gl;
#define GL_USA(f) static __typeof__(f) *p_##f
GL_USA(glEnable); GL_USA(glScissor); GL_USA(glClearColor); GL_USA(glClear); GL_USA(glGetString); GL_USA(glViewport); GL_USA(glGetError);
GL_USA(wglCreateContext); GL_USA(wglMakeCurrent);

static int abrir_opengl(HWND j) {
    HMODULE gl = LoadLibraryW(L"opengl32.dll");
    #define PEGAR(f) if (!(p_##f = (__typeof__(p_##f)) (void *) GetProcAddress(gl, #f))) { dizer("ERRO sem " #f); return 0; }
    PEGAR(glEnable) PEGAR(glScissor) PEGAR(glClearColor) PEGAR(glClear) PEGAR(glGetString) PEGAR(glViewport) PEGAR(glGetError)
    PEGAR(wglCreateContext) PEGAR(wglMakeCurrent)
    tela_gl = GetDC(j);
    PIXELFORMATDESCRIPTOR f = {.nSize = sizeof f, .nVersion = 1, .dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER, .iPixelType = PFD_TYPE_RGBA, .cColorBits = 32};
    if (!SetPixelFormat(tela_gl, ChoosePixelFormat(tela_gl, &f), &f)) { dizer("ERRO formato %lu", GetLastError()); return 0; }
    HGLRC c = p_wglCreateContext(tela_gl);
    if (!c || !p_wglMakeCurrent(tela_gl, c)) { dizer("ERRO contexto %lu", GetLastError()); return 0; }
    dizer("placa %s, OpenGL %s", p_glGetString(GL_RENDERER), p_glGetString(GL_VERSION));
    p_glViewport(0, 0, larg, alt);
    p_glEnable(GL_SCISSOR_TEST);
    return 1;
}

static void quadro_opengl(const float *fundo) {
    p_glScissor(0, 0, larg, alt);
    p_glClearColor(fundo[0], fundo[1], fundo[2], 1);
    p_glClear(GL_COLOR_BUFFER_BIT);
    for (int i = 0; i < nv; i += 6) {  // cada retângulo: o primeiro ponto e o último são os cantos
        const Ponto *a = &v[i], *b = &v[i + 5];
        p_glScissor((int) a->x, alt - (int) b->y, (int) (b->x - a->x), (int) (b->y - a->y));
        p_glClearColor(a->r, a->g, a->b, 1);
        p_glClear(GL_COLOR_BUFFER_BIT);
    }
    SwapBuffers(tela_gl);
}

static void quadro(int n) {
    float e = alt / 720.0f, mx = larg / 2.0f, my = alt / 2.0f;
    nv = 0;
    ret(mx - 80 * e, my - 80 * e, 160 * e, 160 * e, 1, 0.8f, 0.1f);          // a moeda
    ret(larg - 80 * e, 0, 80 * e, 80 * e, 0.8f, 0.1f, 0.1f);                 // sair
    ret(200 * e, 640 * e, larg - 400 * e, 40 * e, 0.3f, 0.3f, 0.35f);        // a barra
    ret(200 * e, 640 * e, (larg - 400 * e) * barra / 100, 40 * e, 0.2f, 0.7f, 0.9f);
    ret((float) (n * 4 % larg), 110 * e, 24 * e, 24 * e, 0.4f, 1, 0.4f);     // anda: a tela está viva
    numero(moedas, 40 * e, 30 * e, 28 * e);
    ret(rato_x - 3 * e, rato_y - 12 * e, 6 * e, 24 * e, 1, 1, 1);
    ret(rato_x - 12 * e, rato_y - 3 * e, 24 * e, 6 * e, 1, 1, 1);

    const float fundo[2][4] = {{0.05f, 0.08f, 0.2f, 1}, {0.2f, 0.05f, 0.18f, 1}};
    if (tela_gl) { quadro_opengl(fundo[cor]); return; }
    D3D11_MAPPED_SUBRESOURCE m;
    if (SUCCEEDED(ID3D11DeviceContext_Map(ctx, (ID3D11Resource *) pontos, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) {
        memcpy(m.pData, v, nv * sizeof(Ponto));
        ID3D11DeviceContext_Unmap(ctx, (ID3D11Resource *) pontos, 0);
    }
    ID3D11DeviceContext_OMSetRenderTargets(ctx, 1, &alvo, NULL);
    ID3D11DeviceContext_ClearRenderTargetView(ctx, alvo, fundo[cor]);
    ID3D11DeviceContext_Draw(ctx, nv, 0);
    IDXGISwapChain_Present(troca, 1, 0);
}

// ── o Visual C++ ───────────────────────────────────────────────────────────

// Num programa do Visual Studio de hoje, um std::mutex já nasce pronto na memória, e quem o tranca é a msvcp140.dll.
// Diz que versão dela o jogo encontrou (a do Wine pode não ter número) e se ela entende esse mutex (0 é certo).
static void visual(void) {
    static struct { int tipo; void *nada, *srw; char resto[48]; int dono, vezes; } m = {.tipo = 2, .dono = -1};
    HMODULE c = LoadLibraryW(L"msvcp140.dll");
    int (*trancar)(void *) = c ? (void *) GetProcAddress(c, "_Mtx_lock") : NULL, (*soltar)(void *) = c ? (void *) GetProcAddress(c, "_Mtx_unlock") : NULL;
    if (!trancar || !soltar) { dizer("ERRO sem msvcp140"); return; }
    wchar_t onde[MAX_PATH];
    static char ficha[1 << 16];
    static VS_FIXEDFILEINFO nenhuma;
    VS_FIXEDFILEINFO *f = &nenhuma;
    UINT tam;
    GetModuleFileNameW(c, onde, MAX_PATH);
    if (GetFileVersionInfoW(onde, 0, sizeof ficha, ficha)) VerQueryValueW(ficha, L"\\", (void **) &f, &tam);
    dizer("visual c++ %d.%d.%d mutex %d %d", (int) (f->dwFileVersionMS >> 16), (int) (f->dwFileVersionMS & 0xffff), (int) (f->dwFileVersionLS >> 16), trancar(&m), soltar(&m));
}

// ── o jogo ─────────────────────────────────────────────────────────────────

static void por_barra(int x) {
    float e = alt / 720.0f;
    int p = (int) ((x - 200 * e) * 100 / (larg - 400 * e));
    barra = p < 0 ? 0 : p > 100 ? 100 : p;
}

static LRESULT CALLBACK janela(HWND j, UINT m, WPARAM w, LPARAM l) {
    float e = alt / 720.0f;
    int x = GET_X_LPARAM(l), y = GET_Y_LPARAM(l);
    switch (m) {
        case WM_MOUSEMOVE:
            rato_x = x; rato_y = y;
            if (na_barra) por_barra(x);
            return 0;
        case WM_LBUTTONDOWN:
            dizer("clique %d %d", x, y);
            if (abs(x - larg / 2) < 80 * e && abs(y - alt / 2) < 80 * e) { moedas++; salvar(); dizer("moedas %d", moedas); }
            else if (x > larg - 80 * e && y < 80 * e) fim = 1;
            else if (y > 620 * e && y < 700 * e) { na_barra = 1; SetCapture(j); por_barra(x); }
            return 0;
        case WM_LBUTTONUP:
            dizer("soltou %d %d", x, y);
            if (na_barra) { na_barra = 0; ReleaseCapture(); salvar(); dizer("barra %d", barra); }
            return 0;
        case WM_RBUTTONDOWN: cor ^= 1; dizer("direito %d %d", x, y); return 0;
        case WM_MOUSEWHEEL: dizer("roda %d", GET_WHEEL_DELTA_WPARAM(w)); return 0;
        case WM_KEYDOWN: dizer("tecla %d", (int) w); if (w == VK_ESCAPE) fim = 1; return 0;
        case WM_CLOSE: case WM_DESTROY: fim = 1; return 0;
    }
    return DefWindowProcW(j, m, w, l);
}

int WINAPI wWinMain(HINSTANCE eu, HINSTANCE antes, PWSTR linha, int como) {
    (void) antes;
    pastas();
    carregar();
    larg = GetSystemMetrics(SM_CXSCREEN);
    alt = GetSystemMetrics(SM_CYSCREEN);
    dizer("abriu %dx%d moedas=%d barra=%d linha=[%ls]", larg, alt, moedas, barra, linha);
    visual();
    if (wcsstr(linha, L"-quebrar")) { dizer("quebrou de proposito"); return 3; }
    WNDCLASSW c = {.lpfnWndProc = janela, .hInstance = eu, .lpszClassName = L"Joguinho", .hCursor = LoadCursor(NULL, IDC_ARROW)};
    RegisterClassW(&c);
    HWND j = CreateWindowExW(0, L"Joguinho", L"Joguinho", WS_POPUP | WS_VISIBLE, 0, 0, larg, alt, NULL, NULL, eu, NULL);
    if (!(wcsstr(linha, L"-opengl") ? abrir_opengl(j) : abrir_placa(j))) return 2;
    ShowWindow(j, como);
    SetForegroundWindow(j);
    int n = 0;
    DWORD desde = GetTickCount();
    while (!fim) {
        MSG m;
        while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE)) { TranslateMessage(&m); DispatchMessageW(&m); }
        quadro(n++);
        if (GetTickCount() - desde >= 5000) { dizer("quadros por segundo %.1f", n % 100000 * 1000.0 / (GetTickCount() - desde)); desde = GetTickCount(); n = 0; }
    }
    salvar();
    dizer("saiu moedas=%d", moedas);
    return 0;
}
