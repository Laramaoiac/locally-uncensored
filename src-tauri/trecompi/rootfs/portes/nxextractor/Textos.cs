namespace NxExtractor;

/// <summary>As mensagens do núcleo em português (no lugar do Lang.cs do projeto).</summary>
public static class L
{
    public static string T(string chave) => Textos.TryGetValue(chave, out var s) ? s : chave;

    public static string F(string chave, params object[] args) =>
        Textos.TryGetValue(chave, out var s) ? string.Format(s, args) : $"{chave}: {string.Join(", ", args)}";

    private static readonly Dictionary<string, string> Textos = new()
    {
        ["badNcz"] = "NCZ inválido: falta o cabeçalho NCZSECTN",
        ["badNpdm"] = "main.npdm inválido: {0}",
        ["badNup"] = "não é um pacote NUP válido",
        ["converted"] = "convertido",
        ["errDiskSpace"] = "sem espaço em {0}: precisa de cerca de {1:0.#} GB e há {2:0.#} GB livres",
        ["errNotFolder"] = "para gerar NUP, passe a pasta do jogo extraído (com exefs/ e romfs/) ou um .nx",
        ["errOutInsideInput"] = "a pasta de saída não pode ficar dentro da pasta do jogo",
        ["fwBadMeta"] = "formato do NCA Meta não suportado",
        ["fwLogNca"] = "  {0}: keygen {1} → {2}{3}",
        ["fwLogRsv"] = "  RequiredSystemVersion {0} → {1}",
        ["fwMissingKeys"] = "o seu prod.keys não tem as chaves da geração {0}",
        ["fwNoTitleKey"] = "{0}: falta o ticket/titlekey",
        ["fwRightsRemoved"] = " (titlekey → criptografia padrão)",
        ["fwSkipNca"] = "  {0}: não é NCA3, copiado sem mudar",
        ["infoName"] = "Nome",
        ["infoVersion"] = "Versão",
        ["logCompressing"] = "  comprimindo {0} (nível {1})",
        ["logCopying"] = "  copiando {0}",
        ["logDecompressing"] = "  descomprimindo {0}",
        ["logDone"] = "pronto",
        ["logExtracting"] = "  extraindo {0} -> {1}",
        ["logGame"] = "jogo {0}",
        ["logNczDone"] = "    NCZ descomprimido ({0} MiB), cifrando as seções de novo",
        ["logNupExtracting"] = "jogo {0} v{1} (Switch 2, já decifrado)",
        ["logNupPacking"] = "  empacotando {0} título(s), {1} arquivos ({2} MiB)",
        ["logNupPkg"] = "  {0} {1} v{2}: exefs={3} romfs={4}",
        ["logNupTitle"] = "  título {0}: {1} v{2}",
        ["logNxVerify"] = "  conferindo o NX",
        ["logOpening"] = "abrindo [{0}] {1}",
        ["logPlusUpdate"] = " + atualização",
        ["noSection"] = "  [!] {0}: o NCA não tem essa seção",
        ["noSecure"] = "o XCI não tem a partição segura",
        ["nupBadFrame"] = "{0}: descomprimiu para {1} bytes, esperava {2}",
        ["nupNoConvert"] = "{0}: um NUP (Switch 2) só pode ser extraído, não convertido",
        ["nupNoGame"] = "{0}: não há exefs/ nem romfs/ (nem base/ e updates/<versão>/)",
        ["nupNoNpdm"] = "{0}: falta exefs/main.npdm, então o Title ID é desconhecido",
        ["nupReadChanged"] = "{0} mudou enquanto era lido",
        ["nxOnlyDecrypted"] = "{0}: um NX só sai de um NUP ou da pasta de um jogo extraído (NSP/XCI/NSZ são cifrados)",
        ["romfsWithUpdate"] = "RomFS (com a atualização)",
        ["tooManyFiles"] = "arquivos demais para o cabeçalho PFS0",
        ["unsafePath"] = "caminho perigoso no pacote: {0}",
        ["updateNoBase"] = "[!] atualização {0} sem o jogo base: só o ExeFS sai (o RomFS precisa do base)",
        ["kindBase"] = "base",
        ["kindUpdate"] = "atualização",
        ["kindDlc"] = "DLC",
        ["kindBaseNup"] = "base",
        ["kindUpdateNup"] = "atualização",
        ["kindAddonNup"] = "DLC",
    };
}
