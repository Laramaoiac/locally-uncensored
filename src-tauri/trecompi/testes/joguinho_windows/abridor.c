// O programa pequeno que fica na raiz, como nos jogos em Unreal: só chama o jogo que está lá dentro.
#include <windows.h>
#include <stdio.h>

static void recurso(int id, wchar_t *para, int max) {
    HRSRC r = FindResourceW(NULL, MAKEINTRESOURCEW(id), (LPCWSTR) RT_RCDATA);
    para[0] = 0;
    if (r) lstrcpynW(para, (const wchar_t *) LockResource(LoadResource(NULL, r)), max);
}

int WINAPI wWinMain(HINSTANCE eu, HINSTANCE antes, PWSTR linha, int como) {
    (void) eu; (void) antes; (void) como;
    wchar_t raiz[MAX_PATH], dentro[MAX_PATH], nome[MAX_PATH], tudo[4096];
    GetModuleFileNameW(NULL, raiz, MAX_PATH);
    *wcsrchr(raiz, L'\\') = 0;
    recurso(201, dentro, MAX_PATH);
    recurso(202, nome, MAX_PATH);
    swprintf(tudo, 4096, L"\"%ls\\%ls\" %ls %ls", raiz, dentro, nome, linha);
    STARTUPINFOW s = {.cb = sizeof s};
    PROCESS_INFORMATION p;
    if (!CreateProcessW(NULL, tudo, NULL, NULL, FALSE, 0, NULL, NULL, &s, &p)) {
        MessageBoxW(NULL, tudo, L"Não achei o jogo", MB_OK);
        return 1;
    }
    DWORD fim = 0;
    WaitForSingleObject(p.hProcess, INFINITE);
    GetExitCodeProcess(p.hProcess, &fim);
    return (int) fim;
}
