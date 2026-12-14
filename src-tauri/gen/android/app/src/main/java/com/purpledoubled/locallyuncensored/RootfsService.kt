package com.purpledoubled.locallyuncensored

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.StatFs
import android.provider.OpenableColumns
import android.system.ErrnoException
import android.system.Os
import android.util.Log
import com.github.luben.zstd.ZstdInputStream
import org.apache.commons.compress.archivers.tar.TarArchiveEntry
import org.apache.commons.compress.archivers.tar.TarArchiveInputStream
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.File
import java.io.FileOutputStream
import java.io.FilterInputStream
import java.io.IOException
import java.io.InputStream
import java.io.SequenceInputStream
import java.util.Collections
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Trecompi Studio: extrai o Debian ARM64 embarcado no primeiro boot.
 *
 * Os blocos `assets/rootfs/trecompi.zst.00 … NN` são um único arquivo
 * `tar | zstd` fatiado. Eles são lidos em sequência ([SequenceInputStream]),
 * descomprimidos ([ZstdInputStream]) e desempacotados ([TarArchiveInputStream])
 * direto para `filesDir/rootfs/`, num único fluxo: nada é copiado para um
 * arquivo intermediário. É o equivalente de `cat chunks | zstd -dc | tar -x`
 * sem depender de binários que o Android não tem.
 *
 * `filesDir/rootfs.version` só é gravado no fim. Sem ele (extração cortada,
 * app morto no meio) a próxima partida apaga o que ficou e começa de novo.
 * O progresso vai para `filesDir/rootfs.progress` (JSON), que o Rust lê em
 * `rootfs_status`, e para a notificação.
 *
 * Com [ACTION_IMPORT_FULL] o serviço instala a bancada completa a partir das
 * partes que a pessoa baixou da release: confere cada uma pelo sha256 do
 * manifesto, extrai em `rootfs.new` e só então troca de rootfs
 * ([RootfsImport.settle]). Até a troca o rootfs atual segue intacto; uma
 * falha só apaga o `rootfs.new`.
 */
class RootfsService : Service() {

  companion object {
    private const val TAG = "TrecompiRootfs"
    private const val CHANNEL = "trecompi-rootfs"
    private const val NOTIFICATION_ID = 0x7EC0
    private const val ASSET_DIR = "rootfs"
    private const val CHUNK_PREFIX = "trecompi.zst."
    private const val VERSION_ASSET = "rootfs/trecompi.version"
    /** Depois disto, uma versão que falhou só é tentada de novo com outro APK. */
    private const val MAX_ATTEMPTS = 3
    /**
     * Mandada pelo plugin lu-native (rootfsImportFull), que acha este serviço
     * pelo fim do nome, com as Uris escolhidas no ClipData e leitura persistente.
     */
    const val ACTION_IMPORT_FULL = "trecompi.rootfs.IMPORT_FULL"
    private val running = AtomicBoolean(false)

    fun rootfsDir(ctx: Context) = File(ctx.filesDir, "rootfs")
    fun versionFile(ctx: Context) = File(ctx.filesDir, "rootfs.version")
    fun progressFile(ctx: Context) = File(ctx.filesDir, "rootfs.progress")
    /** `<versão>\n<tentativas>` das extrações que falharam. */
    fun failedFile(ctx: Context) = File(ctx.filesDir, "rootfs.failed")

    /** Os blocos do APK, em ordem numérica de sufixo (.00, .01 … .99, .100). */
    fun chunkNames(ctx: Context): List<String> =
      (ctx.assets.list(ASSET_DIR) ?: emptyArray())
        .filter { it.startsWith(CHUNK_PREFIX) && it.removePrefix(CHUNK_PREFIX).all(Char::isDigit) }
        .sortedBy { it.removePrefix(CHUNK_PREFIX).toInt() }

    /** Versão do rootfs que está no APK: `rootfs/trecompi.version`, ou o versionCode. */
    fun bundledVersion(ctx: Context): String =
      try {
        ctx.assets.open(VERSION_ASSET).bufferedReader().use { it.readText().trim() }
      } catch (_: IOException) {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
        "vc-${if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else @Suppress("DEPRECATION") info.versionCode.toLong()}"
      }

    fun layout(ctx: Context) = RootfsImport.Layout(ctx.filesDir)

    /**
     * O rootfs extraído é o do APK, ou uma bancada completa importada: essa
     * fica mesmo quando um APK novo traz outro rootfs (ela já tem tudo dele).
     */
    fun isCurrent(ctx: Context): Boolean {
      val l = layout(ctx)
      val version = RootfsImport.readTrim(l.version) ?: return false
      return (version == bundledVersion(ctx) || version == RootfsImport.readTrim(l.full)) && hasEnv(l.root)
    }

    /**
     * `usr/bin/env` presente sem seguir links: um link absoluto do Debian
     * resolvido no Android apontaria para fora do rootfs.
     */
    fun hasEnv(root: File): Boolean = RootfsImport.hasEnv(root)

    /** O `rootfs.progress` é de uma importação que não chegou ao fim. */
    private fun importInProgress(ctx: Context): JSONObject? {
      val json = try {
        JSONObject(progressFile(ctx).readText())
      } catch (_: Exception) {
        return null
      }
      val state = json.optString("state")
      return json.takeIf { it.optString("kind") == "import" && state != "done" && state != "error" }
    }

    /**
     * Só no processo do serviço e com nada rodando nele: aí um
     * `rootfs.progress` de importação ainda no meio é de um serviço que
     * morreu. Vira "done" se aquela versão ficou instalada (a troca é retomada
     * na partida), ou erro, para a tela não esperar para sempre.
     */
    private fun closeStaleImport(ctx: Context) {
      val json = importInProgress(ctx) ?: return
      val l = layout(ctx)
      val installed = l.isFull() && RootfsImport.readTrim(l.version) == json.optString("version")
      json.put("state", if (installed) "done" else "error")
      if (!installed) json.put("error", "a importação foi interrompida (o app foi fechado no meio): escolha as partes de novo")
      try {
        val tmp = File(ctx.filesDir, "rootfs.progress.tmp")
        tmp.writeText(json.toString())
        tmp.renameTo(progressFile(ctx))
      } catch (e: IOException) {
        Log.w(TAG, "progresso: ${e.message}")
      }
    }

    /** Tentativas que já falharam com a versão `version`. */
    fun failedAttempts(ctx: Context, version: String): Int =
      try {
        val lines = failedFile(ctx).readLines()
        if (lines.firstOrNull()?.trim() == version) lines.getOrNull(1)?.trim()?.toIntOrNull() ?: 1 else 0
      } catch (_: IOException) {
        0
      }

    /**
     * Chamado pela MainActivity: só sobe o serviço se houver o que extrair, uma
     * troca de rootfs que não terminou ou uma importação a conferir. O serviço
     * roda no processo `:rootfs`, então daqui não se sabe se ele está ocupado:
     * se estiver, o pedido chega a ele e é ignorado.
     */
    fun startIfNeeded(ctx: Context) {
      if (running.get()) return
      // Uma falha que se repete (rootfs malformado, sem espaço) não pode
      // custar minutos de CPU e bateria a cada abertura do app.
      val extract = !isCurrent(ctx) && chunkNames(ctx).isNotEmpty() &&
        failedAttempts(ctx, bundledVersion(ctx)) < MAX_ATTEMPTS
      if (!extract && !layout(ctx).hasLeftovers() && importInProgress(ctx) == null) return
      val intent = Intent(ctx, RootfsService::class.java)
      if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(intent) else ctx.startService(intent)
    }
  }

  private lateinit var notifications: NotificationManager
  private var lastPercent = -1
  private var lastProgressWrite = 0L
  /** Campos `kind` e `version` do `rootfs.progress`, e o texto da notificação. */
  private var progressKind = "extract"
  private var progressVersion: String? = null
  private var progressLabel = "Preparando o Linux embarcado…"
  private var progressState = "extracting"

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onCreate() {
    super.onCreate()
    notifications = getSystemService(NotificationManager::class.java)
    if (Build.VERSION.SDK_INT >= 26) {
      notifications.createNotificationChannel(
        NotificationChannel(CHANNEL, "Preparação do Linux", NotificationManager.IMPORTANCE_LOW)
      )
    }
  }

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    val import = intent?.action == ACTION_IMPORT_FULL
    // Ocupado, o aviso segue com o texto do trabalho em andamento.
    val text = when {
      running.get() -> progressLabel
      import -> "Importando a bancada completa…"
      else -> "Preparando o Linux embarcado…"
    }
    val notification = build(text, maxOf(lastPercent, 0), true)
    if (Build.VERSION.SDK_INT >= 29) {
      startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
    } else {
      startForeground(NOTIFICATION_ID, notification)
    }
    if (running.compareAndSet(false, true)) {
      val uris = if (import) clipUris(intent) else emptyList()
      Thread({ withWakeLock { if (import) runImport(uris) else runExtraction() } }, "trecompi-rootfs").start()
    } else if (import) {
      // A tela só oferece a importação com o Linux pronto, ou seja, sem
      // extração rodando; isto é a corrida rara entre as duas.
      Log.w(TAG, "importação recusada: já há uma extração em andamento")
      clipUris(intent).forEach(::releaseUri)
      refuseImport("o Linux embarcado ainda está sendo preparado: espere terminar e escolha as partes de novo")
    }
    return START_NOT_STICKY
  }

  /** Responde à tela sem mexer nos campos do trabalho que está rodando. */
  private fun refuseImport(message: String) {
    val json = JSONObject().put("kind", "import").put("state", "error").put("done", 0).put("total", 0).put("error", message)
    try {
      val tmp = File(filesDir, "rootfs.progress.refused")
      tmp.writeText(json.toString())
      tmp.renameTo(progressFile(this))
    } catch (e: IOException) {
      Log.w(TAG, "progresso: ${e.message}")
    }
  }

  private fun clipUris(intent: Intent?): List<Uri> {
    val clip = intent?.clipData ?: return listOfNotNull(intent?.data)
    return (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).uri }
  }

  /** A tela apagada não pode suspender minutos de extração no meio. */
  private fun withWakeLock(job: () -> Unit) {
    val lock = getSystemService(PowerManager::class.java)
      .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "trecompi:rootfs")
    lock.setReferenceCounted(false)
    lock.acquire(3 * 60 * 60 * 1000L)
    try {
      job()
    } finally {
      if (lock.isHeld) lock.release()
    }
  }

  /** Termina uma troca de rootfs que o app não terminou (ele morreu no meio). */
  private fun settleLeftovers() {
    val l = layout(this)
    if (!l.hasLeftovers()) return
    try {
      RootfsImport.settle(l)
    } catch (e: IOException) {
      Log.e(TAG, "troca de rootfs pendente", e)
    }
  }

  private fun runExtraction() {
    progressKind = "extract"
    progressVersion = null
    progressLabel = "Preparando o Linux embarcado…"
    progressState = "extracting"
    try {
      settleLeftovers()
      closeStaleImport(this)
      if (isCurrent(this)) return
      if (chunkNames(this).isEmpty() || failedAttempts(this, bundledVersion(this)) >= MAX_ATTEMPTS) return
      extract()
      failedFile(this).delete()
      writeProgress("done", 1, 1, null)
      finish("Linux pronto", false)
    } catch (t: Throwable) {
      Log.e(TAG, "extração falhou", t)
      val message = describe(t)
      // Um rootfs pela metade ocupa gigabytes e não serve para nada.
      versionFile(this).delete()
      RootfsImport.deleteTree(rootfsDir(this))
      recordFailure()
      writeProgress("error", 0, 0, message)
      finish("Falha ao preparar o Linux: $message", true)
    } finally {
      running.set(false)
      stopForegroundCompat()
      stopSelf()
    }
  }

  private fun extract() {
    val root = rootfsDir(this)
    val version = bundledVersion(this)
    val names = chunkNames(this)
    require(names.isNotEmpty()) { "nenhum bloco $CHUNK_PREFIX* em assets/$ASSET_DIR" }

    // Resto de uma extração anterior (ou de outra versão): apaga tudo antes.
    versionFile(this).delete()
    layout(this).full.delete()
    if (root.exists()) RootfsImport.deleteTree(root)
    check(root.mkdirs()) { "não foi possível criar ${root.path}" }

    // noCompress garante que cada bloco é armazenado sem compressão no APK,
    // então openFd funciona e dá o tamanho exato para o progresso.
    val total = names.sumOf { assetLength("$ASSET_DIR/$it") }
    val streams = names.map { assets.open("$ASSET_DIR/$it", android.content.res.AssetManager.ACCESS_STREAMING) }
    val counted = CountingStream(SequenceInputStream(Collections.enumeration(streams))) { read ->
      reportProgress(read, total)
    }
    unpack(counted, root)
    versionFile(this).writeText(version)
  }

  /**
   * `tar | zstd` de `input` em `root`, que precisa existir vazia. No fim
   * `root` tem `usr/bin/env`, `/tmp` 0777 e o ponto de montagem de /workspace.
   */
  private fun unpack(counted: InputStream, root: File) {
    val dirModes = ArrayList<Pair<File, Int>>()
    ZstdInputStream(BufferedInputStream(counted, 1 shl 20)).use { zstd ->
      TarArchiveInputStream(zstd).use { tar ->
        val buffer = ByteArray(1 shl 18)
        while (true) {
          val entry: TarArchiveEntry = tar.nextEntry ?: break
          val target = safeTarget(root, entry.name) ?: continue
          when {
            entry.isDirectory -> {
              target.mkdirs()
              dirModes.add(target to (entry.mode and 0x0FFF))
            }
            entry.isSymbolicLink -> {
              target.parentFile?.mkdirs()
              target.delete()
              Os.symlink(entry.linkName, target.path)
            }
            entry.isLink -> {
              target.parentFile?.mkdirs()
              val source = safeTarget(root, entry.linkName)
                ?: throw IOException("hardlink para fora do rootfs: ${entry.linkName}")
              hardLinkOrCopy(source, target)
            }
            entry.isFile -> {
              target.parentFile?.mkdirs()
              FileOutputStream(target).use { out ->
                while (true) {
                  val n = tar.read(buffer)
                  if (n < 0) break
                  out.write(buffer, 0, n)
                }
              }
              chmod(target, entry.mode and 0x0FFF)
            }
            // Dispositivos e FIFOs: o PRoot usa os do Android via -b /dev.
            else -> Unit
          }
        }
      }
    }
    // Modos de diretório só no fim: um diretório sem escrita (0555) aplicado
    // antes impediria criar os arquivos dentro dele.
    for ((dir, mode) in dirModes.asReversed()) chmod(dir, mode or 0x1C0) // garante rwx do dono

    unwrapSingleTopDir(root)
    if (!hasEnv(root)) {
      throw IOException("o arquivo do rootfs não tem usr/bin/env: não é um Debian (ou está dentro de mais de uma pasta)")
    }

    File(root, "tmp").apply { mkdirs(); chmod(this, 0x1FF) } // 0777
    // /workspace é montado de filesDir/workspace (fora do rootfs): sobrevive
    // a uma nova extração. Dentro do rootfs fica só o ponto de montagem.
    File(root, "workspace").mkdirs()
    File(filesDir, "workspace/.logs").mkdirs()
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Bancada completa
  // ───────────────────────────────────────────────────────────────────────────

  private fun runImport(uris: List<Uri>) {
    val l = layout(this)
    progressKind = "import"
    progressVersion = null
    progressLabel = "Importando a bancada completa…"
    progressState = "verifying"
    // A tela passa a mostrar a importação já, antes de ler o primeiro byte.
    writeProgress("verifying", 0, 0, null)
    try {
      settleLeftovers()
      val version = import(l, uris)
      writeProgress("done", 1, 1, null)
      notifications.notify(
        NOTIFICATION_ID + 1,
        build("Bancada completa $version instalada. As partes baixadas já podem ser apagadas.", 100, false),
      )
    } catch (t: Throwable) {
      Log.e(TAG, "importação falhou", t)
      val message = when {
        t is RootfsImport.ImportError -> t.message.orEmpty()
        noSpace(t) -> "o aparelho ficou sem espaço no meio da extração"
        else -> t.message ?: t.javaClass.simpleName
      }
      // Desiste da troca: o rootfs.new sai e, se o atual já tinha saído do
      // lugar, ele volta. O rootfs que funcionava continua funcionando.
      l.pending.delete()
      try {
        RootfsImport.settle(l)
      } catch (e: IOException) {
        Log.e(TAG, "desfazendo a importação", e)
      }
      writeProgress("error", 0, 0, message)
      finish("Falha ao importar a bancada completa: $message", true)
    } finally {
      uris.forEach(::releaseUri)
      running.set(false)
      stopForegroundCompat()
      stopSelf()
    }
  }

  /** Confere, extrai e troca. Devolve a versão instalada. */
  private fun import(l: RootfsImport.Layout, uris: List<Uri>): String {
    if (uris.isEmpty()) throw RootfsImport.ImportError("nenhum arquivo escolhido")
    val picked = uris.map { RootfsImport.Picked(it, displayName(it), size(it)) }

    val manifests = picked.mapNotNull { p -> readManifest(p)?.let { p to it } }
    if (manifests.isEmpty()) {
      throw RootfsImport.ImportError(
        "nenhum manifesto entre os arquivos escolhidos: escolha também o …-full.manifest.json da release, junto com as partes"
      )
    }
    if (manifests.map { it.second.version }.toSet().size > 1) {
      throw RootfsImport.ImportError("há manifestos de mais de uma versão: escolha só os arquivos de uma release")
    }
    val (manifestFile, manifest) = manifests.first()
    RootfsImport.validate(manifest)
    progressVersion = manifest.version
    if (RootfsImport.readTrim(l.version) == manifest.version && l.isFull()) return manifest.version

    val free = StatFs(filesDir.path).availableBytes
    val need = RootfsImport.spaceNeeded(manifest)
    if (free < need) {
      throw RootfsImport.ImportError(
        "falta espaço: a bancada completa precisa de ${RootfsImport.mib(need)} livres e há ${RootfsImport.mib(free)}. " +
          "As partes baixadas continuam necessárias até o fim da importação."
      )
    }

    // sha256 de cada arquivo que pode ser parte. Os nomes não contam.
    progressLabel = "Conferindo as partes da bancada completa…"
    progressState = "verifying"
    val candidates = RootfsImport.candidates(manifest, picked, manifestFile).sortedBy { it.name }
    val total = candidates.sumOf { maxOf(it.size, 0L) }
    val hashes = LinkedHashMap<RootfsImport.Picked<Uri>, String>()
    val wanted = manifest.parts.map { it.sha256.lowercase() }.toMutableSet()
    var base = 0L
    for (c in candidates) {
      if (wanted.isEmpty()) break
      val sha = open(c.handle).use { RootfsImport.sha256(it) { read -> reportProgress(base + read, total) } }
      hashes[c] = sha
      wanted.remove(sha)
      base += maxOf(c.size, 0L)
    }
    val ordered = RootfsImport.match(manifest, hashes)

    progressLabel = "Extraindo a bancada completa…"
    progressState = "extracting"
    lastPercent = -1
    if (l.fresh.exists()) RootfsImport.deleteTree(l.fresh)
    check(l.fresh.mkdirs()) { "não foi possível criar ${l.fresh.path}" }
    val parts = ordered.iterator()
    val sequence = SequenceInputStream(object : java.util.Enumeration<InputStream> {
      override fun hasMoreElements() = parts.hasNext()
      // Uma parte aberta por vez: a SequenceInputStream fecha cada uma no fim.
      override fun nextElement(): InputStream = open(parts.next().second.handle)
    })
    val counted = CountingStream(sequence) { read -> reportProgress(read, manifest.bytes) }
    unpack(counted, l.fresh)

    // A partir daqui a troca é retomada mesmo que o app morra.
    progressLabel = "Instalando a bancada completa…"
    l.pending.writeText(manifest.version)
    RootfsImport.settle(l) { step ->
      progressState = step
      writeProgress(step, 0, 0, null)
    }
    if (!l.isFull()) throw IOException("a troca de rootfs não terminou")
    return manifest.version
  }

  /** O manifesto da bancada completa, ou `null` se o arquivo não é um. */
  private fun readManifest(p: RootfsImport.Picked<Uri>): RootfsImport.Manifest? {
    if (p.size > RootfsImport.MANIFEST_MAX) return null
    if (p.size < 0 && !p.name.endsWith(".json")) return null
    val bytes = try {
      open(p.handle).use { input ->
        val data = input.readNBytesCompat((RootfsImport.MANIFEST_MAX + 1).toInt())
        if (data.size > RootfsImport.MANIFEST_MAX) return null
        data
      }
    } catch (e: IOException) {
      Log.w(TAG, "lendo ${p.name}: ${e.message}")
      return null
    }
    val json = try {
      JSONObject(String(bytes, Charsets.UTF_8))
    } catch (_: org.json.JSONException) {
      return null
    }
    if (json.optString("kind") != RootfsImport.KIND) return null
    val format = json.optInt("format", 0)
    if (format != 1) {
      throw RootfsImport.ImportError("manifesto de formato $format, que esta versão do app não conhece: atualize o app")
    }
    val parts = json.optJSONArray("parts") ?: throw RootfsImport.ImportError("manifesto sem a lista de partes")
    return RootfsImport.Manifest(
      version = json.optString("version"),
      bytes = json.optLong("bytes", -1),
      uncompressedBytes = json.optLong("uncompressed_bytes", -1),
      parts = (0 until parts.length()).map { i ->
        val o = parts.getJSONObject(i)
        RootfsImport.Part(o.optString("name"), o.optLong("bytes", -1), o.optString("sha256"))
      },
    )
  }

  private fun open(uri: Uri): InputStream =
    contentResolver.openInputStream(uri)?.let { BufferedInputStream(it, 1 shl 20) }
      ?: throw IOException("não foi possível abrir $uri")

  private fun displayName(uri: Uri): String = query(uri, OpenableColumns.DISPLAY_NAME)?.toString()
    ?: uri.lastPathSegment?.substringAfterLast('/')
    ?: uri.toString()

  private fun size(uri: Uri): Long = (query(uri, OpenableColumns.SIZE) as? Long) ?: -1L

  private fun query(uri: Uri, column: String): Any? =
    try {
      contentResolver.query(uri, arrayOf(column), null, null, null)?.use { c ->
        if (!c.moveToFirst() || c.isNull(0)) {
          null
        } else if (column == OpenableColumns.SIZE) {
          c.getLong(0)
        } else {
          c.getString(0)
        }
      }
    } catch (e: RuntimeException) {
      Log.w(TAG, "consulta de $column em $uri: ${e.message}")
      null
    }

  private fun releaseUri(uri: Uri) {
    try {
      contentResolver.releasePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
    } catch (_: SecurityException) {
    }
  }

  /** InputStream.readNBytes só existe a partir do Android 13. */
  private fun InputStream.readNBytesCompat(limit: Int): ByteArray {
    val out = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (out.size() < limit) {
      val n = read(buffer, 0, minOf(buffer.size, limit - out.size()))
      if (n < 0) break
      out.write(buffer, 0, n)
    }
    return out.toByteArray()
  }

  /**
   * Um `tar` feito com `tar -C / debian-trecompi` põe tudo dentro de uma pasta.
   * Se a raiz tem só uma pasta e é ela que tem `usr/bin/env`, o conteúdo dela
   * sobe um nível (rename, sem copiar nada).
   */
  private fun unwrapSingleTopDir(root: File) {
    if (hasEnv(root)) return
    val children = root.listFiles() ?: return
    val wrapper = children.singleOrNull() ?: return
    if (!wrapper.isDirectory || !hasEnv(wrapper)) return
    // Nome temporário antes: a pasta pode conter algo com o nome dela.
    val moved = File(root, ".unwrap-${System.nanoTime()}")
    if (!wrapper.renameTo(moved)) throw IOException("não foi possível mover ${wrapper.path}")
    for (f in moved.listFiles() ?: emptyArray()) {
      if (!f.renameTo(File(root, f.name))) throw IOException("não foi possível mover ${f.path}")
    }
    moved.delete()
  }

  /**
   * Tamanho de um bloco. Armazenado sem compressão, openFd dá o tamanho
   * exato; comprimido pelo AAPT (sufixo fora do noCompress), openFd falha e
   * available() dá o tamanho descomprimido, que é o que o stream vai ler.
   */
  private fun assetLength(path: String): Long =
    try {
      assets.openFd(path).use { it.length }
    } catch (_: IOException) {
      assets.open(path).use { it.available().toLong() }
    }

  private fun recordFailure() {
    val version = bundledVersion(this)
    val attempts = failedAttempts(this, version) + 1
    try {
      failedFile(this).writeText("$version\n$attempts\n")
    } catch (e: IOException) {
      Log.w(TAG, "rootfs.failed: ${e.message}")
    }
  }

  /** Mensagem para a pessoa; falta de espaço diz quanto o pacote ocupa. */
  private fun describe(t: Throwable): String {
    if (noSpace(t)) {
      // Já estamos tratando uma falha: medir os blocos não pode lançar outra.
      val packed = runCatching { chunkNames(this).sumOf { assetLength("$ASSET_DIR/$it") } }.getOrNull()
      val size = packed?.let { " (o Linux compactado tem ${it / (1 shl 20)} MB e extraído ocupa várias vezes isso)" }.orEmpty()
      return "sem espaço no aparelho$size"
    }
    return t.message ?: t.javaClass.simpleName
  }

  private fun noSpace(t: Throwable): Boolean {
    var cause: Throwable? = t
    while (cause != null) {
      val m = cause.message.orEmpty()
      if (cause is ErrnoException && cause.errno == android.system.OsConstants.ENOSPC || m.contains("ENOSPC") || m.contains("No space left")) return true
      cause = cause.cause
    }
    return false
  }

  /**
   * Destino dentro do rootfs; `null` para entradas vazias. A checagem é só do
   * texto do caminho (nenhum componente `..`), sem `canonicalPath`: o Debian
   * tem links absolutos como `/var/run -> /run`, que resolvidos no Android
   * apontariam para fora do rootfs e abortariam a extração.
   */
  private fun safeTarget(root: File, name: String): File? {
    val parts = name.split('/').filter { it.isNotEmpty() && it != "." }
    if (parts.isEmpty()) return null
    if (parts.any { it == ".." }) throw IOException("entrada fora do rootfs: $name")
    return File(root, parts.joinToString("/"))
  }

  /** Hardlink quando o SELinux deixa; cópia quando não (apps sem root costumam não poder). */
  private fun hardLinkOrCopy(source: File, target: File) {
    target.delete()
    try {
      Os.link(source.path, target.path)
    } catch (_: ErrnoException) {
      source.inputStream().use { input -> FileOutputStream(target).use { input.copyTo(it, 1 shl 18) } }
      try {
        chmod(target, Os.stat(source.path).st_mode and 0x0FFF)
      } catch (_: ErrnoException) {
      }
    }
  }

  private fun chmod(f: File, mode: Int) {
    try {
      Os.chmod(f.path, mode)
    } catch (e: ErrnoException) {
      Log.w(TAG, "chmod ${f.path}: ${e.message}")
    }
  }

  private fun reportProgress(read: Long, total: Long) {
    val percent = if (total > 0) ((read * 100) / total).toInt().coerceIn(0, 100) else 0
    val now = System.currentTimeMillis()
    if (percent != lastPercent) {
      lastPercent = percent
      notifications.notify(NOTIFICATION_ID, build("$progressLabel $percent%", percent, true))
    }
    if (now - lastProgressWrite > 1000) {
      lastProgressWrite = now
      writeProgress(progressState, read, total, null)
    }
  }

  private fun writeProgress(state: String, done: Long, total: Long, error: String?) {
    val json = JSONObject()
      .put("kind", progressKind)
      .put("state", state)
      .put("done", done)
      .put("total", total)
      .put("version", progressVersion ?: bundledVersion(this))
    if (error != null) json.put("error", error)
    try {
      val tmp = File(filesDir, "rootfs.progress.tmp")
      tmp.writeText(json.toString())
      tmp.renameTo(progressFile(this))
    } catch (e: IOException) {
      Log.w(TAG, "progresso: ${e.message}")
    }
  }

  private fun build(text: String, percent: Int, ongoing: Boolean): Notification {
    val b = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(this, CHANNEL) else @Suppress("DEPRECATION") Notification.Builder(this)
    return b.setSmallIcon(R.mipmap.ic_launcher)
      .setContentTitle("Trecompi Studio")
      .setContentText(text)
      .setOngoing(ongoing)
      .setOnlyAlertOnce(true)
      .apply { if (ongoing) setProgress(100, percent, percent == 0) }
      .build()
  }

  /** Só uma falha deixa aviso; o sucesso aparece no próprio app. */
  private fun finish(text: String, error: Boolean) {
    if (error) notifications.notify(NOTIFICATION_ID + 1, build(text, 100, false))
  }

  private fun stopForegroundCompat() {
    if (Build.VERSION.SDK_INT >= 24) stopForeground(STOP_FOREGROUND_REMOVE) else @Suppress("DEPRECATION") stopForeground(true)
  }

  /** Conta os bytes comprimidos lidos, para o progresso. */
  private class CountingStream(input: InputStream, private val onRead: (Long) -> Unit) : FilterInputStream(input) {
    private var count = 0L

    override fun read(): Int {
      val b = super.read()
      if (b >= 0) onRead(++count)
      return b
    }

    override fun read(b: ByteArray, off: Int, len: Int): Int {
      val n = super.read(b, off, len)
      if (n > 0) {
        count += n
        onRead(count)
      }
      return n
    }
  }
}
