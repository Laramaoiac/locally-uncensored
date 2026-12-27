// A sf::Image que o WapMap usa: cria, pinta e grava em PNG, BMP ou JPG.
#pragma once
#include <cstdint>
#include <string>
#include <vector>
namespace sf {
typedef uint8_t Uint8;
struct Color {
    Uint8 r, g, b, a;
    Color(Uint8 r = 0, Uint8 g = 0, Uint8 b = 0, Uint8 a = 255) : r(r), g(g), b(b), a(a) {}
    static const Color Transparent;
};
inline const Color Color::Transparent(0, 0, 0, 0);
class Image {
    unsigned w = 0, h = 0;
    std::vector<Color> pontos;
public:
    void create(unsigned nw, unsigned nh, const Color &c = Color()) { w = nw; h = nh; pontos.assign((size_t) w * h, c); }
    void setPixel(unsigned x, unsigned y, const Color &c) { if (x < w && y < h) pontos[(size_t) y * w + x] = c; }
    Color getPixel(unsigned x, unsigned y) const { return pontos[(size_t) y * w + x]; }
    const Uint8 *getPixelsPtr() const { return (const Uint8 *) pontos.data(); }
    bool saveToFile(const std::string &arq) const;
};
}
