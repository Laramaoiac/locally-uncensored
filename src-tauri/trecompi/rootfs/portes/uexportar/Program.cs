// Tira dos pacotes de um jogo da Unreal (.pak, .utoc/.ucas) o que se abre fora dela: imagens em PNG, modelos em
// glTF, sons, a lógica dos blueprints em pseudo-C++ e as propriedades de tudo em JSON. O trabalho é do CUE4Parse.
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.MappingsProvider.Usmap;
using CUE4Parse.UE4.Assets.Exports.Sound;
using CUE4Parse.UE4.Objects.Core.Misc;
using CUE4Parse.UE4.Versions;
using CUE4Parse_Conversion;
using CUE4Parse_Conversion.Exporters;
using CUE4Parse_Conversion.Options;
using CUE4Parse_Conversion.Sounds;
using Newtonsoft.Json;

const string Uso = "uso: uexportar PASTA_DOS_PAKS SAIDA [--versao 5.6] [--usmap ARQUIVO] [--chave 0x…] [--lista] [--fios N]\n     uexportar PASTA_DOS_PAKS --descobrir [--usmap ARQUIVO] [--chave 0x…]";
var soltos = new List<string>();
string? versao = null, usmap = null, chave = null;
bool lista = false, descobrir = false;
int fios = Environment.ProcessorCount;
for (var i = 0; i < args.Length; i++)
{
    string Valor() => ++i < args.Length ? args[i] : throw new ArgumentException($"falta o valor de {args[i - 1]}");
    switch (args[i])
    {
        case "--versao": versao = Valor(); break;
        case "--usmap": usmap = Valor(); break;
        case "--chave": chave = Valor(); break;
        case "--fios": fios = int.Parse(Valor()); break;
        case "--lista": lista = true; break;
        case "--descobrir": descobrir = true; break;
        case "--help" or "-h": Console.WriteLine(Uso); return 0;
        default: soltos.Add(args[i]); break;
    }
}
if (soltos.Count != (lista || descobrir ? 1 : 2)) { Console.Error.WriteLine(Uso); return 2; }

var jogo = EGame.GAME_UE5_LATEST;
if (versao != null && !Enum.TryParse("GAME_UE" + versao.Replace('.', '_'), out jogo))
{
    // Uma versão mais nova que este programa: a última que ele conhece é a que tem mais chance.
    jogo = versao.StartsWith('4') ? EGame.GAME_UE4_LATEST : EGame.GAME_UE5_LATEST;
    Console.Error.WriteLine($"não conheço a versão {versao}; vou como {jogo}");
}
DefaultFileProvider Abrir(EGame v)
{
    var p = new DefaultFileProvider(soltos[0], SearchOption.AllDirectories, new VersionContainer(v), StringComparer.OrdinalIgnoreCase) { ReadScriptData = true };
    if (usmap != null) p.MappingsContainer = new FileUsmapTypeMappingsProvider(usmap);
    p.Initialize();
    if (chave != null) p.SubmitKey(new FGuid(), new FAesKey(chave));
    p.Mount();
    p.PostMount();
    return p;
}
// Quantos objetos de uma amostra esta versão lê até o fim, sem sobra nem falta.
int Medir(EGame v)
{
    var certos = 0;
    DefaultFileProvider p;
    // Uma versão muito diferente nem monta os pacotes.
    try { p = Abrir(v); }
    catch (Exception) { return 0; }
    using var _p = p;
    foreach (var f in p.Files.Values.Where(f => f.IsUePackage).OrderBy(f => f.Size).ThenBy(f => f.Path).TakeLast(400).Where((_, i) => i % 10 == 0 || p.Files.Count < 400).Take(40))
    {
        try
        {
            var pacote = p.LoadPackage(f);
            for (var i = 0; i < pacote.ExportsLazy.Length; i++)
                try { _ = pacote.ExportsLazy[i].Value; certos++; }
                catch (Exception) { }
        }
        catch (Exception) { }
    }
    return certos;
}
if (versao == null)
{
    CUE4Parse.Globals.FatalObjectSerializationErrors = true;
    var medidas = Enumerable.Range(0, 20).Select(n => "5_" + n).Prepend("4_27").Prepend("4_26").Prepend("4_25")
        .Where(n => Enum.IsDefined(typeof(EGame), "GAME_UE" + n))
        .Select(n => (Nome: n.Replace('_', '.'), Jogo: Enum.Parse<EGame>("GAME_UE" + n))).Select(x => (x.Nome, x.Jogo, Certos: Medir(x.Jogo))).ToList();
    CUE4Parse.Globals.FatalObjectSerializationErrors = false;
    // No empate, a mais velha: o que ela lê inteiro não tem nada das mais novas.
    var melhor = medidas.MaxBy(m => m.Certos);
    if (melhor.Certos > 0)
    {
        jogo = melhor.Jogo;
        Console.WriteLine($"versao: {melhor.Nome}");
        Console.Error.WriteLine("objetos lidos numa amostra: " + string.Join(", ", medidas.Where(m => m.Certos > 0).Select(m => $"{m.Nome} ({m.Certos})")));
    }
}
if (descobrir) return 0;
var pacotes = Abrir(jogo);
if (pacotes.RequiredKeys.Count > 0 && pacotes.Files.Count == 0)
{
    Console.Error.WriteLine("os pacotes deste jogo são cifrados: falta a chave (--chave)");
    return 3;
}
if (lista)
{
    foreach (var f in pacotes.Files.Values.OrderBy(f => f.Path)) Console.WriteLine($"{f.Size}\t{f.Path}");
    return 0;
}

var saida = Path.GetFullPath(soltos[1]);
int feitos = 0, crus = 0, falhas = 0, blueprints = 0;
var motivos = new System.Collections.Concurrent.ConcurrentDictionary<string, int>();
void Falhou(string onde, Exception e)
{
    Interlocked.Increment(ref falhas);
    if (motivos.AddOrUpdate(e.GetType().Name + ": " + e.Message.Split('\n')[0], 1, (_, n) => n + 1) == 1)
        Console.Error.WriteLine($"não saiu: {onde}: {e.Message.Split('\n')[0]}");
}
string Destino(string rel)
{
    var c = Path.GetFullPath(Path.Combine(saida, rel.TrimStart('/')));
    if (!c.StartsWith(saida + Path.DirectorySeparatorChar)) throw new IOException("caminho fora da pasta de saída");
    Directory.CreateDirectory(Path.GetDirectoryName(c)!);
    return c;
}

var opcoes = new ExportOptions(meshFormat: EMeshFormat.Gltf2);
// Em levas, para um jogo grande não ficar inteiro na memória.
foreach (var leva in pacotes.Files.Values.Where(f => !f.IsUePackagePayload).OrderBy(f => f.Path).Chunk(200))
{
    var sessao = new ExportSession { MaxDegreeOfParallelism = fios };
    Parallel.ForEach(leva, new ParallelOptions { MaxDegreeOfParallelism = fios }, f =>
    {
        try
        {
            if (!f.IsUePackage)
            {
                File.WriteAllBytes(Destino(f.Path), f.Read());
                Interlocked.Increment(ref crus);
                return;
            }
            var pacote = pacotes.LoadPackage(f);
            var objetos = pacote.GetExports().ToArray();
            File.WriteAllText(Destino(f.PathWithoutExtension + ".json"), JsonConvert.SerializeObject(objetos, Formatting.Indented));
            Interlocked.Increment(ref feitos);
            foreach (var o in objetos)
            {
                if (o is USoundWave som)
                {
                    som.Decode(true, out var formato, out var dados);
                    if (dados != null) File.WriteAllBytes(Destino(f.PathWithoutExtension + "." + formato.ToLowerInvariant()), dados);
                }
                else if (o is CUE4Parse.UE4.Objects.UObject.UClass classe)
                {
                    // A lógica do blueprint, de volta em algo parecido com C++.
                    try { File.WriteAllText(Destino(f.PathWithoutExtension + ".cpp"), classe.DecompileBlueprintToPseudo()); Interlocked.Increment(ref blueprints); }
                    catch (Exception e) { Falhou(f.Path + " (blueprint)", e); }
                }
                // O mundo puxa o jogo todo atrás de si; as propriedades dele já estão no JSON.
                else if (o is not CUE4Parse.UE4.Objects.Engine.UWorld)
                {
                    try { lock (sessao) sessao.Add(o); }
                    catch (NotSupportedException) { }
                }
            }
        }
        catch (Exception e) { Falhou(f.Path, e); }
    });
    if (!sessao.HasQueuedItems) continue;
    foreach (var r in await sessao.RunAsync(saida, opcoes))
        if (!r.Success) Falhou(r.ObjectPath, r.Error ?? new Exception("sem motivo"));
}
Console.WriteLine($"{feitos} pacotes, {blueprints} blueprints e {crus} arquivos soltos; {falhas} falhas");
return feitos + crus > 0 ? 0 : 1;
