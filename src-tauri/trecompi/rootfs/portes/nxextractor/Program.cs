using LibHac.Common;

namespace NxExtractor;

/// <summary>A linha de comando do NxExtractor (o projeto original é uma janela de Windows).</summary>
public static class Program
{
    private const string Uso = """
        nxextractor: extrai e converte jogos de Switch que você mesmo copiou do seu console

          nxextractor extrair BASE [--update ARQ] [--dlc ARQ]... [-o PASTA]
                      [--sem-exefs] [--sem-romfs] [--sem-nacp] [--sem-dlc]
          nxextractor converter ARQ... --para nsp|nsz|nup|nx [-o PASTA] [--nivel 1-22]
          nxextractor firmware ARQ... --alvo 11.0.0 [-o PASTA] [--manter-versao]
          nxextractor alvos

        Entradas: NSP, NSZ, XCI, XCZ, NUP e NX (e, para gerar NUP ou NX, a pasta de um jogo extraído).
        Chaves (não vêm aqui, são as do seu console): --prod prod.keys e --title title.keys, ou os
        arquivos em $SWITCH_KEYS, /workspace/.switch, ~/.switch ou na pasta atual. NUP e NX não precisam.
        """;

    public static int Main(string[] args)
    {
        if (args.Length == 0 || args[0] is "-h" or "--help" or "ajuda")
        {
            Console.WriteLine(Uso);
            return args.Length == 0 ? 2 : 0;
        }
        try
        {
            return new Comando(args).Rodar();
        }
        catch (ErroDeUso e)
        {
            Console.Error.WriteLine($"nxextractor: {e.Message}");
            return 2;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine($"nxextractor: {e.Message}");
            return 1;
        }
    }

    private sealed class ErroDeUso(string m) : Exception(m);

    private sealed class Comando
    {
        private readonly string _acao;
        private readonly List<string> _arquivos = new();
        private readonly List<string> _dlc = new();
        private readonly HashSet<string> _marcas = new();
        private readonly Dictionary<string, string> _valores = new();

        public Comando(string[] args)
        {
            _acao = args[0];
            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i] == "-o" ? "--saida" : args[i];
                switch (a)
                {
                    case "--sem-exefs" or "--sem-romfs" or "--sem-nacp" or "--sem-dlc" or "--manter-versao":
                        _marcas.Add(a);
                        break;
                    case "--dlc" or "--update" or "--saida" or "--prod" or "--title" or "--para" or "--nivel" or "--alvo":
                        if (++i >= args.Length) throw new ErroDeUso($"falta o valor de {a}");
                        if (a == "--dlc") _dlc.Add(args[i]);
                        else _valores[a] = args[i];
                        break;
                    default:
                        if (a.StartsWith("--")) throw new ErroDeUso($"opção desconhecida: {a}");
                        _arquivos.Add(a);
                        break;
                }
            }
        }

        public int Rodar() => _acao switch
        {
            "extrair" => Extrair(),
            "converter" => Converter(),
            "firmware" => Firmware(),
            "alvos" => Alvos(),
            _ => throw new ErroDeUso($"comando desconhecido: {_acao} (extrair, converter, firmware, alvos)"),
        };

        private int Extrair()
        {
            string baseArq = _arquivos.FirstOrDefault();
            if (_arquivos.Count > 1) throw new ErroDeUso("um jogo base por vez; use --update e --dlc para o resto");
            string update = _valores.GetValueOrDefault("--update");
            if (baseArq == null && update == null && _dlc.Count == 0) throw new ErroDeUso("falta o arquivo do jogo");
            foreach (string a in new[] { baseArq, update }.Concat(_dlc).Where(a => a != null)) Existe(a);
            bool chaves = new[] { baseArq, update }.Concat(_dlc).Any(a => a != null && !SemChaves(a));
            using var ex = new Extractor(new ExtractOptions
            {
                ProdKeys = Chaves("--prod", "prod.keys", chaves),
                TitleKeys = Chaves("--title", "title.keys", false),
                OutputDir = Saida(),
                BaseFile = baseArq,
                UpdateFile = update,
                DlcFiles = _dlc,
                ExeFs = !_marcas.Contains("--sem-exefs"),
                RomFs = !_marcas.Contains("--sem-romfs"),
                Nacp = !_marcas.Contains("--sem-nacp"),
                DlcRomFs = !_marcas.Contains("--sem-dlc"),
            }, Linha, new Progresso());
            ex.Run();
            // O nxformat escreve avisos com "[!]"; quando falha de verdade, lança uma exceção.
            return _avisos > 0 && !NxFormat.IsNx(baseArq ?? "") ? 1 : 0;
        }

        private int Converter()
        {
            string para = _valores.GetValueOrDefault("--para") ?? throw new ErroDeUso("falta --para nsp|nsz|nup|nx");
            if (!Enum.TryParse(para, true, out ConvertTarget alvo) || !Enum.IsDefined(alvo))
                throw new ErroDeUso($"--para {para}: use nsp, nsz, nup ou nx");
            return PorArquivo(alvo is ConvertTarget.Nsp or ConvertTarget.Nsz, prod =>
            {
                var c = new Converter(prod, Chaves("--title", "title.keys", false), Linha, new Progresso());
                if (_valores.TryGetValue("--nivel", out string n))
                    c.Level = int.TryParse(n, out int v) && v is >= 1 and <= 22 ? v : throw new ErroDeUso("--nivel vai de 1 a 22");
                return (a, saida) => c.Convert(a, saida, alvo);
            });
        }

        private int Firmware()
        {
            string alvo = _valores.GetValueOrDefault("--alvo") ?? throw new ErroDeUso("falta --alvo (veja: nxextractor alvos)");
            int gen = KeyGen(alvo);
            return PorArquivo(true, prod =>
            {
                var p = new FirmwarePatcher(prod, Chaves("--title", "title.keys", false), Linha, new Progresso())
                {
                    TargetKeyGen = gen,
                    PatchRequiredSystemVersion = !_marcas.Contains("--manter-versao"),
                };
                return p.Patch;
            });
        }

        private static int Alvos()
        {
            Console.WriteLine("geração  primeiro firmware");
            foreach (var (gen, fw) in FirmwarePatcher.Targets) Console.WriteLine($"{gen,7}  {fw}");
            return 0;
        }

        /// <summary>A geração de chaves mais nova que o firmware pedido entende.</summary>
        private static int KeyGen(string alvo)
        {
            if (int.TryParse(alvo, out int n) && FirmwarePatcher.Targets.Any(t => t.KeyGen == n)) return n;
            uint versao;
            try { versao = FirmwarePatcher.EncodeVersion(alvo); }
            catch (Exception) { throw new ErroDeUso($"--alvo {alvo}: escreva o firmware (11.0.0) ou a geração (veja: nxextractor alvos)"); }
            return FirmwarePatcher.Targets.Where(t => FirmwarePatcher.EncodeVersion(t.Firmware) <= versao)
                .Select(t => t.KeyGen).DefaultIfEmpty(0).Max();
        }

        private int PorArquivo(bool precisaDeChaves, Func<string, Action<string, string>> preparar)
        {
            if (_arquivos.Count == 0) throw new ErroDeUso("falta o arquivo");
            foreach (string a in _arquivos) Existe(a);
            var rodar = preparar(Chaves("--prod", "prod.keys", precisaDeChaves));
            string saida = Saida();
            foreach (string a in _arquivos)
            {
                try { rodar(a, saida); }
                catch (Exception e)
                {
                    _falhas++;
                    Console.Error.WriteLine($"[!] {Path.GetFileName(a)}: {e.Message}");
                }
            }
            return _falhas > 0 ? 1 : 0;
        }

        private int _falhas, _avisos;

        private void Linha(string s)
        {
            if (s.TrimStart().StartsWith("[!]")) _avisos++;
            Console.WriteLine(s);
        }

        private static bool SemChaves(string a) => Extractor.IsNup(a) || NxFormat.IsNx(a);

        private static void Existe(string a)
        {
            if (!File.Exists(a) && !Directory.Exists(a)) throw new ErroDeUso($"{a} não existe");
        }

        private string Saida()
        {
            string d = Path.GetFullPath(_valores.GetValueOrDefault("--saida") ?? ".");
            Directory.CreateDirectory(d);
            return d;
        }

        private string Chaves(string opcao, string nome, bool obrigatorio)
        {
            if (_valores.TryGetValue(opcao, out string dado))
                return File.Exists(dado) ? dado : throw new ErroDeUso($"{dado} não existe");
            string casa = Environment.GetEnvironmentVariable("HOME") ?? "/root";
            var pastas = new[] { Environment.GetEnvironmentVariable("SWITCH_KEYS"), "/workspace/.switch", Path.Combine(casa, ".switch"), "." };
            string achado = pastas.Where(p => !string.IsNullOrEmpty(p)).Select(p => Path.Combine(p, nome)).FirstOrDefault(File.Exists);
            if (achado == null && obrigatorio)
                throw new ErroDeUso("faltam as chaves do seu console: ponha o prod.keys em /workspace/.switch ou use --prod ARQUIVO");
            return achado ?? "";
        }
    }

    /// <summary>O andamento em linhas de 10 em 10 %, que cabem num log.</summary>
    private sealed class Progresso : IProgressReport
    {
        private readonly object _trava = new();
        private long _total, _feito;
        private int _dezena;

        public void SetTotal(long total)
        {
            lock (_trava) { _total = total; _feito = 0; _dezena = 0; }
        }

        public void Report(long value)
        {
            lock (_trava) { _feito = value; Mostrar(); }
        }

        public void ReportAdd(long value)
        {
            lock (_trava) { _feito += value; Mostrar(); }
        }

        public void LogMessage(string message) => Console.WriteLine(message);

        private void Mostrar()
        {
            if (_total <= 0) return;
            int d = (int)Math.Min(10, _feito * 10 / _total);
            if (d <= _dezena) return;
            _dezena = d;
            Console.WriteLine($"    {d * 10}%");
        }
    }
}
