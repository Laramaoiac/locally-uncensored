// O pedaço do Windows que o WapMap usa, para Linux. O que tem comportamento está em win.cpp.
#pragma once
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwchar>
#include <strings.h>
#include <string>
#include <unistd.h>
#include <sys/stat.h>

typedef uint32_t DWORD;
typedef uint16_t WORD;
typedef uint8_t BYTE;
typedef int BOOL;
typedef unsigned int UINT;
typedef int32_t LONG;
typedef int64_t LONGLONG;
typedef uint64_t ULONGLONG;
typedef uint32_t ULONG;
typedef char CHAR;
typedef char TCHAR;
typedef wchar_t WCHAR;
typedef float FLOAT;
typedef int HRESULT;
typedef uintptr_t WPARAM, ULONG_PTR, DWORD_PTR, UINT_PTR;
typedef intptr_t LPARAM, LRESULT;
typedef BYTE *PBYTE, *LPBYTE;
typedef BOOL *PBOOL;
typedef DWORD *PDWORD, *LPDWORD;
typedef void *PVOID, *LPVOID, *HANDLE, *HGLOBAL, *HWND, *HINSTANCE, *HMODULE, *HCURSOR, *HICON, *HKEY, *HDC, *HBITMAP, *HBRUSH, *HMENU;
typedef const void *LPCVOID;
typedef char *LPSTR, *LPTSTR;
typedef const char *LPCSTR, *LPCTSTR;
typedef wchar_t *PWSTR, *LPWSTR;
typedef const wchar_t *LPCWSTR;
typedef int64_t __int64;

#define TRUE 1
#define FALSE 0
#define MAX_PATH 1024
#define _MAX_PATH MAX_PATH
#define CONST const
#define VOID void
#define IN
#define OUT
#define WINAPI
#define CALLBACK
#define APIENTRY
#define __stdcall
#define __cdecl
#define __forceinline inline
#define __declspec(x)
#define __RPC_FAR
#define INVALID_HANDLE_VALUE ((HANDLE) (intptr_t) -1)
#define ERROR_SUCCESS 0
#define ERROR_FILE_NOT_FOUND 2
#define S_OK 0
#define FAILED(x) ((x) < 0)
#define SUCCEEDED(x) ((x) >= 0)
#define LOWORD(x) ((WORD) ((DWORD) (x) & 0xffff))
#define HIWORD(x) ((WORD) ((DWORD) (x) >> 16))
#define LOBYTE(x) ((BYTE) ((x) & 0xff))
#define HIBYTE(x) ((BYTE) (((x) >> 8) & 0xff))
#define MAKEINTRESOURCE(x) ((const char *) (uintptr_t) (x))
#define ZeroMemory(p, n) memset((p), 0, (n))
#define TEXT(x) x
#define _T(x) x

#define strcmpi strcasecmp
#define _strcmpi strcasecmp
#define stricmp strcasecmp
#define _stricmp strcasecmp
#define strnicmp strncasecmp
#define _strnicmp strncasecmp
#define _wcsicmp wcscasecmp
#define _snprintf snprintf
#define _vsnprintf vsnprintf
#define _unlink unlink
#define sprintf_s(b, ...) snprintf(b, sizeof(b), __VA_ARGS__)
#define _getcwd getcwd
#define _stat stat

struct POINT { LONG x, y; };
struct RECT { LONG left, top, right, bottom; };
struct SIZE { LONG cx, cy; };
struct FILETIME { DWORD dwLowDateTime, dwHighDateTime; };
struct SYSTEMTIME { WORD wYear, wMonth, wDayOfWeek, wDay, wHour, wMinute, wSecond, wMilliseconds; };
struct CRITICAL_SECTION { void *dentro; };

enum { FILE_ATTRIBUTE_READONLY = 1, FILE_ATTRIBUTE_HIDDEN = 2, FILE_ATTRIBUTE_DIRECTORY = 16, FILE_ATTRIBUTE_NORMAL = 128 };
#define INVALID_FILE_ATTRIBUTES ((DWORD) -1)
struct WIN32_FIND_DATA {
    DWORD dwFileAttributes;
    FILETIME ftCreationTime, ftLastAccessTime, ftLastWriteTime;
    DWORD nFileSizeHigh, nFileSizeLow;
    char cFileName[MAX_PATH];
};
typedef WIN32_FIND_DATA WIN32_FIND_DATAA;
struct WIN32_FILE_ATTRIBUTE_DATA {
    DWORD dwFileAttributes;
    FILETIME ftCreationTime, ftLastAccessTime, ftLastWriteTime;
    DWORD nFileSizeHigh, nFileSizeLow;
};
enum { GetFileExInfoStandard };

HANDLE FindFirstFile(const char *mascara, WIN32_FIND_DATA *f);
BOOL FindNextFile(HANDLE h, WIN32_FIND_DATA *f);
BOOL FindClose(HANDLE h);
DWORD GetFileAttributes(const char *arq);
BOOL GetFileAttributesEx(const char *arq, int, void *dados);
LONG CompareFileTime(const FILETIME *a, const FILETIME *b);
BOOL CreateDirectory(const char *dir, void *);
BOOL CopyFile(const char *de, const char *para, BOOL naoTrocar);
BOOL DeleteFile(const char *arq);
DWORD GetModuleFileName(HMODULE, char *para, DWORD tam);
void Sleep(DWORD ms);
#define _sleep Sleep
DWORD GetTickCount();
inline DWORD GetLastError() { return 0; }
inline DWORD GetCurrentProcessId() { return (DWORD) getpid(); }
void GetLocalTime(SYSTEMTIME *t);

// Janelas de aviso e de escolher arquivo, desenhadas dentro do editor.
enum { MB_OK = 0, MB_OKCANCEL = 1, MB_YESNOCANCEL = 3, MB_YESNO = 4, MB_ICONERROR = 16, MB_ICONQUESTION = 32, MB_ICONWARNING = 48, MB_ICONINFORMATION = 64, MB_APPLMODAL = 0 };
enum { IDOK = 1, IDCANCEL = 2, IDYES = 6, IDNO = 7 };
int MessageBox(HWND, const char *texto, const char *titulo, UINT tipo);
enum { OFN_OVERWRITEPROMPT = 2, OFN_NOCHANGEDIR = 8, OFN_ALLOWMULTISELECT = 0x200, OFN_PATHMUSTEXIST = 0x800, OFN_FILEMUSTEXIST = 0x1000, OFN_EXPLORER = 0x80000 };
struct OPENFILENAME {
    DWORD lStructSize;
    HWND hwndOwner;
    HINSTANCE hInstance;
    const char *lpstrFilter;
    char *lpstrCustomFilter;
    DWORD nMaxCustFilter, nFilterIndex;
    char *lpstrFile;
    DWORD nMaxFile;
    char *lpstrFileTitle;
    DWORD nMaxFileTitle;
    const char *lpstrInitialDir, *lpstrTitle;
    DWORD Flags;
    WORD nFileOffset, nFileExtension;
    const char *lpstrDefExt;
};
BOOL GetOpenFileName(OPENFILENAME *o);
BOOL GetSaveFileName(OPENFILENAME *o);

enum { SW_SHOWNORMAL = 1, SW_SHOW = 5, SW_MAXIMIZE = 3, SW_MINIMIZE = 6, SW_RESTORE = 9 };
HINSTANCE ShellExecute(HWND, const char *verbo, const char *arq, const char *params, const char *dir, int);
#define ShellExecuteA ShellExecute

enum { CF_TEXT = 1 };
enum { GMEM_FIXED = 0, GMEM_MOVEABLE = 2 };
inline HGLOBAL GlobalAlloc(UINT, size_t n) { return malloc(n); }
inline HGLOBAL GlobalFree(HGLOBAL h) { free(h); return nullptr; }
inline void *GlobalLock(HGLOBAL h) { return h; }
inline BOOL GlobalUnlock(HGLOBAL) { return TRUE; }
inline BOOL OpenClipboard(HWND) { return TRUE; }
inline BOOL CloseClipboard() { return TRUE; }
inline BOOL EmptyClipboard() { return TRUE; }
HANDLE GetClipboardData(UINT);
HANDLE SetClipboardData(UINT, HANDLE h);

#define IDC_ARROW ((const char *) 32512)
#define IDC_IBEAM ((const char *) 32513)
#define IDC_SIZEALL ((const char *) 32646)
HCURSOR LoadCursor(HINSTANCE, const char *nome);
HCURSOR SetCursor(HCURSOR c);
inline HMODULE GetModuleHandle(const char *) { return nullptr; }

uintptr_t _beginthread(void (*f)(void *), unsigned, void *dado);
inline void _endthread() {}
void InitializeCriticalSection(CRITICAL_SECTION *c);
void DeleteCriticalSection(CRITICAL_SECTION *c);
void EnterCriticalSection(CRITICAL_SECTION *c);
void LeaveCriticalSection(CRITICAL_SECTION *c);

// Janela principal: o tamanho e o estado vêm da SDL.
enum { SM_CXSCREEN = 0, SM_CYSCREEN = 1 };
int GetSystemMetrics(int n);
HWND GetDesktopWindow();
BOOL GetWindowRect(HWND, RECT *r);
BOOL GetClientRect(HWND, RECT *r);
BOOL GetCursorPos(POINT *p);
BOOL ShowWindow(HWND, int como);
BOOL IsZoomed(HWND);
BOOL IsIconic(HWND);
BOOL SetWindowText(HWND, const char *t);
inline HWND SetFocus(HWND h) { return h; }

typedef DWORD DWORD32;
union ULARGE_INTEGER { struct { DWORD LowPart, HighPart; }; ULONGLONG QuadPart; };
#define SecureZeroMemory ZeroMemory
BOOL TryEnterCriticalSection(CRITICAL_SECTION *c);
#undef mkdir
inline int mkdir(const char *d) { return ::mkdir(d, 0755); }
#define _mkdir(d) mkdir(d)
#define _chdir chdir

enum { SWP_NOSIZE = 1, SWP_NOZORDER = 4, SWP_SHOWWINDOW = 0x40 };
BOOL SetWindowPos(HWND, HWND, int x, int y, int w, int h, UINT como);
void GetWorkArea(RECT *r);
enum { CP_UTF8 = 65001 };
int WideCharToMultiByte(UINT pagina, DWORD, const wchar_t *de, int n, char *para, int cabe, const char *, BOOL *);
int MultiByteToWideChar(UINT pagina, DWORD, const char *de, int n, wchar_t *para, int cabe);
int wsprintfW(wchar_t *para, const wchar_t *formato, ...);
inline int _wtoi(const wchar_t *s) { return (int) wcstol(s, nullptr, 10); }

// Só do port.
bool PreparaDados();                                       // cria ~/.local/share/wapmap e entra nela
bool VersaoDoExe(const char *exe, int versao[3]);          // lê a versão dentro de um .exe
std::string AcharArquivo(const std::string &caminho);      // acha o nome sem ligar para maiúsculas
