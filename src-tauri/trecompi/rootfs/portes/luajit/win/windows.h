// O pouco da API do Windows que o luajit-decompiler-v2 usa para ler e escrever
// arquivos, em cima da biblioteca do C. Só a compilação da bancada usa.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <sys/stat.h>

typedef uint32_t DWORD;
typedef FILE* HANDLE;
#define INVALID_HANDLE_VALUE ((HANDLE) nullptr)
#define INVALID_FILE_ATTRIBUTES 0xFFFFFFFFu
enum : DWORD { GENERIC_READ = 0x80000000u, GENERIC_WRITE = 0x40000000u, CREATE_NEW = 1, CREATE_ALWAYS = 2, OPEN_EXISTING = 3 };
enum : DWORD { FILE_ATTRIBUTE_NORMAL = 0x80, FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000 };

static inline HANDLE CreateFileA(const char* nome, DWORD acesso, DWORD, void*, DWORD modo, DWORD, void*) {
	return fopen(nome, acesso == GENERIC_READ ? "rb" : modo == CREATE_NEW ? "wbx" : "wb");
}
static inline DWORD GetFileSize(HANDLE f, DWORD* alto) {
	struct stat s;
	if (fstat(fileno(f), &s)) return INVALID_FILE_ATTRIBUTES;
	if (alto) *alto = (uint64_t)s.st_size >> 32;
	return (DWORD)s.st_size;
}
static inline bool ReadFile(HANDLE f, void* dados, DWORD n, DWORD* lidos, void*) {
	*lidos = fread(dados, 1, n, f);
	return !ferror(f);
}
static inline bool WriteFile(HANDLE f, const void* dados, DWORD n, DWORD* escritos, void*) {
	*escritos = fwrite(dados, 1, n, f);
	return *escritos == n;
}
static inline bool CloseHandle(HANDLE f) { return !fclose(f); }
static inline DWORD GetFileAttributesA(const char* nome) {
	struct stat s;
	return stat(nome, &s) ? INVALID_FILE_ATTRIBUTES : FILE_ATTRIBUTE_NORMAL;
}
// A pergunta "sobrescrever?" nunca aparece: o principal.cpp já pede para sobrescrever.
enum { MB_ICONWARNING, MB_YESNO, MB_DEFBUTTON2, IDYES };
static inline int MessageBoxA(void*, const char*, const char*, int) { return IDYES; }
