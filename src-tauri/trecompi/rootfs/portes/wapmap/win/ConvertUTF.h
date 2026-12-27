// As duas conversões que o SimpleIni pede no Linux, onde wchar_t tem 32 bits.
#pragma once
#include <cstdint>
typedef uint32_t UTF32;
typedef uint16_t UTF16;
typedef unsigned char UTF8;
enum ConversionResult { conversionOK, sourceExhausted, targetExhausted, sourceIllegal };
enum ConversionFlags { lenientConversion };

inline ConversionResult ConvertUTF8toUTF32(const UTF8 **de, const UTF8 *fimDe, UTF32 **para, UTF32 *fimPara, ConversionFlags) {
    while (*de < fimDe) {
        UTF8 c = **de;
        int n = c < 0x80 ? 1 : c < 0xc2 ? 0 : c < 0xe0 ? 2 : c < 0xf0 ? 3 : c < 0xf5 ? 4 : 0;
        if (!n) return sourceIllegal;
        if (fimDe - *de < n) return sourceExhausted;
        if (*para >= fimPara) return targetExhausted;
        UTF32 u = n == 1 ? c : c & (0xff >> (n + 1));
        for (int i = 1; i < n; i++) {
            if (((*de)[i] & 0xc0) != 0x80) return sourceIllegal;
            u = u << 6 | ((*de)[i] & 0x3f);
        }
        *(*para)++ = u;
        *de += n;
    }
    return conversionOK;
}
inline ConversionResult ConvertUTF32toUTF8(const UTF32 **de, const UTF32 *fimDe, UTF8 **para, UTF8 *fimPara, ConversionFlags) {
    for (; *de < fimDe; ++*de) {
        UTF32 u = **de;
        if (u > 0x10ffff) return sourceIllegal;
        int n = u < 0x80 ? 1 : u < 0x800 ? 2 : u < 0x10000 ? 3 : 4;
        if (fimPara - *para < n) return targetExhausted;
        for (int i = n - 1; i > 0; i--, u >>= 6) (*para)[i] = (UTF8) (0x80 | (u & 0x3f));
        (*para)[0] = (UTF8) (n == 1 ? u : (0xf00 >> n & 0xff) | u);
        *para += n;
    }
    return conversionOK;
}
// Só existem para o código compilar: com wchar_t de 32 bits nunca são chamadas.
template<class... A> ConversionResult ConvertUTF8toUTF16(A...) { return sourceIllegal; }
template<class... A> ConversionResult ConvertUTF16toUTF8(A...) { return sourceIllegal; }
