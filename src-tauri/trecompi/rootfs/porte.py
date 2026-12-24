"""Triagem de um programa de Windows para o porte de verdade, que passa o x86-64 dele para C e compila para o Android.

O porte se faz num PC, com a árvore do Mewgatitos (tradutor e runtime). Aqui só se lê o cabeçalho e a tabela de
importação e se compara com o que esse runtime já tem: diz o que impede e quantas funções faltariam."""

import collections
import json
import math
import mmap
import os
import re
import struct

import provas

# O que o runtime da árvore responde no lugar do Windows, por DLL.
TEM = {
    "kernel32": """
        AcquireSRWLockExclusive AcquireSRWLockShared AddVectoredExceptionHandler AreFileApisANSI AttachConsole CancelIo CloseHandle CloseThreadpoolWork
        CompareStringA CompareStringEx CompareStringW CopyFileExW CreateDirectoryW CreateEventW CreateFileA CreateFileMappingW CreateFileW CreateMutexW
        CreatePipe CreateProcessW CreateSemaphoreW CreateThread CreateThreadpoolWork DecodePointer DeleteCriticalSection DeleteFileA DeleteFileW
        DeviceIoControl DuplicateHandle EncodePointer EnterCriticalSection EnumResourceNamesW EnumSystemLocalesW ExitProcess ExitThread FileTimeToSystemTime
        FindClose FindFirstFileExW FindFirstFileW FindNextFileW FlsAlloc FlsFree FlsGetValue FlsSetValue FlushFileBuffers FlushViewOfFile FormatMessageA
        FormatMessageW FreeEnvironmentStringsW FreeLibrary FreeLibraryAndExitThread FreeLibraryWhenCallbackReturns GetACP GetCPInfo GetCommandLineA
        GetCommandLineW GetConsoleMode GetConsoleOutputCP GetCurrentDirectoryW GetCurrentProcess GetCurrentProcessId GetCurrentThread GetCurrentThreadId
        GetDateFormatW GetDiskFreeSpaceA GetDiskFreeSpaceW GetEnvironmentStringsW GetEnvironmentVariableA GetExitCodeProcess GetExitCodeThread
        GetFileAttributesA GetFileAttributesExW GetFileAttributesW GetFileInformationByHandleEx GetFileSize GetFileSizeEx GetFileTime GetFileType
        GetFullPathNameA GetFullPathNameW GetLastError GetLocaleInfoA GetLocaleInfoEx GetLocaleInfoW GetLogicalDrives GetModuleFileNameA GetModuleFileNameW
        GetModuleHandleExW GetModuleHandleW GetNativeSystemInfo GetOEMCP GetOverlappedResult GetProcAddress GetProcessHeap GetStartupInfoW GetStdHandle
        GetStringTypeW GetSystemInfo GetSystemPowerStatus GetSystemTime GetSystemTimeAsFileTime GetTempPathA GetTempPathW GetTickCount GetTimeFormatW
        GetTimeZoneInformation GetUserDefaultLCID GlobalAlloc GlobalFree GlobalLock GlobalMemoryStatusEx GlobalSize GlobalUnlock HeapAlloc HeapCompact
        HeapCreate HeapDestroy HeapFree HeapReAlloc HeapSize HeapValidate InitOnceBeginInitialize InitOnceComplete InitializeCriticalSection
        InitializeCriticalSectionAndSpinCount InitializeCriticalSectionEx InitializeSListHead InterlockedPushEntrySList IsDebuggerPresent
        IsProcessorFeaturePresent IsValidCodePage IsValidLocale IsWow64Process LCMapStringEx LCMapStringW LeaveCriticalSection LoadLibraryA LoadLibraryExW
        LoadLibraryW LocalFree LockFile LockFileEx MapViewOfFile MoveFileExW MulDiv MultiByteToWideChar OutputDebugStringA OutputDebugStringW
        QueryPerformanceCounter QueryPerformanceFrequency RaiseException ReadConsoleW ReadFile ReleaseSRWLockExclusive ReleaseSRWLockShared ReleaseSemaphore
        RemoveDirectoryW RemoveVectoredExceptionHandler ResetEvent RtlCaptureContext RtlCaptureStackBackTrace RtlLookupFunctionEntry RtlPcToFileHeader
        RtlUnwind RtlUnwindEx RtlVirtualUnwind SetConsoleCtrlHandler SetEndOfFile SetEnvironmentVariableA SetEnvironmentVariableW SetErrorMode SetEvent
        SetFileInformationByHandle SetFilePointer SetFilePointerEx SetHandleInformation SetLastError SetNamedPipeHandleState SetStdHandle
        SetThreadExecutionState SetThreadPriority SetUnhandledExceptionFilter Sleep SleepConditionVariableSRW SubmitThreadpoolWork SystemTimeToFileTime
        SystemTimeToTzSpecificLocalTime TerminateProcess TlsAlloc TlsFree TlsGetValue TlsSetValue TryAcquireSRWLockExclusive TryEnterCriticalSection
        UnhandledExceptionFilter UnlockFile UnlockFileEx UnmapViewOfFile VerSetConditionMask VerifyVersionInfoW VirtualAlloc VirtualFree
        WaitForMultipleObjects WaitForSingleObject WaitForSingleObjectEx WaitForThreadpoolWorkCallbacks WakeAllConditionVariable WakeConditionVariable
        WideCharToMultiByte WriteConsoleW WriteFile""",
    "opengl32": """
        glActiveTexture glBindBuffer glBindFragDataLocation glBindFramebuffer glBindFramebufferEXT glBindTexture glBlitFramebuffer glBufferData
        glBufferSubData glClearDepth glCompileShader glCompressedTexImage2D glCompressedTexImage3D glCompressedTexSubImage2D glCompressedTexSubImage3D
        glCopyTexSubImage2D glCreateShader glDebugMessageCallback glDebugMessageCallbackARB glDebugMessageCallbackKHR glDepthRange glDisable glDrawBuffer
        glDrawBuffers glEnable glGetIntegerv glGetString glGetStringi glLinkProgram glMapBuffer glPointSize glPolygonMode glReadBuffer glRenderbufferStorage
        glRenderbufferStorageMultisample glScissor glShaderSource glTexBuffer glTexImage2D glTexImage3D glTexParameteri glTexStorage2D glTexStorage3D
        glTexSubImage2D glTexSubImage3D glUnmapBuffer glViewport wglGetCurrentDC wglGetProcAddress""",
    "steam_api64": """
        SteamAPI_GetHSteamUser SteamAPI_RestartAppIfNecessary SteamAPI_RunCallbacks SteamAPI_Shutdown SteamInternal_ContextInit
        SteamInternal_FindOrCreateUserInterface SteamInternal_SteamAPI_Init""",
    "shell32": "CommandLineToArgvW SHGetFolderPathW ShellExecuteA ShellExecuteW",
    "ole32": "CoCreateInstance CoInitializeEx OleInitialize",
    "advapi32": "RegOpenKeyExW RegQueryValueExW",
    "user32": "GetSystemMetrics MessageBoxA",
    "winmm": "timeBeginPeriod timeEndPeriod",
    "version": "GetFileVersionInfoSizeA",
}
TEM = {k: frozenset(v.split()) for k, v in TEM.items()}
IMPEDE = (
    (r"d3d\d+|dxgi|d3dcompiler|ddraw|dinput8?$|d2d1", "usa {0}: o runtime só desenha em OpenGL"),
    (r"vulkan-1", "usa Vulkan: o runtime só desenha em OpenGL"),
    (r"mscoree", "é .NET: o código não é x86"),
)
# Estas podem estar na pasta do jogo, mas são do Windows ou da biblioteca do C: contam como funções que faltam.
DO_WINDOWS = re.compile(r"(api|ext)-ms-|msvc|vcruntime|vcomp|ucrtbase|concrt|d3d|dx|xinput|xaudio|x3daudio|dbghelp|ntdll|kernel|user32|gdi|comctl|comdlg|sh(ell32|lwapi|core)|"
                        r"ole|rpcrt|advapi|b?crypt|ws2_|win(mm|http|inet)|imm32|uxtheme|dwm|version|setupapi|hid\.|opengl32|glu32|mf|avrt|secur32|iphlpapi|psapi|usp10", re.I)
CIFRADO = 7.3               # bits por byte: código comum fica perto de 6


class Invalido(ValueError):
    pass


def _texto(b, o):
    fim = b.find(b"\0", o, o + 512)
    if fim < 0:
        raise Invalido("nome sem fim na tabela de importação")
    return b[o:fim].decode("latin-1")


def ler(b):
    """(máquina, é DLL?, pastas de dados, seções, [(dll, [funções])], [dlls sob demanda]) de um PE."""
    try:
        o = struct.unpack_from("<I", b, 60)[0]
        if b[:2] != b"MZ" or b[o:o + 4] != b"PE\0\0":
            raise Invalido("não é um programa de Windows")
        maq, nsec, opt, carac = struct.unpack_from("<HH12xHH", b, o + 4)
        ini = o + 24
        largo = struct.unpack_from("<H", b, ini)[0] == 0x20B
        dirs = ini + (112 if largo else 96)
        nd = min(struct.unpack_from("<I", b, dirs - 4)[0], 16)
        pastas = [struct.unpack_from("<I", b, dirs + 8 * i)[0] for i in range(nd)] + [0] * (16 - nd)
        secs = []
        for i in range(nsec):
            p = ini + opt + 40 * i
            secs.append((b[p:p + 8].rstrip(b"\0").decode("latin-1"), *struct.unpack_from("<IIII", b, p + 8), struct.unpack_from("<I", b, p + 36)[0]))

        def pos(rva):
            for _, tamv, va, tam, cru, _ in secs:
                if va <= rva < va + max(tam, tamv):
                    return rva - va + cru
            raise Invalido("endereço fora das seções")
        pede, p = [], pos(pastas[1]) if pastas[1] else 0
        while p and len(pede) < 400:
            ilt, _, _, nome, iat = struct.unpack_from("<5I", b, p)
            p += 20
            if not nome:
                break
            t, funcs = pos(ilt or iat), []
            while len(funcs) < 20000:
                v = struct.unpack_from("<Q" if largo else "<I", b, t)[0]
                t += 8 if largo else 4
                if not v:
                    break
                funcs.append(f"#{v & 0xFFFF}" if v >> (63 if largo else 31) else _texto(b, pos(v) + 2))
            pede.append((_texto(b, pos(nome)), funcs))
        depois, p = [], pos(pastas[13]) if pastas[13] else 0
        while p and len(depois) < 400:
            tipo, nome = struct.unpack_from("<II", b, p)
            p += 32
            if not nome or not tipo & 1:
                break
            depois.append(_texto(b, pos(nome)))
    except (struct.error, IndexError):
        raise Invalido("cabeçalho cortado ou estragado") from None
    return maq, bool(carac & 0x2000), pastas, secs, pede, depois


def _bits(b):
    n = len(b) or 1
    return -sum(v / n * math.log2(v / n) for v in collections.Counter(b).values())


def olhar(caminho):
    """O que impede e o que falta. `ok` é: nada impede."""
    if os.path.getsize(caminho) < 64:
        raise Invalido("não é um programa de Windows")
    with open(caminho, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        maq, dll, pastas, secs, pede, depois = ler(b)
        impede = ["é uma DLL: a árvore traduz só o .exe"] if dll else []
        if maq != 0x8664:
            impede.append(f"é de {provas.MAQUINAS.get(('pe', maq), hex(maq))}: o tradutor é só para x86-64")
        if pastas[14]:
            impede.append("é .NET: o código não é x86")
        elif not pastas[3]:
            impede.append("não tem a tabela .pdata, de onde sai a lista de funções")
        for nome, _, _, tam, cru, tipo in secs:
            if tipo & 0x20000000 and tam > 4096 and _bits(b[cru:cru + min(tam, 1 << 20)]) > CIFRADO:
                impede.append(f"o código ({nome}) está cifrado ou comprimido: a tradução só leria lixo")
        sdl = b.find(b"SDL3_DYNAMIC_API") >= 0
    dlls = [d for d, _ in pede] + depois
    for e, m in IMPEDE:
        usa = sorted({os.path.splitext(d)[0] for d in dlls if re.match(e, os.path.splitext(d)[0], re.I)}, key=str.lower)
        if usa:
            impede.append(m.format(", ".join(usa)))
    # As DLLs que vieram com o programa também são x86-64, e a árvore traduz um .exe só.
    ao_lado = {n.lower() for n in os.listdir(os.path.dirname(os.path.abspath(caminho)))}
    proprias = sorted({d for d in dlls if d.lower() in ao_lado and os.path.splitext(d)[0].lower() not in TEM and not DO_WINDOWS.match(d)}, key=str.lower)
    if proprias:
        impede.append(f"depende de {', '.join(proprias[:4])}{' e outras' if len(proprias) > 4 else ''}: a árvore traduz só o .exe")
    falta = {}
    for d, funcs in pede:
        tem = TEM.get(os.path.splitext(d)[0].lower(), ())
        f = [x for x in funcs if x not in tem and not x.startswith("__CxxFrameHandler")]
        if f:
            falta.setdefault(d, []).extend(f)
    total, sem = sum(len(f) for _, f in pede), sum(map(len, falta.values()))
    return {"versao": 1, "arquivo": os.path.basename(caminho), "ok": not impede, "impede": impede, "importa": total, "faltam": sem, "falta": falta,
            "sob_demanda": depois, "sdl3_dentro": sdl}


def resumo(r):
    if r["impede"]:
        return f"não serve: {r['impede'][0]}" + (f" (e mais {len(r['impede']) - 1})" if len(r["impede"]) > 1 else "")
    if r["faltam"]:
        return f"dá para tentar: nada impede, mas o runtime só tem {r['importa'] - r['faltam']} das {r['importa']} funções que ele pede"
    return f"serve: nada impede, e o runtime já tem as {r['importa']} funções que ele pede"


def proximo(r):
    """O que fazer com um programa que passou na triagem."""
    t = "Porte de verdade: com a árvore do Mewgatitos, num PC com Linux e Docker, o código deste programa passa de x86-64 para C e compila para o Android."
    if r["faltam"]:
        t += f" Antes é preciso escrever no runtime dela as {r['faltam']} funções que faltam (porte.json tem a lista)."
    if r["arquivo"].lower() != "mewgenics.exe":
        t += " O app de Android dela é o do Mewgenics: para outro jogo, adapte nome, pacote e arquivos de dados."
    return t


def escrever(r, dest):
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    return resumo(r)
