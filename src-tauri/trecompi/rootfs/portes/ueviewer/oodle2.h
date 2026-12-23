// A Oodle para o UEViewer no Linux: o SDK não vem no repositório (é da Epic),
// então a biblioteca é aberta em tempo de execução, de OODLE_LIB ou de onde o
// repak a guarda (o comando oodle-baixar a traz do mesmo lugar que ele).
#pragma once
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { OodleLZ_FuzzSafe_Yes = 1, OodleLZ_CheckCRC_No = 0, OodleLZ_Verbosity_Minimal = 1 };

typedef intptr_t (*OodleLZ_Decompress_t)(const void *comp, intptr_t compSize, void *raw, intptr_t rawSize, int fuzzSafe,
	int checkCrc, int verbosity, void *decBufBase, intptr_t decBufSize, void *callback, void *callbackData, void *memory,
	intptr_t memorySize, int threadPhase);

static OodleLZ_Decompress_t OodleAbrir()
{
	static OodleLZ_Decompress_t f = nullptr;
	if (f)
		return f;
	const char *lib = getenv("OODLE_LIB");
	if (!lib || !*lib)
		lib = OODLE_CAMINHO;
	void *h = dlopen(lib, RTLD_NOW);
	if (h)
		f = (OodleLZ_Decompress_t)dlsym(h, "OodleLZ_Decompress");
	if (!f)
		fprintf(stderr, "umodel: este pacote usa Oodle e a biblioteca não está aqui (%s): rode oodle-baixar\n", dlerror());
	return f;
}

static size_t OodleLZ_Decompress(const void *comp, intptr_t compSize, void *raw, intptr_t rawSize, int fuzzSafe,
	int checkCrc, int verbosity)
{
	OodleLZ_Decompress_t f = OodleAbrir();
	if (!f)
		return 0;
	// Fase 3: a chamada decodifica o bloco inteiro (sem dividir em duas threads).
	return (size_t)f(comp, compSize, raw, rawSize, fuzzSafe, checkCrc, verbosity, nullptr, 0, nullptr, nullptr, nullptr, 0, 3);
}
