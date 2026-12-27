// luajit-decompiler para o Linux: o lugar do main.cpp do projeto, que só
// funciona no Windows (janelas, caixas de erro, caminhos com barra invertida).
//
// uso: ljd ARQUIVO|PASTA SAÍDA     cada bytecode de LuaJIT vira um .lua em SAÍDA
#include "main.h"

#include <filesystem>
#include <fstream>
#include <pthread.h>

namespace fs = std::filesystem;

struct Error {
	std::string mensagem, funcao;
	uint32_t linha;
};

void print(const std::string&) {}
void print_progress_bar(const double&, const double&) {}
void erase_progress_bar() {}

void assert(const bool& certo, const std::string& mensagem, const std::string&, const std::string& funcao, const std::string&, const uint32_t& linha) {
	if (!certo) throw Error{mensagem, funcao, linha};
}

std::string byte_to_string(const uint8_t& b) {
	char t[8];
	snprintf(t, sizeof t, "0x%02X", b);
	return t;
}

static fs::path entrada, saida;
static int feitos = 0, falhas = 0;

static void um(const fs::path& arq, const fs::path& rel) {
	char marca[3] = {};
	std::ifstream(arq, std::ios::binary).read(marca, 3);
	if (memcmp(marca, "\x1bLJ", 3)) return;
	fs::path dest = saida / rel;
	dest.replace_extension(".lua");
	fs::create_directories(dest.parent_path());
	try {
		Bytecode bytecode(arq.string());
		Ast ast(bytecode, false, false);
		Lua lua(bytecode, ast, dest.string(), true, false, false);
		bytecode();
		ast();
		lua();
		feitos++;
	} catch (const Error& e) {
		falhas++;
		fprintf(stderr, "%s: %s (%s:%u)\n", rel.c_str(), e.mensagem.c_str(), e.funcao.c_str(), e.linha);
		std::error_code ec;
		fs::remove(dest, ec);
	}
}

static void* tudo(void*) {
	if (!fs::is_directory(entrada)) um(entrada, entrada.filename());
	else for (const auto& e : fs::recursive_directory_iterator(entrada))
		if (e.is_regular_file()) um(e.path(), fs::relative(e.path(), entrada));
	return nullptr;
}

int main(int argc, char** argv) {
	if (argc != 3) return fprintf(stderr, "uso: ljd ARQUIVO|PASTA SAIDA\n"), 2;
	entrada = argv[1], saida = argv[2];
	if (!fs::exists(entrada)) return fprintf(stderr, "não achei %s\n", argv[1]), 2;
	// O original reserva 256 MB de pilha: a árvore de uma função grande é funda.
	pthread_attr_t a;
	pthread_attr_init(&a);
	pthread_attr_setstacksize(&a, 256u << 20);
	pthread_t t;
	if (pthread_create(&t, &a, tudo, nullptr)) return fprintf(stderr, "sem memória para a pilha\n"), 1;
	pthread_join(t, nullptr);
	printf("%d scripts legíveis, %d com erro\n", feitos, falhas);
	return feitos ? 0 : 1;
}
