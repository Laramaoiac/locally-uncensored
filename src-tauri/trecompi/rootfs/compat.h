/* O console do Windows (windows.h, conio.h e system("cls")) para Linux e WebAssembly, e o do Borland
   (gotoxy, textcolor...) também para Windows. Cobre o que programas de texto usam; janelas, DirectX e
   arquivos do Windows ficam de fora. TRC_SEM_nome tira daqui uma função que o próprio programa define. */
#ifndef TRECOMPI_COMPAT_H
#define TRECOMPI_COMPAT_H

#ifdef _WIN32
#include <windows.h>
#include <conio.h>
#define TRC_FRACA static __attribute__((unused))
TRC_FRACA CONSOLE_SCREEN_BUFFER_INFO trc_info(void) {
  CONSOLE_SCREEN_BUFFER_INFO i = {0};
  GetConsoleScreenBufferInfo(GetStdHandle(STD_OUTPUT_HANDLE), &i);
  return i;
}
TRC_FRACA void trc_ir(int x, int y) { COORD c; c.X = (SHORT)x; c.Y = (SHORT)y; SetConsoleCursorPosition(GetStdHandle(STD_OUTPUT_HANDLE), c); }
TRC_FRACA void trc_cor(int a) { SetConsoleTextAttribute(GetStdHandle(STD_OUTPUT_HANDLE), (WORD)a); }
TRC_FRACA void trc_limpa(void) {
  CONSOLE_SCREEN_BUFFER_INFO i = trc_info();
  DWORD n; COORD c = {0, 0};
  FillConsoleOutputCharacterA(GetStdHandle(STD_OUTPUT_HANDLE), ' ', (DWORD)(i.dwSize.X * i.dwSize.Y), c, &n);
  FillConsoleOutputAttribute(GetStdHandle(STD_OUTPUT_HANDLE), i.wAttributes, (DWORD)(i.dwSize.X * i.dwSize.Y), c, &n);
  trc_ir(0, 0);
}
#define trc_x (trc_info().dwCursorPosition.X)
#define trc_y (trc_info().dwCursorPosition.Y)
#define trc_atributo (trc_info().wAttributes)
#define trc_dorme Sleep
#else

#ifdef __cplusplus
#include <cstdio>
#include <cstdlib>
#include <cstring>
#endif
#include <ctype.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#ifndef __wasm__
#include <poll.h>
#include <termios.h>
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define TRC_FRACA __attribute__((weak))

typedef uint8_t BYTE;
typedef uint16_t WORD;
typedef uint32_t DWORD, UINT, COLORREF;
typedef int32_t LONG, INT;
typedef int BOOL;
typedef int16_t SHORT;
typedef uint16_t USHORT;
typedef uint32_t ULONG;
typedef int64_t LONGLONG;
typedef uint64_t ULONGLONG, DWORD64;
typedef char CHAR, TCHAR;
typedef wchar_t WCHAR;
typedef void VOID, *PVOID, *LPVOID, *HANDLE, *HWND, *HINSTANCE, *HMODULE, *HMENU;
typedef const char *LPCSTR, *LPCTSTR;
typedef char *LPSTR, *LPTSTR;
typedef DWORD *LPDWORD, *PDWORD;
typedef struct { SHORT X, Y; } COORD, *PCOORD;
typedef struct { SHORT Left, Top, Right, Bottom; } SMALL_RECT;
typedef struct { DWORD dwSize; BOOL bVisible; } CONSOLE_CURSOR_INFO, *PCONSOLE_CURSOR_INFO;
typedef struct { COORD dwSize, dwCursorPosition; WORD wAttributes; SMALL_RECT srWindow; COORD dwMaximumWindowSize; } CONSOLE_SCREEN_BUFFER_INFO,
    *PCONSOLE_SCREEN_BUFFER_INFO;
typedef union { struct { DWORD LowPart; LONG HighPart; } u; LONGLONG QuadPart; } LARGE_INTEGER;
typedef struct { WORD wYear, wMonth, wDayOfWeek, wDay, wHour, wMinute, wSecond, wMilliseconds; } SYSTEMTIME;

#define WINAPI
#define CALLBACK
#define APIENTRY
#ifndef TRUE
#define TRUE 1
#define FALSE 0
#endif
#define STD_INPUT_HANDLE ((DWORD)-10)
#define STD_OUTPUT_HANDLE ((DWORD)-11)
#define STD_ERROR_HANDLE ((DWORD)-12)
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
#define FOREGROUND_BLUE 1
#define FOREGROUND_GREEN 2
#define FOREGROUND_RED 4
#define FOREGROUND_INTENSITY 8
#define BACKGROUND_BLUE 16
#define BACKGROUND_GREEN 32
#define BACKGROUND_RED 64
#define BACKGROUND_INTENSITY 128
#define ENABLE_PROCESSED_INPUT 1
#define ENABLE_LINE_INPUT 2
#define ENABLE_ECHO_INPUT 4
#define ENABLE_VIRTUAL_TERMINAL_PROCESSING 4
#define CP_UTF8 65001
#define MB_OK 0
#define SW_HIDE 0
#define SW_SHOW 5
#define SW_MAXIMIZE 3
#define VK_BACK 8
#define VK_TAB 9
#define VK_RETURN 13
#define VK_SHIFT 16
#define VK_CONTROL 17
#define VK_ESCAPE 27
#define VK_SPACE 32
#define VK_PRIOR 33
#define VK_NEXT 34
#define VK_END 35
#define VK_HOME 36
#define VK_LEFT 37
#define VK_UP 38
#define VK_RIGHT 39
#define VK_DOWN 40
#define VK_DELETE 46

TRC_FRACA int trc_atributo = 7, trc_x = 0, trc_y = 0, trc_volta = -1;

#ifdef __wasm__
__attribute__((import_module("trecompi"), import_name("tecla"))) int trc_tecla_js(int espera);
__attribute__((import_module("trecompi"), import_name("apertada"))) int trc_apertada_js(int vk);
__attribute__((import_module("trecompi"), import_name("dorme"))) int trc_dorme_js(int ms);
TRC_FRACA int trc_tecla(int espera) { fflush(stdout); return trc_tecla_js(espera); }
TRC_FRACA void trc_dorme(DWORD ms) { fflush(stdout); trc_dorme_js((int)ms); }
TRC_FRACA SHORT GetAsyncKeyState(int vk) { return trc_apertada_js(vk) ? (SHORT)0x8001 : 0; }
#else
TRC_FRACA struct termios trc_antes;
TRC_FRACA int trc_cru = 0;
TRC_FRACA void trc_normal(void) {
  if (trc_cru) tcsetattr(0, TCSANOW, &trc_antes);
  trc_cru = 0;
}
TRC_FRACA void trc_modo_cru(void) {
  struct termios t;
  if (trc_cru || tcgetattr(0, &trc_antes)) return;
  t = trc_antes;
  t.c_lflag &= ~(tcflag_t)(ICANON | ECHO);
  tcsetattr(0, TCSANOW, &t);
  trc_cru = 1;
  atexit(trc_normal);
}
TRC_FRACA int trc_byte(int ms) {
  struct pollfd p = {0, POLLIN, 0};
  unsigned char c;
  if (poll(&p, 1, ms) <= 0 || read(0, &c, 1) != 1) return -1;
  return c;
}
/* As setas chegam como ESC [ A; no Windows são 224 e um código. */
TRC_FRACA int trc_tecla(int espera) {
  int c, d;
  fflush(stdout);
  trc_modo_cru();
  c = trc_byte(espera ? -1 : 0);
  if (c == '\n') return 13;
  if (c == 127) return 8;
  if (c != 27) return c;
  d = trc_byte(20);
  if (d != '[' && d != 'O') return 27;
  d = trc_byte(20);
  trc_volta = d == 'A' ? 72 : d == 'B' ? 80 : d == 'C' ? 77 : d == 'D' ? 75 : d == 'H' ? 71 : d == 'F' ? 79 : 0;
  return 224;
}
TRC_FRACA void trc_dorme(DWORD ms) {
  struct timespec t = {(time_t)(ms / 1000), (long)(ms % 1000) * 1000000L};
  fflush(stdout);
  nanosleep(&t, NULL);
}
#endif

#ifndef TRC_SEM_Sleep
TRC_FRACA void Sleep(DWORD ms) { trc_dorme(ms); }
#endif

TRC_FRACA int trc_guardada = -1;
TRC_FRACA int _getch(void) {
  int c = trc_guardada >= 0 ? trc_guardada : trc_volta;
  if (trc_guardada >= 0) trc_guardada = -1;
  else if (trc_volta >= 0) trc_volta = -1;
  else c = trc_tecla(1);
  return c;
}
TRC_FRACA int _kbhit(void) {
  if (trc_guardada < 0 && trc_volta < 0) trc_guardada = trc_tecla(0);
  return trc_guardada >= 0 || trc_volta >= 0;
}
TRC_FRACA int _getche(void) { int c = _getch(); putchar(c); fflush(stdout); return c; }
#ifndef __wasm__
/* Sem eventos de tecla no terminal: vale a última tecla lida. */
TRC_FRACA SHORT GetAsyncKeyState(int vk) {
  static int ultima = -1, seta = 0;
  if (_kbhit()) { ultima = _getch(); seta = 0; if (ultima == 224) { ultima = _getch(); seta = 1; } } else ultima = -1;
  if (ultima < 0) return 0;
  if (seta) return (vk == VK_UP && ultima == 72) || (vk == VK_DOWN && ultima == 80) || (vk == VK_LEFT && ultima == 75) || (vk == VK_RIGHT && ultima == 77) ? (SHORT)0x8001 : 0;
  if (toupper(ultima) == vk) return (SHORT)0x8001;
  trc_guardada = ultima;
  return 0;
}
#endif
#define GetKeyState GetAsyncKeyState
TRC_FRACA int _putch(int c) { return putchar(c); }
TRC_FRACA int _cputs(const char *s) { return fputs(s, stdout); }
TRC_FRACA int _cprintf(const char *f, ...) { va_list a; int n; va_start(a, f); n = vprintf(f, a); va_end(a); return n; }
#ifndef TRC_SEM_getch
#define getch _getch
#endif
#ifndef TRC_SEM_getche
#define getche _getche
#endif
#ifndef TRC_SEM_kbhit
#define kbhit _kbhit
#endif
#ifndef TRC_SEM_putch
#define putch _putch
#endif
#ifndef TRC_SEM_cputs
#define cputs _cputs
#endif
#ifndef TRC_SEM_cprintf
#define cprintf _cprintf
#endif

TRC_FRACA void trc_cor(int a) {
  static const int ansi[8] = {0, 4, 2, 6, 1, 5, 3, 7};
  trc_atributo = a;
  if ((a & 255) == 7) printf("\033[0m");
  else printf("\033[0;%d;%dm", (a & 8 ? 90 : 30) + ansi[a & 7], (a & 128 ? 100 : 40) + ansi[a >> 4 & 7]);
}
TRC_FRACA void trc_ir(int x, int y) { trc_x = x; trc_y = y; printf("\033[%d;%dH", y + 1, x + 1); }
TRC_FRACA void trc_limpa(void) { printf("\033[H\033[2J\033[H"); trc_x = trc_y = 0; fflush(stdout); }

TRC_FRACA HANDLE GetStdHandle(DWORD q) { return (HANDLE)(intptr_t)(q == STD_INPUT_HANDLE ? 1 : q == STD_ERROR_HANDLE ? 3 : 2); }
TRC_FRACA BOOL SetConsoleTextAttribute(HANDLE h, WORD a) { (void)h; trc_cor(a); return 1; }
TRC_FRACA BOOL SetConsoleCursorPosition(HANDLE h, COORD c) { (void)h; trc_ir(c.X, c.Y); return 1; }
TRC_FRACA BOOL GetConsoleScreenBufferInfo(HANDLE h, PCONSOLE_SCREEN_BUFFER_INFO i) {
  (void)h;
  memset(i, 0, sizeof *i);
  i->dwSize.X = i->dwMaximumWindowSize.X = 80;
  i->dwSize.Y = i->dwMaximumWindowSize.Y = 25;
  i->dwCursorPosition.X = (SHORT)trc_x;
  i->dwCursorPosition.Y = (SHORT)trc_y;
  i->wAttributes = (WORD)trc_atributo;
  i->srWindow.Right = 79;
  i->srWindow.Bottom = 24;
  return 1;
}
TRC_FRACA BOOL SetConsoleCursorInfo(HANDLE h, const CONSOLE_CURSOR_INFO *i) { (void)h; printf("\033[?25%c", i->bVisible ? 'h' : 'l'); return 1; }
TRC_FRACA BOOL GetConsoleCursorInfo(HANDLE h, PCONSOLE_CURSOR_INFO i) { (void)h; i->dwSize = 25; i->bVisible = 1; return 1; }
TRC_FRACA BOOL FillConsoleOutputCharacterA(HANDLE h, char c, DWORD n, COORD p, LPDWORD feito) {
  DWORD i;
  (void)h;
  if (c == ' ' && n >= 80 * 24) printf("\033[H\033[2J");
  else { printf("\033[%d;%dH", p.Y + 1, p.X + 1); for (i = 0; i < n; i++) putchar(c); }
  printf("\033[%d;%dH", trc_y + 1, trc_x + 1);
  if (feito) *feito = n;
  return 1;
}
TRC_FRACA BOOL FillConsoleOutputAttribute(HANDLE h, WORD a, DWORD n, COORD p, LPDWORD feito) { (void)h; (void)a; (void)p; if (feito) *feito = n; return 1; }
TRC_FRACA BOOL WriteConsoleA(HANDLE h, const void *b, DWORD n, LPDWORD feito, LPVOID r) {
  (void)h; (void)r; fwrite(b, 1, n, stdout); if (feito) *feito = n; return 1;
}
TRC_FRACA BOOL SetConsoleTitleA(LPCSTR t) { (void)t; return 1; }
TRC_FRACA BOOL GetConsoleMode(HANDLE h, LPDWORD m) { (void)h; *m = 7; return 1; }
TRC_FRACA BOOL SetConsoleMode(HANDLE h, DWORD m) { (void)h; (void)m; return 1; }
TRC_FRACA BOOL SetConsoleOutputCP(UINT c) { (void)c; return 1; }
TRC_FRACA BOOL SetConsoleCP(UINT c) { (void)c; return 1; }
TRC_FRACA HWND GetConsoleWindow(void) { return NULL; }
TRC_FRACA BOOL ShowWindow(HWND h, int c) { (void)h; (void)c; return 1; }
TRC_FRACA BOOL MoveWindow(HWND h, int a, int b, int c, int d, BOOL e) { (void)h; (void)a; (void)b; (void)c; (void)d; (void)e; return 1; }
TRC_FRACA BOOL SetConsoleWindowInfo(HANDLE h, BOOL a, const SMALL_RECT *r) { (void)h; (void)a; (void)r; return 1; }
TRC_FRACA BOOL SetConsoleScreenBufferSize(HANDLE h, COORD c) { (void)h; (void)c; return 1; }
TRC_FRACA BOOL FlushConsoleInputBuffer(HANDLE h) { (void)h; while (trc_tecla(0) >= 0) trc_volta = -1; return 1; }
TRC_FRACA BOOL Beep(DWORD f, DWORD ms) { (void)f; putchar('\a'); trc_dorme(ms); return 1; }
TRC_FRACA int MessageBoxA(HWND h, LPCSTR t, LPCSTR titulo, UINT k) { (void)h; (void)k; printf("\n[%s] %s\n", titulo ? titulo : "", t ? t : ""); fflush(stdout); return 1; }
TRC_FRACA DWORD GetLastError(void) { return 0; }
TRC_FRACA void ExitProcess(UINT c) { exit((int)c); }
TRC_FRACA ULONGLONG GetTickCount64(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (ULONGLONG)t.tv_sec * 1000 + (ULONGLONG)t.tv_nsec / 1000000;
}
TRC_FRACA DWORD GetTickCount(void) { return (DWORD)GetTickCount64(); }
#define timeGetTime GetTickCount
TRC_FRACA BOOL QueryPerformanceFrequency(LARGE_INTEGER *f) { f->QuadPart = 1000000000; return 1; }
TRC_FRACA BOOL QueryPerformanceCounter(LARGE_INTEGER *c) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  c->QuadPart = (LONGLONG)t.tv_sec * 1000000000 + t.tv_nsec;
  return 1;
}
TRC_FRACA void GetLocalTime(SYSTEMTIME *s) {
  time_t a = time(NULL);
  struct tm *t = localtime(&a);
  memset(s, 0, sizeof *s);
  s->wYear = (WORD)(t->tm_year + 1900); s->wMonth = (WORD)(t->tm_mon + 1); s->wDay = (WORD)t->tm_mday; s->wDayOfWeek = (WORD)t->tm_wday;
  s->wHour = (WORD)t->tm_hour; s->wMinute = (WORD)t->tm_min; s->wSecond = (WORD)t->tm_sec;
}
#define SetConsoleTitle SetConsoleTitleA
#define FillConsoleOutputCharacter FillConsoleOutputCharacterA
#define WriteConsole WriteConsoleA
#define MessageBox MessageBoxA
#define TEXT(x) x
#define _T(x) x
#define ZeroMemory(p, n) memset((p), 0, (n))
#define RGB(r, g, b) ((COLORREF)((r) | (g) << 8 | (b) << 16))

TRC_FRACA int trecompi_system(const char *c) {
  char n[16];
  size_t i, k = 0;
  if (!c) return 0;
  while (*c == ' ') c++;
  for (i = 0; c[i] && c[i] != ' ' && k < sizeof n - 1; i++) n[k++] = (char)tolower((unsigned char)c[i]);
  n[k] = 0;
  while (c[i] == ' ') i++;
  if (!strcmp(n, "cls") || !strcmp(n, "clear")) trc_limpa();
  else if (!strcmp(n, "pause")) { printf("Pressione qualquer tecla para continuar. . . "); _getch(); printf("\n"); }
  else if (!strcmp(n, "color")) {
    char d[3] = {c[i], c[i] ? c[i + 1] : (char)0, 0};
    trc_cor((int)strtol(d, NULL, 16));
  }
  else if (!strcmp(n, "timeout")) trc_dorme((DWORD)(strtoul(c + i + strcspn(c + i, "0123456789"), NULL, 10) * 1000));
  else if (strcmp(n, "title") && strcmp(n, "mode") && strcmp(n, "chcp") && strcmp(n, "echo")) return -1;
  fflush(stdout);
  return 0;
}

#ifdef __cplusplus
}
namespace std { using ::trecompi_system; }
#endif
#define system trecompi_system
#endif /* fora do Windows */

/* As do Borland, que o conio.h do Windows de hoje não tem. */
#ifdef __cplusplus
extern "C" {
#endif
#ifndef TRC_SEM_clrscr
TRC_FRACA void clrscr(void) { trc_limpa(); }
#endif
#ifndef TRC_SEM_gotoxy
TRC_FRACA void gotoxy(int x, int y) { trc_ir(x - 1, y - 1); }
#endif
#ifndef TRC_SEM_wherex
TRC_FRACA int wherex(void) { return trc_x + 1; }
#endif
#ifndef TRC_SEM_wherey
TRC_FRACA int wherey(void) { return trc_y + 1; }
#endif
#ifndef TRC_SEM_textcolor
TRC_FRACA void textcolor(int c) { trc_cor((trc_atributo & 0xF0) | (c & 15)); }
#endif
#ifndef TRC_SEM_textbackground
TRC_FRACA void textbackground(int c) { trc_cor((trc_atributo & 15) | (c & 15) << 4); }
#endif
#ifndef TRC_SEM_delay
TRC_FRACA void delay(unsigned ms) { trc_dorme(ms); }
#endif
#ifdef __cplusplus
}
#endif

/* min e max são macros no windows.h; em C++ atrapalham a biblioteca padrão. */
#if !defined(__cplusplus) && !defined(NOMINMAX) && !defined(min)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define max(a, b) ((a) > (b) ? (a) : (b))
#endif
#endif
