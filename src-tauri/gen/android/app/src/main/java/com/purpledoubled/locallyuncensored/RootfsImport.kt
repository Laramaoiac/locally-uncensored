package com.purpledoubled.locallyuncensored

import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.FilterInputStream
import java.io.IOException
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.LinkOption
import java.security.MessageDigest

/**
 * Bancada completa: a parte da importação que não depende do Android (e por
 * isso é testada na JVM). O [RootfsService] abre os arquivos que a pessoa
 * escolheu e chama daqui.
 *
 * A bancada completa sai do `build-rootfs-arm64.sh --full` como um tar.zst
 * fatiado (`…part-00`, `…part-01`…) e um `…manifest.json` com o sha256 de cada
 * parte. Os nomes não importam: o navegador pode renomear um download
 * (`(1)`, `.bin`), e as partes inteiras têm todas o mesmo tamanho. Cada
 * arquivo escolhido é identificado pelo sha256, o que também prova que ele
 * chegou inteiro antes de qualquer coisa ser extraída.
 */
object RootfsImport {
  const val KIND = "trecompi-rootfs-full"
  /** Os complementos: o que o CI compilou por cima de uma bancada completa. */
  const val KIND_ADDONS = "trecompi-rootfs-addons"
  /** Um manifesto tem poucos KB; acima disto o arquivo nem é lido como JSON. */
  const val MANIFEST_MAX = 1L shl 20

  class Part(val name: String, val bytes: Long, val sha256: String)

  class Manifest(
    val version: String,
    val bytes: Long,
    val uncompressedBytes: Long,
    val parts: List<Part>,
  )

  /**
   * Os complementos (`build-rootfs-addons-arm64.sh`): o que mudou em relação
   * à bancada `baseVersion`. No formato 1, um tar só, extraído por cima dela
   * depois de apagar `removed` (caminhos relativos ao rootfs). No formato 2,
   * [pieces]: uma peça por etapa do addons.sh, aplicadas em ordem, e
   * [manifest] tem as partes de todas elas.
   */
  class Addons(
    val manifest: Manifest,
    val baseVersion: String,
    val removed: List<String>,
    val compiled: List<String>,
    val failed: List<String>,
    val pieces: List<Piece> = emptyList(),
    val format: Int = 1,
  )

  /**
   * Uma peça dos complementos (formato 2): o que uma etapa do addons.sh
   * mudou por cima da bancada e das peças antes dela. `sha256` é o da peça
   * inteira: com ele o app sabe se a peça instalada é a mesma.
   */
  class Piece(
    val name: String,
    val sha256: String,
    val bytes: Long,
    val uncompressedBytes: Long,
    val removed: List<String>,
    val parts: List<Part>,
  )

  /** Um arquivo escolhido: `handle` é o que o chamador usa para abri-lo (a Uri). */
  class Picked<T>(val handle: T, val name: String, val size: Long)

  class ImportError(message: String) : IOException(message)

  /**
   * As partes em ordem, cada uma com o arquivo cujo sha256 é o dela.
   * `hashes` tem o sha256 de cada arquivo escolhido (fora o manifesto).
   */
  fun <T> match(manifest: Manifest, hashes: Map<Picked<T>, String>): List<Pair<Part, Picked<T>>> {
    val bySha = hashes.entries.associate { (picked, sha) -> sha.lowercase() to picked }
    val missing = manifest.parts.filter { it.sha256.lowercase() !in bySha }
    if (missing.isNotEmpty()) {
      val names = missing.joinToString(", ") { "${it.name} (${mib(it.bytes)})" }
      val partial = hashes.keys.filter { p -> missing.any { it.bytes > p.size && p.size >= 0 && sameBase(it.name, p.name) } }
      val hint = if (partial.isNotEmpty()) " Parece que o download de ${partial.joinToString(", ") { it.name }} não terminou." else ""
      throw ImportError(
        "Falta${if (missing.size > 1) "m" else ""} $names, ou ${if (missing.size > 1) "elas estão" else "ela está"} " +
          "corrompida${if (missing.size > 1) "s" else ""}: baixe de novo e escolha todas as partes junto com o manifesto.$hint"
      )
    }
    return manifest.parts.map { it to bySha.getValue(it.sha256.lowercase()) }
  }

  /** Arquivos que podem ser partes: os de tamanho igual ao de alguma parte (ou de tamanho desconhecido). */
  fun <T> candidates(manifest: Manifest, picked: List<Picked<T>>, manifestFile: Picked<T>): List<Picked<T>> {
    val sizes = manifest.parts.map { it.bytes }.toSet()
    return picked.filter { it !== manifestFile && (it.size < 0 || it.size in sizes) }
  }

  /**
   * Bytes livres necessários. O tamanho do tar subestima o disco: cada um
   * das centenas de milhares de arquivos pequenos (.git, node_modules) ocupa
   * pelo menos um bloco. Daí o oitavo a mais, e 1 GiB de folga.
   */
  fun spaceNeeded(manifest: Manifest): Long =
    manifest.uncompressedBytes + manifest.uncompressedBytes / 8 + (1L shl 30)

  /**
   * O manifesto em `bytes`, ou `null` se aquilo não é um (outro JSON, outro
   * arquivo). Um manifesto de formato que este app não conhece é erro.
   */
  fun parseManifest(bytes: ByteArray): Manifest? {
    if (bytes.size > MANIFEST_MAX) return null
    val json = try {
      JSONObject(String(bytes, Charsets.UTF_8))
    } catch (_: JSONException) {
      return null
    }
    if (json.optString("kind") != KIND) return null
    return manifestOf(json)
  }

  /** Os complementos em `bytes`, ou `null` se aquilo não é o manifesto deles. */
  fun parseAddons(bytes: ByteArray): Addons? {
    if (bytes.size > MANIFEST_MAX) return null
    val json = try {
      JSONObject(String(bytes, Charsets.UTF_8))
    } catch (_: JSONException) {
      return null
    }
    if (json.optString("kind") != KIND_ADDONS) return null
    val compiled = strings(json, "compiled")
    val failed = strings(json, "failed")
    if (json.optInt("format", 0) == 2) {
      val list = json.optJSONArray("pieces") ?: throw ImportError("manifesto dos complementos sem a lista de peças")
      val pieces = (0 until list.length()).map { i ->
        val o = list.optJSONObject(i) ?: throw ImportError("manifesto dos complementos com a peça ${i + 1} inválida")
        val removed = strings(o, "removed")
        for (r in removed) if (relativeParts(r) == null) throw ImportError("manifesto dos complementos com um caminho inválido: $r")
        Piece(o.optString("name"), o.optString("sha256").lowercase(), o.optLong("bytes", -1), o.optLong("uncompressed_bytes", -1), removed, partsOf(o))
      }
      val manifest = Manifest(json.optString("version"), json.optLong("bytes", -1), json.optLong("uncompressed_bytes", -1), pieces.flatMap { it.parts })
      return Addons(manifest, json.optString("base_version"), emptyList(), compiled, failed, pieces, 2)
    }
    val removed = strings(json, "removed")
    for (r in removed) if (relativeParts(r) == null) throw ImportError("manifesto dos complementos com um caminho inválido: $r")
    return Addons(manifestOf(json), json.optString("base_version"), removed, compiled, failed)
  }

  private fun strings(json: JSONObject, key: String): List<String> {
    val a = json.optJSONArray(key) ?: return emptyList()
    return (0 until a.length()).map { a.optString(it) }
  }

  private fun manifestOf(json: JSONObject): Manifest {
    val format = json.optInt("format", 0)
    if (format != 1) throw ImportError("manifesto de formato $format, que esta versão do app não conhece: atualize o app")
    return Manifest(
      version = json.optString("version"),
      bytes = json.optLong("bytes", -1),
      uncompressedBytes = json.optLong("uncompressed_bytes", -1),
      parts = partsOf(json),
    )
  }

  private fun partsOf(json: JSONObject): List<Part> {
    val parts = json.optJSONArray("parts") ?: throw ImportError("manifesto sem a lista de partes")
    return (0 until parts.length()).map { i ->
      val o = parts.optJSONObject(i) ?: throw ImportError("manifesto com a parte ${i + 1} inválida")
      Part(o.optString("name"), o.optLong("bytes", -1), o.optString("sha256"))
    }
  }

  /** Nome de peça: vira nome de arquivo em `rootfs.addons.d`. */
  private val PIECE_NAME = Regex("[a-z0-9][a-z0-9_.-]{0,63}")
  private val SHA256 = Regex("[0-9a-f]{64}")

  /**
   * Recusa um manifesto de complementos que não dá para conferir: o do
   * formato 1 como o da bancada; o do formato 2 peça por peça.
   */
  fun validate(a: Addons) {
    if (a.format == 1) return validate(a.manifest)
    if (!Regex("[0-9a-f]{16}").matches(a.manifest.version)) throw ImportError("manifesto com versão inválida: ${a.manifest.version}")
    if (a.pieces.isEmpty()) throw ImportError("manifesto dos complementos sem peças")
    if (a.pieces.map { it.name }.toSet().size != a.pieces.size) throw ImportError("manifesto dos complementos com peças repetidas")
    val names = HashSet<String>()
    for (p in a.pieces) {
      if (!PIECE_NAME.matches(p.name) || !SHA256.matches(p.sha256)) throw ImportError("manifesto dos complementos com a peça ${p.name} inválida")
      if (p.parts.isEmpty() || p.uncompressedBytes < 0) throw ImportError("a peça ${p.name} não tem partes ou tamanho")
      for (part in p.parts) {
        if (!SHA256.matches(part.sha256.lowercase()) || part.bytes <= 0 || !names.add(part.name)) {
          throw ImportError("manifesto dos complementos com a parte ${part.name} inválida")
        }
      }
      if (p.parts.sumOf { it.bytes } != p.bytes) throw ImportError("as partes da peça ${p.name} não somam ${p.bytes} bytes")
    }
    if (a.pieces.sumOf { it.bytes } != a.manifest.bytes) throw ImportError("as peças do manifesto não somam ${a.manifest.bytes} bytes")
  }

  /**
   * Os componentes de um caminho relativo ao rootfs, ou `null` se ele é
   * absoluto, vazio ou tem `..`/`.`.
   */
  fun relativeParts(rel: String): List<String>? {
    if (rel.isEmpty() || rel.startsWith("/") || rel.contains('\u0000')) return null
    val parts = rel.split('/')
    if (parts.any { it.isEmpty() || it == "." || it == ".." }) return null
    return parts
  }

  /**
   * Apaga de `root` os caminhos de `removed`. Não segue links em nenhum
   * componente: um caminho que passa por um link (o Debian tem links
   * absolutos, como /var/run -> /run) fica de fora, porque no Android ele
   * apontaria para fora do rootfs. Devolve quantos foram apagados.
   */
  fun applyRemoved(root: File, removed: List<String>, keep: Set<String> = emptySet()): Int {
    val keepDirs = ancestors(keep)
    var count = 0
    for (rel in removed) {
      val target = inside(root, rel) ?: continue
      if (rel in keep || !exists(target)) continue
      if (rel in keepDirs) removeExcept(target, rel, keep, keepDirs) else deleteTree(target)
      count++
    }
    return count
  }

  /**
   * `rel` dentro de `root` sem passar por link nas pastas do caminho, ou
   * `null` se passa (no Android o link apontaria para fora do rootfs).
   */
  private fun inside(root: File, rel: String): File? {
    val parts = relativeParts(rel) ?: throw ImportError("caminho inválido na lista do que apagar: $rel")
    var dir = root
    for (name in parts.dropLast(1)) {
      dir = File(dir, name)
      if (!isRealDir(dir)) return null
    }
    return File(dir, parts.last())
  }

  /** Apaga `f` (o caminho `rel`) menos o que está em `keep`. */
  private fun removeExcept(f: File, rel: String, keep: Set<String>, keepDirs: Set<String>) {
    if (!isRealDir(f)) {
      if (rel !in keep) deleteTree(f)
      return
    }
    for (child in f.listFiles() ?: emptyArray()) {
      val r = "$rel/${child.name}"
      when {
        r in keep -> Unit
        r in keepDirs -> removeExcept(child, r, keep, keepDirs)
        else -> deleteTree(child)
      }
    }
  }

  /** As pastas acima de cada caminho de `paths` ("a/b/c" dá "a" e "a/b"). */
  private fun ancestors(paths: Collection<String>): Set<String> {
    val out = HashSet<String>()
    for (p in paths) {
      var i = p.lastIndexOf('/')
      while (i > 0) {
        if (!out.add(p.substring(0, i))) break
        i = p.lastIndexOf('/', i - 1)
      }
    }
    return out
  }

  /** `rel` ou uma pasta acima dele está em `set`. */
  fun covered(rel: String, set: Set<String>): Boolean {
    if (set.isEmpty()) return false
    var r = rel
    while (true) {
      if (r in set) return true
      val i = r.lastIndexOf('/')
      if (i <= 0) return false
      r = r.substring(0, i)
    }
  }

  /**
   * O que cada peça dos complementos (formato 2) instalou, em
   * `filesDir/rootfs.addons.d`: `<peça>.sha` (o sha256 da peça aplicada,
   * gravado só no fim) e `<peça>.files` (os arquivos e links que ela traz,
   * um por linha). `<peça>.prev` guarda os da versão anterior até a
   * limpeza: o que só ela trazia sai do rootfs.
   */
  class AddonsState(val dir: File) {
    fun sha(name: String): String? = readTrim(File(dir, "$name.sha"))

    fun files(name: String): List<String> = lines(File(dir, "$name.files"))

    fun names(): Set<String> =
      dir.listFiles()?.mapNotNull { f -> listOf(".sha", ".files", ".prev").firstOrNull { f.name.endsWith(it) }?.let { f.name.removeSuffix(it) } }
        ?.toSet() ?: emptySet()

    /** A peça vai ser reaplicada: deixa de contar como instalada e guarda a lista antiga. */
    fun begin(name: String) {
      dir.mkdirs()
      File(dir, "$name.sha").delete()
      val files = File(dir, "$name.files")
      if (!files.exists()) return
      val prev = File(dir, "$name.prev")
      write(prev, (lines(prev) + lines(files)).distinct())
      files.delete()
    }

    fun record(name: String, sha: String, files: List<String>) {
      dir.mkdirs()
      write(File(dir, "$name.files"), files)
      File(dir, "$name.sha").writeText(sha)
    }

    /** Os arquivos das versões anteriores que ainda não saíram do rootfs. */
    fun previous(): Set<String> = (dir.listFiles() ?: emptyArray()).filter { it.name.endsWith(".prev") }.flatMap { lines(it) }.toSet()

    fun forget(name: String) {
      for (ext in listOf(".sha", ".files", ".prev")) File(dir, "$name$ext").delete()
    }

    fun clearPrevious() {
      dir.listFiles()?.filter { it.name.endsWith(".prev") }?.forEach { it.delete() }
    }

    private fun lines(f: File): List<String> =
      try {
        f.readLines().filter { it.isNotEmpty() }
      } catch (_: IOException) {
        emptyList()
      }

    private fun write(f: File, lines: List<String>) {
      val tmp = File(f.path + ".tmp")
      tmp.writeText(if (lines.isEmpty()) "" else lines.joinToString("\n", postfix = "\n"))
      if (!tmp.renameTo(f)) throw IOException("não foi possível gravar ${f.path}")
    }
  }

  /** As peças que ainda não estão instaladas com o mesmo sha256, na ordem do manifesto. */
  fun piecesNeeded(state: AddonsState, a: Addons): List<Piece> = a.pieces.filter { state.sha(it.name) != it.sha256 }

  /**
   * Aplica as peças `todo` (nomes) do manifesto `a` em `root`, na ordem do
   * manifesto, como se o rootfs tivesse recebido todas as peças em
   * sequência: o que uma peça posterior, que não muda, trouxe ou apagou não é
   * tocado. `extract(peça, skip)` desempacota a peça pulando os caminhos de
   * `skip` e devolve os arquivos e links que ela traz (pulados ou não).
   *
   * No fim saem do rootfs os arquivos que só as versões anteriores das peças
   * traziam, e os das peças que saíram do manifesto. Tudo pode ser repetido:
   * uma peça só conta como instalada depois de inteira.
   */
  fun applyPieces(root: File, state: AddonsState, a: Addons, todo: Set<String>, extract: (Piece, (String) -> Boolean) -> List<String>) {
    for ((i, p) in a.pieces.withIndex()) {
      if (p.name !in todo) continue
      val later = a.pieces.drop(i + 1).filter { it.name !in todo }
      val keep = later.flatMap { state.files(it.name) }.toHashSet()
      val gone = later.flatMap { it.removed }.toHashSet()
      state.begin(p.name)
      applyRemoved(root, p.removed, keep)
      val files = extract(p) { rel -> rel in keep || covered(rel, gone) }
      state.record(p.name, p.sha256, files.distinct())
    }
    val current = a.pieces.map { it.name }.toSet()
    val obsolete = state.names() - current
    val stale = HashSet(state.previous())
    for (name in obsolete) stale += state.files(name)
    stale -= a.pieces.flatMap { state.files(it.name) }.toSet()
    for (rel in stale.sortedDescending()) {
      val f = inside(root, rel) ?: continue
      if (exists(f) && !isRealDir(f)) f.delete()
    }
    state.clearPrevious()
    obsolete.forEach(state::forget)
  }

  /** Recusa um manifesto que não dá para conferir parte por parte. */
  fun validate(m: Manifest) {
    if (!Regex("[0-9a-f]{16}").matches(m.version)) throw ImportError("manifesto com versão inválida: ${m.version}")
    if (m.parts.isEmpty()) throw ImportError("manifesto sem partes")
    if (m.uncompressedBytes <= 0) throw ImportError("manifesto sem o tamanho extraído")
    for (p in m.parts) {
      if (!Regex("[0-9a-fA-F]{64}").matches(p.sha256) || p.bytes <= 0) throw ImportError("manifesto com a parte ${p.name} inválida")
    }
    if (m.parts.sumOf { it.bytes } != m.bytes) throw ImportError("as partes do manifesto não somam ${m.bytes} bytes")
    if (m.parts.map { it.sha256.lowercase() }.toSet().size != m.parts.size) throw ImportError("manifesto com partes repetidas")
  }

  fun sha256(input: InputStream, onRead: (Long) -> Unit = {}): String {
    val md = MessageDigest.getInstance("SHA-256")
    val buffer = ByteArray(1 shl 20)
    var total = 0L
    while (true) {
      val n = input.read(buffer)
      if (n < 0) break
      md.update(buffer, 0, n)
      total += n
      onRead(total)
    }
    return md.digest().joinToString("") { "%02x".format(it) }
  }

  /**
   * Leva para `fresh` o que existe em `old` e não existe em `fresh`. Com
   * `recursive`, entra nas pastas que existem nos dois (sem seguir links);
   * sem, só olha o primeiro nível. Nada que veio no rootfs novo é trocado.
   * Tudo é rename dentro do mesmo sistema de arquivos: não copia nada.
   * Devolve os caminhos movidos, relativos a `old`.
   */
  fun carryOver(old: File, fresh: File, recursive: Boolean, prefix: String = ""): List<String> {
    if (!isRealDir(old)) return emptyList()
    if (!exists(fresh)) {
      fresh.parentFile?.mkdirs()
      return if (old.renameTo(fresh)) listOf(prefix.trimEnd('/').ifEmpty { "." }) else throw IOException("não foi possível mover ${old.path}")
    }
    if (!isRealDir(fresh)) return emptyList()
    val moved = ArrayList<String>()
    for (child in old.listFiles()?.sortedBy { it.name } ?: emptyList()) {
      val target = File(fresh, child.name)
      val rel = prefix + child.name
      if (!exists(target)) {
        if (!child.renameTo(target)) throw IOException("não foi possível mover ${child.path} para ${target.path}")
        moved.add(rel)
      } else if (recursive && isRealDir(child) && isRealDir(target)) {
        moved.addAll(carryOver(child, target, true, "$rel/"))
      }
    }
    return moved
  }

  /** Os arquivos em `filesDir` que a importação usa. */
  class Layout(val dir: File) {
    val root = File(dir, "rootfs")
    val fresh = File(dir, "rootfs.new")
    val version = File(dir, "rootfs.version")
    /** Versão da bancada completa instalada; com ela o rootfs do APK não a substitui. */
    val full = File(dir, "rootfs.full")
    /** Versão de um `rootfs.new` já extraído inteiro: a troca está em andamento. */
    val pending = File(dir, "rootfs.import")
    /** Versão dos complementos aplicados por cima da bancada completa instalada. */
    val addons = File(dir, "rootfs.addons")
    /** Versão dos complementos sendo aplicados: sem o fim, eles ficaram pela metade. */
    val addonsPending = File(dir, "rootfs.addons.pending")
    /** O que cada peça dos complementos instalou ([AddonsState]). */
    val addonsState = AddonsState(File(dir, "rootfs.addons.d"))

    fun olds(): List<File> = dir.listFiles()?.filter { it.name.startsWith("rootfs.old-") }?.sortedBy { it.name } ?: emptyList()

    fun hasLeftovers(): Boolean = exists(fresh) || pending.exists() || olds().isNotEmpty()

    fun isFull(): Boolean = readTrim(full)?.let { it == readTrim(version) } == true && hasEnv(root)
  }

  /** O que volta do rootfs antigo para o novo, e se entra nas subpastas. */
  val CARRY = listOf("opt/workbench" to false, "root" to true, "home" to true)

  /**
   * Termina a troca de rootfs, ou a desfaz. É o fim de uma importação e também
   * o que roda na partida seguinte se o app morreu no meio dela, por isso
   * tudo aqui pode ser repetido.
   *
   * Com `rootfs.import` e um `rootfs.new` inteiro, o rootfs atual vira
   * `rootfs.old-<hora>` e o novo toma o lugar dele. Com o novo no lugar, o
   * que a pessoa tinha no antigo ([CARRY]) passa para ele e o antigo é
   * apagado. Sem rootfs utilizável, o antigo volta para o lugar.
   */
  fun settle(l: Layout, onStep: (String) -> Unit = {}) {
    val pending = readTrim(l.pending)
    if (pending != null && hasEnv(l.fresh)) {
      if (exists(l.root)) rename(l.root, File(l.dir, "rootfs.old-${System.currentTimeMillis()}"))
      rename(l.fresh, l.root)
    }
    if (pending != null && !exists(l.fresh) && hasEnv(l.root)) {
      // Bancada nova: os complementos eram da anterior.
      l.addons.delete()
      l.addonsPending.delete()
      deleteTree(l.addonsState.dir)
      l.full.writeText(pending)
      l.version.writeText(pending)
    }
    l.pending.delete()
    if (exists(l.fresh)) {
      onStep("cleaning")
      deleteTree(l.fresh)
    }
    val olds = l.olds()
    if (olds.isEmpty()) return
    if (hasEnv(l.root)) {
      onStep("merging")
      for (old in olds) for ((rel, recursive) in CARRY) carryOver(File(old, rel), File(l.root, rel), recursive, "$rel/")
      onStep("cleaning")
      olds.forEach { deleteTree(it) }
    } else {
      if (exists(l.root)) deleteTree(l.root)
      rename(olds.last(), l.root)
      olds.dropLast(1).forEach { deleteTree(it) }
    }
  }

  /** `usr/bin/env` presente, sem seguir links (um link absoluto do Debian apontaria para fora). */
  fun hasEnv(root: File): Boolean = Files.exists(File(root, "usr/bin/env").toPath(), LinkOption.NOFOLLOW_LINKS)

  /** Apaga sem seguir links e dando ao dono a permissão que uma pasta 0555 negaria. */
  fun deleteTree(f: File) {
    if (!isLink(f) && f.isDirectory) {
      f.setReadable(true, true)
      f.setWritable(true, true)
      f.setExecutable(true, true)
      f.listFiles()?.forEach { deleteTree(it) }
    }
    f.delete()
  }

  fun readTrim(f: File): String? =
    try {
      f.readText().trim().ifEmpty { null }
    } catch (_: IOException) {
      null
    }

  fun exists(f: File): Boolean = Files.exists(f.toPath(), LinkOption.NOFOLLOW_LINKS)

  private fun rename(from: File, to: File) {
    if (!from.renameTo(to)) throw IOException("não foi possível mover ${from.path} para ${to.path}")
  }

  fun isLink(f: File): Boolean = Files.isSymbolicLink(f.toPath())

  /**
   * Onde cada entrada de um tar cai em `root` (proteção contra Zip Slip). Um
   * `..` no nome é recusado, e as pastas do caminho são resolvidas como num
   * chroot: um link no meio, absoluto (`/var/run -> /run`) ou relativo, é
   * seguido dentro de `root`, nunca no Android. Assim nenhuma entrada grava
   * fora do rootfs, nem através de um link que o próprio pacote criou antes.
   *
   * As pastas já resolvidas ficam guardadas; quem cria ou apaga um link ou
   * uma pasta chama [changed].
   */
  class Targets(private val root: File) {
    private val dirs = HashMap<String, File>()

    /** O destino de `name`, ou `null` para uma entrada sem nome (`./`). */
    fun of(name: String): File? {
      val parts = name.split('/').filter { it.isNotEmpty() && it != "." }
      if (parts.isEmpty()) return null
      if (parts.any { it == ".." }) throw IOException("entrada fora do rootfs: $name")
      if (parts.size == 1) return File(root, parts[0])
      val key = parts.subList(0, parts.size - 1).joinToString("/")
      val dir = dirs.getOrPut(key) { resolve(parts.subList(0, parts.size - 1), name) }
      return File(dir, parts.last())
    }

    fun changed() = dirs.clear()

    private fun resolve(path: List<String>, name: String): File {
      val done = ArrayList<String>()
      val pending = ArrayDeque(path)
      var hops = 0
      while (pending.isNotEmpty()) {
        val part = pending.removeFirst()
        if (part.isEmpty() || part == ".") continue
        if (part == "..") {
          if (done.isNotEmpty()) done.removeAt(done.size - 1)
          continue
        }
        val here = File(root, (done + part).joinToString("/"))
        if (isLink(here)) {
          if (++hops > MAX_LINKS) throw IOException("links demais no caminho de $name")
          val link = Files.readSymbolicLink(here.toPath()).toString()
          if (link.startsWith("/")) done.clear()
          link.split('/').asReversed().forEach { pending.addFirst(it) }
        } else {
          done.add(part)
        }
      }
      return if (done.isEmpty()) root else File(root, done.joinToString("/"))
    }
  }

  /** Como o Linux (ELOOP): mais que isso num caminho é um ciclo. */
  private const val MAX_LINKS = 40

  /**
   * O tar descomprimido, que não pode passar de `max` bytes: o manifesto diz
   * o tamanho exato (`uncompressed_bytes`), e um pacote que extrai mais que
   * isso (uma bomba de descompressão) para aqui, antes de encher o aparelho.
   */
  class Limited(input: InputStream, private val max: Long) : FilterInputStream(input) {
    private var count = 0L

    override fun read(): Int {
      val b = super.read()
      if (b >= 0) add(1)
      return b
    }

    override fun read(b: ByteArray, off: Int, len: Int): Int {
      val n = super.read(b, off, len)
      if (n > 0) add(n.toLong())
      return n
    }

    override fun skip(n: Long): Long {
      val k = super.skip(n)
      if (k > 0) add(k)
      return k
    }

    private fun add(n: Long) {
      count += n
      if (count > max) throw IOException("o pacote extrai mais que os ${mib(max)} declarados no manifesto")
    }
  }

  fun isRealDir(f: File): Boolean = Files.isDirectory(f.toPath(), LinkOption.NOFOLLOW_LINKS)

  fun mib(bytes: Long): String =
    if (bytes >= (1L shl 30)) "%.1f GB".format(bytes / (1L shl 30).toDouble()) else "${bytes shr 20} MB"

  /** "nome (1).part-00", "nome.part-00.bin" e "nome.part-00" são o mesmo download. */
  private fun sameBase(a: String, b: String): Boolean = normalize(a) == normalize(b)

  private fun normalize(name: String): String = name.replace(Regex(""" \(\d+\)"""), "").removeSuffix(".bin")
}
