// Rasterizador: as mesmas contas do Direct3D que a HGE original pedia
// (textura x cor, mistura por alfa também no canal alfa, amostra no centro do ponto).
#include "tela.h"
#include <algorithm>
#include <cmath>

static inline uint32_t mul8(uint32_t a, uint32_t b) { a = a * b + 128; return (a + (a >> 8)) >> 8; }

static inline void ponto(uint32_t &d, uint32_t t, uint32_t c, int modo, bool tem) {
    uint32_t a = c >> 24, r = c >> 16 & 255, g = c >> 8 & 255, b = c & 255;
    if (tem) {
        uint32_t ta = t >> 24, tr = t >> 16 & 255, tg = t >> 8 & 255, tb = t & 255;
        a = mul8(a, ta);
        if (modo & BLEND_COLORADD) {
            r = std::min(255u, r + tr); g = std::min(255u, g + tg); b = std::min(255u, b + tb);
        } else {
            r = mul8(r, tr); g = mul8(g, tg); b = mul8(b, tb);
        }
    }
    if (!a) return;
    uint32_t da = d >> 24, dr = d >> 16 & 255, dg = d >> 8 & 255, db = d & 255;
    if (modo & BLEND_DARKEN) {
        d = mul8(da, a) << 24 | mul8(dr, r) << 16 | mul8(dg, g) << 8 | mul8(db, b);
        return;
    }
    if (modo & BLEND_ALPHABLEND) {
        if (a == 255) { d = 0xff000000u | r << 16 | g << 8 | b; return; }
        uint32_t i = 255 - a;
        d = (mul8(a, a) + mul8(da, i)) << 24 | (mul8(r, a) + mul8(dr, i)) << 16 | (mul8(g, a) + mul8(dg, i)) << 8 | (mul8(b, a) + mul8(db, i));
        return;
    }
    d = std::min(255u, mul8(a, a) + da) << 24 | std::min(255u, mul8(r, a) + dr) << 16 | std::min(255u, mul8(g, a) + dg) << 8 | std::min(255u, mul8(b, a) + db);
}

static inline int volta(int i, int n) { i %= n; return i < 0 ? i + n : i; }
static inline int comeco(float x) { return (int) std::ceil(x - 0.5f); }

void desenha_triangulo(Imagem &d, const Corte &c, const Imagem *t, const hgeVertex &a, const hgeVertex &b, const hgeVertex &e, int modo) {
    float area = (b.x - a.x) * (e.y - a.y) - (e.x - a.x) * (b.y - a.y);
    if (std::fabs(area) < 1e-6f || !std::isfinite(area)) return;
    if (t && !t->w) t = nullptr;
    int y0 = std::max(c.y, comeco(std::min({a.y, b.y, e.y}))), y1 = std::min(c.y + c.h, comeco(std::max({a.y, b.y, e.y})));
    int x0 = std::max(c.x, comeco(std::min({a.x, b.x, e.x}))), x1 = std::min(c.x + c.w, comeco(std::max({a.x, b.x, e.x})));
    float s = 1 / area;
    bool lisa = a.col == b.col && b.col == e.col;
    auto canal = [](uint32_t q, int k) { return (float) (q >> k & 255); };
    // Regra de borda: o ponto na aresta comum a dois triângulos entra em um só.
    auto dentro = [&](float w, const hgeVertex &p, const hgeVertex &q) {
        if (w != 0) return w > 0;
        float dx = (q.x - p.x) * s, dy = (q.y - p.y) * s;
        return dy < 0 || (dy == 0 && dx > 0);
    };
    for (int y = y0; y < y1; y++) for (int x = x0; x < x1; x++) {
        float px = x + .5f, py = y + .5f;
        float wa = ((b.x - px) * (e.y - py) - (e.x - px) * (b.y - py)) * s;
        float wb = ((e.x - px) * (a.y - py) - (a.x - px) * (e.y - py)) * s;
        float wc = ((a.x - px) * (b.y - py) - (b.x - px) * (a.y - py)) * s;
        if (!dentro(wa, b, e) || !dentro(wb, e, a) || !dentro(wc, a, b)) continue;
        uint32_t cor = a.col, tx = 0;
        if (!lisa) {
            cor = 0;
            for (int k = 0; k < 32; k += 8)
                cor |= (uint32_t) std::clamp(canal(a.col, k) * wa + canal(b.col, k) * wb + canal(e.col, k) * wc + .5f, 0.f, 255.f) << k;
        }
        if (t) {
            float u = a.tx * wa + b.tx * wb + e.tx * wc, v = a.ty * wa + b.ty * wb + e.ty * wc;
            tx = t->px[(size_t) volta((int) std::floor(v * t->h + 1e-3f), t->h) * t->w + volta((int) std::floor(u * t->w + 1e-3f), t->w)];
        }
        ponto(d.px[(size_t) y * d.w + x], tx, cor, modo, t);
    }
}

void desenha_quad(Imagem &d, const Corte &c, const Imagem *t, const hgeVertex v[4], int modo) {
    if (t && !t->w) t = nullptr;
    bool reto = v[0].x == v[3].x && v[1].x == v[2].x && v[0].y == v[1].y && v[2].y == v[3].y &&
                v[0].tx == v[3].tx && v[1].tx == v[2].tx && v[0].ty == v[1].ty && v[2].ty == v[3].ty &&
                v[0].col == v[1].col && v[1].col == v[2].col && v[2].col == v[3].col;
    if (!reto || !std::isfinite(v[0].x + v[2].x + v[0].y + v[2].y)) {
        desenha_triangulo(d, c, t, v[0], v[1], v[2], modo);
        desenha_triangulo(d, c, t, v[2], v[3], v[0], modo);
        return;
    }
    // Quadrado alinhado à tela: quase tudo no editor é isto.
    float xa = v[0].x, xb = v[1].x, ua = v[0].tx, ub = v[1].tx, ya = v[0].y, yb = v[2].y, va = v[0].ty, vb = v[2].ty;
    if (xa > xb) std::swap(xa, xb), std::swap(ua, ub);
    if (ya > yb) std::swap(ya, yb), std::swap(va, vb);
    if (xb - xa < 1e-6f || yb - ya < 1e-6f) return;
    int x0 = std::max(c.x, comeco(std::max(xa, -1e6f))), x1 = std::min(c.x + c.w, comeco(std::min(xb, 1e6f)));
    int y0 = std::max(c.y, comeco(std::max(ya, -1e6f))), y1 = std::min(c.y + c.h, comeco(std::min(yb, 1e6f)));
    if (x0 >= x1 || y0 >= y1) return;
    uint32_t cor = v[0].col;
    if (!t) {
        for (int y = y0; y < y1; y++) {
            uint32_t *l = &d.px[(size_t) y * d.w];
            if (cor >> 24 == 255 && (modo & (BLEND_ALPHABLEND | BLEND_DARKEN)) == BLEND_ALPHABLEND) std::fill(l + x0, l + x1, cor);
            else for (int x = x0; x < x1; x++) ponto(l[x], 0, cor, modo, false);
        }
        return;
    }
    static thread_local std::vector<int> col;
    col.resize(x1 - x0);
    double du = (double) (ub - ua) / (xb - xa) * t->w, dv = (double) (vb - va) / (yb - ya) * t->h;
    for (int x = x0; x < x1; x++) col[x - x0] = volta((int) std::floor(ua * t->w + (x + .5 - xa) * du + 1e-3), t->w);
    for (int y = y0; y < y1; y++) {
        uint32_t *l = &d.px[(size_t) y * d.w];
        const uint32_t *o = &t->px[(size_t) volta((int) std::floor(va * t->h + (y + .5 - ya) * dv + 1e-3), t->h) * t->w];
        for (int x = x0; x < x1; x++) ponto(l[x], o[col[x - x0]], cor, modo, true);
    }
}

void desenha_linha(Imagem &d, const Corte &c, float x1, float y1, float x2, float y2, uint32_t cor) {
    if (!std::isfinite(x1 + y1 + x2 + y2)) return;
    float dx = x2 - x1, dy = y2 - y1;
    auto pinta = [&](int x, int y) {
        if (x >= c.x && x < c.x + c.w && y >= c.y && y < c.y + c.h) ponto(d.px[(size_t) y * d.w + x], 0, cor, BLEND_DEFAULT, false);
    };
    // O último ponto não entra, como no Direct3D.
    if (std::fabs(dx) >= std::fabs(dy)) {
        if (dx == 0) return;
        bool vai = dx > 0;
        int a = vai ? comeco(x1) : (int) std::floor(x1 - .5f), b = vai ? comeco(x2) : (int) std::floor(x2 - .5f);
        a = std::clamp(a, c.x - 1, c.x + c.w); b = std::clamp(b, c.x - 1, c.x + c.w);
        for (int x = a; x != b; x += vai ? 1 : -1) pinta(x, (int) std::floor(y1 + (x + .5f - x1) * dy / dx + 1e-3f));
    } else {
        bool vai = dy > 0;
        int a = vai ? comeco(y1) : (int) std::floor(y1 - .5f), b = vai ? comeco(y2) : (int) std::floor(y2 - .5f);
        a = std::clamp(a, c.y - 1, c.y + c.h); b = std::clamp(b, c.y - 1, c.y + c.h);
        for (int y = a; y != b; y += vai ? 1 : -1) pinta((int) std::floor(x1 + (y + .5f - y1) * dx / dy + 1e-3f), y);
    }
}
