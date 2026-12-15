package com.purpledoubled.locallyuncensored

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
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
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.File
import java.io.FileInputStream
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
 *
 * Com [ACTION_DOWNLOAD_FULL] é o mesmo, mas as partes vêm direto da release
 * do CI ([RootfsDownload]), com o token do GitHub que o plugin tira do cofre.
 * Ficam em `filesDir/rootfs-download/<versão>/` até a instalação terminar:
 * uma queda de rede ou um [ACTION_CANCEL] não perde o que já veio.
 *
 * Com [ACTION_DOWNLOAD_ADDONS] vêm os complementos: o que o CI compilou por
 * cima da bancada completa (os repositórios que ela trazia só como código).
 * Eles só valem para a bancada de que foram feitos (`base_version`); o
 * serviço apaga o que o pacote lista em `removed` e extrai o resto por cima
 * do rootfs em uso, sem troca. `rootfs.addons` guarda a versão aplicada.
 * Em peças (manifesto de formato 2), só baixa e aplica as peças que mudaram
 * ([RootfsImport.applyPieces]). [EXTRA_MODE] separa as duas metades: o app
 * baixa sozinho no Wi-Fi (`download`, que para se a rede virar de dados
 * móveis) e instala depois, com o Linux livre (`apply`).
 *
 * Com [ACTION_CHECK_ADDONS] só confere se há complementos novos e quanto
 * falta baixar, em `rootfs.addons.check` (JSON), que o Rust devolve em
 * `rootfs_status`. Não sobe o serviço para o primeiro plano.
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
    /** Do plugin (rootfsDownloadFull), com o token em [EXTRA_TOKEN]. */
    const val ACTION_DOWNLOAD_FULL = "trecompi.rootfs.DOWNLOAD_FULL"
    /** Do plugin (rootfsDownloadAddons): os complementos por cima da bancada instalada. */
    const val ACTION_DOWNLOAD_ADDONS = "trecompi.rootfs.DOWNLOAD_ADDONS"
    /** Do plugin (rootfsCheckAddons): há complementos novos, e quanto baixar? */
    const val ACTION_CHECK_ADDONS = "trecompi.rootfs.CHECK_ADDONS"
    /** Do plugin (rootfsCancel): para o download ou a extração da bancada completa. */
    const val ACTION_CANCEL = "trecompi.rootfs.CANCEL"
    const val EXTRA_TOKEN = "token"
    const val EXTRA_REPO = "repo"
    /** Nos complementos: `all` (baixa e instala), `download` (só baixa) ou `apply` (instala o que já veio). */
    const val EXTRA_MODE = "mode"
    /** No `download`: para (e guarda o que veio) se a rede passar a ser de dados móveis. */
    const val EXTRA_WIFI_ONLY = "wifi_only"
    private val running = AtomicBoolean(false)
    private val cancelRequested = AtomicBoolean(false)

    fun rootfsDir(ctx: Context) = File(ctx.filesDir, "rootfs")
    fun versionFile(ctx: Context) = File(ctx.filesDir, "rootfs.version")
    fun progressFile(ctx: Context) = File(ctx.filesDir, "rootfs.progress")
    /** `<versão>\n<tentativas>` das extrações que falharam. */
    fun failedFile(ctx: Context) = File(ctx.filesDir, "rootfs.failed")
    /** As partes baixadas do GitHub, numa pasta por versão. */
    fun downloadDir(ctx: Context) = File(ctx.filesDir, "rootfs-download")
    /**
     * Os complementos baixados: `pieces/<sha256 da peça>/part-NNN`, o
     * `manifest.json` delas e `ready` (a versão, quando todas vieram).
     */
    fun addonsDownloadDir(ctx: Context) = File(ctx.filesDir, "rootfs-addons-download")
    /** O resultado da última conferência dos complementos ([ACTION_CHECK_ADDONS]). */
    fun addonsCheckFile(ctx: Context) = File(ctx.filesDir, "rootfs.addons.check")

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
      return json.takeIf { it.optString("kind") == "import" && state !in setOf("done", "error", "cancelled", "staged") }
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
      val via = json.optString("via")
      val installed = if (via == "addons") {
        RootfsImport.readTrim(l.addons) == json.optString("version") && !l.addonsPending.exists()
      } else {
        l.isFull() && RootfsImport.readTrim(l.version) == json.optString("version")
      }
      json.put("state", if (installed) "done" else "error")
      if (!installed) {
        json.put(
          "error",
          when (via) {
            "download" -> "o download foi interrompido (o app foi fechado no meio): toque em baixar de novo para continuar de onde parou"
            "addons" -> "os complementos foram interrompidos (o app foi fechado no meio): toque em Baixar complementos de novo para terminar"
            else -> "a importação foi interrompida (o app foi fechado no meio): escolha as partes de novo"
          },
        )
      }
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
  @Volatile private var progressKind = "extract"
  private var progressVersion: String? = null
  private var progressLabel = "Preparando o Linux embarcado…"
  private var progressState = "extracting"
  /** Numa importação: `pick` (partes escolhidas) ou `download` (do GitHub). */
  private var progressVia = "pick"
  /** Nos complementos: o [EXTRA_MODE] pedido. */
  private var progressMode = "all"
  /** O download só no Wi-Fi parou porque a rede virou de dados móveis. */
  @Volatile private var pausedForMetered = false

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
    if (intent?.action == ACTION_CHECK_ADDONS) {
      val token = intent.getStringExtra(EXTRA_TOKEN).orEmpty()
      val repo = intent.getStringExtra(EXTRA_REPO)?.takeIf { it.isNotBlank() } ?: RootfsDownload.DEFAULT_REPO
      Thread({
        try {
          checkAddons(token, repo)
        } finally {
          if (!running.get()) stopSelf(startId)
        }
      }, "trecompi-addons-check").start()
      return START_NOT_STICKY
    }
    if (intent?.action == ACTION_CANCEL) {
      // Só a bancada completa para no meio; a extração do APK segue até o fim.
      if (running.get() && progressKind == "import") cancelRequested.set(true)
      if (!running.get()) stopSelf()
      return START_NOT_STICKY
    }
    val import = intent?.action == ACTION_IMPORT_FULL
    val download = intent?.action == ACTION_DOWNLOAD_FULL
    val addons = intent?.action == ACTION_DOWNLOAD_ADDONS
    // Ocupado, o aviso segue com o texto do trabalho em andamento.
    val text = when {
      running.get() -> progressLabel
      download -> "Baixando a bancada completa…"
      addons -> "Baixando os complementos da bancada…"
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
      cancelRequested.set(false)
      val uris = if (import) clipUris(intent) else emptyList()
      val token = if (download || addons) intent?.getStringExtra(EXTRA_TOKEN).orEmpty() else ""
      val repo = intent?.getStringExtra(EXTRA_REPO)?.takeIf { it.isNotBlank() } ?: RootfsDownload.DEFAULT_REPO
      val mode = intent?.getStringExtra(EXTRA_MODE)?.takeIf { it in setOf("download", "apply") } ?: "all"
      val wifiOnly = intent?.getBooleanExtra(EXTRA_WIFI_ONLY, false) == true
      Thread({
        // Um download de gigabytes numa rede lenta passa fácil das 3 h.
        withWakeLock(if (download || addons) 12L else 3L) {
          when {
            download -> runDownload(token, repo)
            addons -> runAddons(token, repo, mode, wifiOnly)
            import -> runImport(uris)
            else -> runExtraction()
          }
        }
      }, "trecompi-rootfs").start()
    } else if (import || download || addons) {
      if (import) clipUris(intent).forEach(::releaseUri)
      if (progressKind == "import") {
        // A tela já acompanha a importação que está rodando: nada a responder.
        Log.w(TAG, "pedido ignorado: a bancada completa já está sendo instalada")
      } else {
        // A tela só oferece a bancada completa com o Linux pronto, ou seja,
        // sem extração rodando; isto é a corrida rara entre as duas.
        Log.w(TAG, "importação recusada: já há uma extração em andamento")
        refuseImport("o Linux embarcado ainda está sendo preparado: espere terminar e tente de novo")
      }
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
  private fun withWakeLock(hours: Long, job: () -> Unit) {
    val lock = getSystemService(PowerManager::class.java)
      .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "trecompi:rootfs")
    lock.setReferenceCounted(false)
    lock.acquire(hours * 60 * 60 * 1000L)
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
    layout(this).run {
      full.delete()
      addons.delete()
      addonsPending.delete()
      RootfsImport.deleteTree(addonsState.dir)
    }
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
  private fun unpack(counted: InputStream, root: File, maxBytes: Long = Long.MAX_VALUE) {
    unpackEntries(counted, root, maxBytes)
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

  /**
   * As entradas de `tar | zstd` em `root`, que pode já ter conteúdo (os
   * complementos): o que está no caminho de uma entrada sai antes. Um arquivo
   * nunca é reescrito no lugar, porque pode ser um link (o conteúdo iria para
   * o destino dele), um hardlink de outro ou somente leitura. Cada caminho
   * passa pelo [RootfsImport.Targets] (nada grava fora de `root`, nem por um
   * link), e o tar não passa de `maxBytes` (o tamanho que o manifesto declara).
   */
  private fun unpackEntries(
    counted: InputStream,
    root: File,
    maxBytes: Long = Long.MAX_VALUE,
    skip: ((String) -> Boolean)? = null,
    written: MutableList<String>? = null,
  ) {
    val dirModes = ArrayList<Pair<File, Int>>()
    val targets = RootfsImport.Targets(root)
    ZstdInputStream(BufferedInputStream(counted, 1 shl 20)).use { zstd ->
      TarArchiveInputStream(RootfsImport.Limited(zstd, maxBytes)).use { tar ->
        val buffer = ByteArray(1 shl 18)
        while (true) {
          val entry: TarArchiveEntry = tar.nextEntry ?: break
          val target = targets.of(entry.name) ?: continue
          if (skip != null || written != null) {
            val rel = entry.name.split('/').filter { it.isNotEmpty() && it != "." }.joinToString("/")
            if (!entry.isDirectory) written?.add(rel)
            if (skip?.invoke(rel) == true) continue
          }
          when {
            entry.isDirectory -> {
              if (!RootfsImport.isRealDir(target)) {
                clear(target, targets)
                target.mkdirs()
              }
              dirModes.add(target to (entry.mode and 0x0FFF))
            }
            entry.isSymbolicLink -> {
              target.parentFile?.mkdirs()
              clear(target, targets)
              Os.symlink(entry.linkName, target.path)
              targets.changed()
            }
            entry.isLink -> {
              target.parentFile?.mkdirs()
              val source = targets.of(entry.linkName)
                ?: throw IOException("hardlink para fora do rootfs: ${entry.linkName}")
              clear(target, targets)
              hardLinkOrCopy(source, target)
            }
            entry.isFile -> {
              target.parentFile?.mkdirs()
              clear(target, targets)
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
  }

  /** Tira do caminho o que houver lá (arquivo, link ou pasta), sem seguir links. */
  private fun clear(target: File, targets: RootfsImport.Targets? = null) {
    if (!RootfsImport.exists(target)) return
    val dirOrLink = RootfsImport.isLink(target) || RootfsImport.isRealDir(target)
    RootfsImport.deleteTree(target)
    if (dirOrLink) targets?.changed()
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Bancada completa
  // ───────────────────────────────────────────────────────────────────────────

  private fun runImport(uris: List<Uri>) {
    val l = layout(this)
    progressKind = "import"
    progressVia = "pick"
    progressVersion = null
    progressLabel = "Importando a bancada completa…"
    progressState = "verifying"
    // A tela passa a mostrar a importação já, antes de ler o primeiro byte.
    writeProgress("verifying", 0, 0, null)
    try {
      settleLeftovers()
      val version = import(l, uris)
      // Um download do GitHub que ficou pela metade não serve mais.
      RootfsImport.deleteTree(downloadDir(this))
      writeProgress("done", 1, 1, null)
      notifications.notify(
        NOTIFICATION_ID + 1,
        build("Bancada completa $version instalada. As partes baixadas já podem ser apagadas.", 100, false),
      )
    } catch (t: Throwable) {
      failImport(l, t, "Falha ao importar a bancada completa")
    } finally {
      uris.forEach(::releaseUri)
      cancelRequested.set(false)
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
    return install(l, manifest) { i -> open(ordered[i].second.handle) }
  }

  /** O que sai, em mensagem e aviso, de uma importação ou download que não terminou. */
  private fun failImport(l: RootfsImport.Layout, t: Throwable, title: String) {
    val cancelled = generateSequence(t) { it.cause }.any { it is RootfsDownload.Cancelled }
    if (!cancelled) Log.e(TAG, title, t)
    val message = when {
      cancelled && pausedForMetered -> "pausado: a rede passou a ser de dados móveis. O que já veio fica guardado e continua no próximo Wi-Fi."
      cancelled -> if (progressVia == "download" || progressVia == "addons") {
        "cancelado. O que já foi baixado fica guardado: tocar em baixar de novo continua de onde parou."
      } else {
        "cancelado"
      }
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
    writeProgress(if (cancelled) "cancelled" else "error", 0, 0, message)
    if (!cancelled) finish("$title: $message", true)
  }

  /**
   * Extrai as partes do manifesto, em ordem (`open(i)` abre a parte `i`),
   * em `rootfs.new` e troca de rootfs. Devolve a versão instalada.
   */
  private fun install(l: RootfsImport.Layout, manifest: RootfsImport.Manifest, open: (Int) -> InputStream): String {
    progressLabel = "Extraindo a bancada completa…"
    progressState = "extracting"
    lastPercent = -1
    if (l.fresh.exists()) RootfsImport.deleteTree(l.fresh)
    check(l.fresh.mkdirs()) { "não foi possível criar ${l.fresh.path}" }
    var next = 0
    val sequence = SequenceInputStream(object : java.util.Enumeration<InputStream> {
      override fun hasMoreElements() = next < manifest.parts.size
      // Uma parte aberta por vez: a SequenceInputStream fecha cada uma no fim.
      override fun nextElement(): InputStream = open(next++)
    })
    val counted = CountingStream(sequence) { read -> reportProgress(read, manifest.bytes) }
    unpack(counted, l.fresh, manifest.uncompressedBytes)

    // A partir daqui a troca é retomada mesmo que o app morra, e não para mais.
    progressLabel = "Instalando a bancada completa…"
    l.pending.writeText(manifest.version)
    RootfsImport.settle(l) { step ->
      progressState = step
      writeProgress(step, 0, 0, null)
    }
    if (!l.isFull()) throw IOException("a troca de rootfs não terminou")
    return manifest.version
  }

  // ── Bancada completa direto do GitHub ──────────────────────────────────

  private fun runDownload(token: String, repo: String) {
    val l = layout(this)
    progressKind = "import"
    progressVia = "download"
    progressVersion = null
    progressLabel = "Procurando a bancada completa no GitHub…"
    progressState = "finding"
    writeProgress("finding", 0, 0, null)
    try {
      if (token.isBlank()) throw RootfsImport.ImportError("falta o token do GitHub: guarde um em Token do GitHub")
      settleLeftovers()
      val version = download(l, token, repo)
      writeProgress("done", 1, 1, null)
      notifications.notify(NOTIFICATION_ID + 1, build("Bancada completa $version instalada.", 100, false))
    } catch (t: Throwable) {
      failImport(l, t, "Falha ao baixar a bancada completa")
    } finally {
      cancelRequested.set(false)
      running.set(false)
      stopForegroundCompat()
      stopSelf()
    }
  }

  /** Acha a release, baixa o que falta, confere, extrai e troca. Devolve a versão. */
  private fun download(l: RootfsImport.Layout, token: String, repo: String): String {
    val gh = RootfsDownload(token, repo, cancelled = { cancelRequested.get() })
    val release = gh.find()
    val manifest = gh.manifest(release)
    progressVersion = manifest.version
    val root = downloadDir(this)
    if (RootfsImport.readTrim(l.version) == manifest.version && l.isFull()) {
      RootfsImport.deleteTree(root)
      return manifest.version
    }
    // A versão é o sha256 do pacote (16 hex, conferido): serve de nome de pasta.
    val dir = File(root, manifest.version)
    root.listFiles()?.filter { it.name != dir.name }?.forEach { RootfsImport.deleteTree(it) }
    check(dir.isDirectory || dir.mkdirs()) { "não foi possível criar ${dir.path}" }
    val files = manifest.parts.indices.map { File(dir, "part-%03d".format(it)) }

    val have = manifest.parts.indices.sumOf { minOf(files[it].length(), manifest.parts[it].bytes) }
    val free = StatFs(filesDir.path).availableBytes
    val need = (manifest.bytes - have) + RootfsImport.spaceNeeded(manifest)
    if (free < need) {
      throw RootfsImport.ImportError(
        "falta espaço: baixar (${RootfsImport.mib(manifest.bytes)}) e instalar a bancada completa precisa de " +
          "${RootfsImport.mib(need)} livres e há ${RootfsImport.mib(free)}"
      )
    }

    progressLabel = "Baixando a bancada completa…"
    progressState = "downloading"
    lastPercent = -1
    var base = 0L
    for ((i, part) in manifest.parts.withIndex()) {
      gh.part(release.assets.getValue(part.name), part, files[i]) { got -> reportProgress(base + got, manifest.bytes) }
      base += part.bytes
    }
    val version = install(l, manifest) { i -> BufferedInputStream(FileInputStream(files[i]), 1 shl 20) }
    RootfsImport.deleteTree(root)
    return version
  }

  // ── Complementos da bancada ────────────────────────────────────────────

  private fun runAddons(token: String, repo: String, mode: String, wifiOnly: Boolean) {
    val l = layout(this)
    progressKind = "import"
    progressVia = "addons"
    progressMode = mode
    progressVersion = null
    pausedForMetered = false
    if (mode == "apply") {
      progressLabel = "Instalando os complementos…"
      progressState = "applying"
    } else {
      progressLabel = "Procurando os complementos no GitHub…"
      progressState = "finding"
    }
    writeProgress(progressState, 0, 0, null)
    try {
      if (mode != "apply" && token.isBlank()) throw RootfsImport.ImportError("falta o token do GitHub: guarde um em Token do GitHub")
      settleLeftovers()
      val (version, installed) = addons(l, token, repo, mode, wifiOnly)
      progressVersion = version
      if (installed) {
        writeProgress("done", 1, 1, null)
        if (mode == "all") notifications.notify(NOTIFICATION_ID + 1, build("Complementos $version instalados na bancada.", 100, false))
      } else {
        writeProgress("staged", 0, 0, null)
      }
    } catch (t: Throwable) {
      failImport(l, t, "Falha ao instalar os complementos")
    } finally {
      cancelRequested.set(false)
      running.set(false)
      stopForegroundCompat()
      stopSelf()
    }
  }

  /**
   * Acha a release dos complementos, confere que é da bancada instalada,
   * baixa o que falta e instala (`all`); só baixa (`download`); ou instala o
   * que já foi baixado (`apply`, que espera se o Linux está em uso).
   * Devolve a versão e se ela ficou instalada.
   */
  private fun addons(l: RootfsImport.Layout, token: String, repo: String, mode: String, wifiOnly: Boolean): Pair<String, Boolean> {
    val installed = RootfsImport.readTrim(l.full)
    if (!l.isFull() || installed == null) {
      throw RootfsImport.ImportError("os complementos vão por cima da bancada completa: instale antes a bancada completa")
    }
    val root = addonsDownloadDir(this)
    val addons = if (mode == "apply") {
      staged(root) ?: throw RootfsImport.ImportError("não há complementos baixados para instalar: toque em Baixar complementos")
    } else {
      val paused = MeteredWatch { meteredNow() }
      val gh = RootfsDownload(token, repo, cancelled = {
        cancelRequested.get() || (wifiOnly && paused.metered().also { if (it) pausedForMetered = true })
      })
      val release = gh.find(RootfsDownload.ADDONS_SUFFIX)
      val bytes = gh.manifestBytes(release)
      val a = gh.addons(release, bytes)
      progressVersion = a.manifest.version
      checkBase(a, installed, release.tag)
      if (a.format == 1) return legacyAddons(l, gh, release, a, root) to true
      if (current(l, a)) {
        RootfsImport.deleteTree(root)
        return a.manifest.version to true
      }
      downloadPieces(l, gh, release, bytes, a, root)
      a
    }
    progressVersion = addons.manifest.version
    checkBase(addons, installed, "baixada")
    if (current(l, addons)) {
      RootfsImport.deleteTree(root)
      return addons.manifest.version to true
    }
    if (mode == "download" || (mode == "apply" && prootBusy())) return addons.manifest.version to false
    applyPieces(l, addons, root)
    return addons.manifest.version to true
  }

  private fun checkBase(a: RootfsImport.Addons, installed: String, from: String) {
    if (a.baseVersion != installed) {
      throw RootfsImport.ImportError(
        "os complementos mais novos ($from) são da bancada ${a.baseVersion} e a instalada é a $installed: " +
          "toque em Atualizar bancada completa antes, ou rode o workflow dos complementos para esta bancada"
      )
    }
  }

  /** Os complementos `a` já estão aplicados, inteiros, e nenhuma peça mudou. */
  private fun current(l: RootfsImport.Layout, a: RootfsImport.Addons): Boolean =
    RootfsImport.readTrim(l.addons) == a.manifest.version && !l.addonsPending.exists() &&
      (a.format == 1 || RootfsImport.piecesNeeded(l.addonsState, a).isEmpty())

  /** O arquivo de uma parte baixada: `pieces/<sha256 da peça>/part-NNN`. */
  private fun pieceFile(root: File, piece: RootfsImport.Piece, i: Int) = File(File(root, "pieces/${piece.sha256}"), "part-%03d".format(i))

  /**
   * Baixa as peças que faltam (as outras partes que já vieram ficam), e
   * grava o manifesto delas e o `ready`. Só sai sem exceção com tudo
   * conferido pelo sha256.
   */
  private fun downloadPieces(
    l: RootfsImport.Layout,
    gh: RootfsDownload,
    release: RootfsDownload.Release,
    bytes: ByteArray,
    a: RootfsImport.Addons,
    root: File,
  ) {
    val needed = RootfsImport.piecesNeeded(l.addonsState, a)
    root.mkdirs()
    // Ficam só as partes das peças deste manifesto: as de uma versão
    // anterior que nunca foi instalada não servem mais.
    root.listFiles()?.filter { it.name != "pieces" }?.forEach { RootfsImport.deleteTree(it) }
    val wanted = needed.map { it.sha256 }.toSet()
    File(root, "pieces").listFiles()?.filter { it.name !in wanted }?.forEach { RootfsImport.deleteTree(it) }

    val total = needed.sumOf { it.bytes }
    val have = needed.sumOf { p -> p.parts.withIndex().sumOf { (i, part) -> minOf(pieceFile(root, p, i).length(), part.bytes) } }
    val unpacked = needed.sumOf { it.uncompressedBytes }
    val free = StatFs(filesDir.path).availableBytes
    val need = (total - have) + unpacked + unpacked / 8 + (256L shl 20)
    if (free < need) {
      throw RootfsImport.ImportError(
        "falta espaço: baixar (${RootfsImport.mib(total - have)}) e instalar os complementos precisa de " +
          "${RootfsImport.mib(need)} livres e há ${RootfsImport.mib(free)}"
      )
    }
    progressLabel = "Baixando os complementos…"
    progressState = "downloading"
    lastPercent = -1
    var base = 0L
    for (p in needed) {
      for ((i, part) in p.parts.withIndex()) {
        val dest = pieceFile(root, p, i)
        dest.parentFile?.mkdirs()
        gh.part(release.assets.getValue(part.name), part, dest) { got -> reportProgress(base + got, total) }
        base += part.bytes
      }
    }
    writeAtomic(File(root, "manifest.json"), bytes)
    writeAtomic(File(root, "ready"), a.manifest.version.toByteArray())
  }

  /** Os complementos já baixados e prontos para instalar, ou `null`. */
  private fun staged(root: File): RootfsImport.Addons? {
    val version = RootfsImport.readTrim(File(root, "ready")) ?: return null
    val a = try {
      RootfsImport.parseAddons(File(root, "manifest.json").readBytes())
    } catch (_: IOException) {
      null
    } ?: return null
    if (a.format != 2 || a.manifest.version != version) return null
    RootfsImport.validate(a)
    return a
  }

  /** Instala as peças baixadas que ainda não estão no rootfs. */
  private fun applyPieces(l: RootfsImport.Layout, a: RootfsImport.Addons, root: File) {
    val needed = RootfsImport.piecesNeeded(l.addonsState, a)
    for (p in needed) {
      for ((i, part) in p.parts.withIndex()) {
        if (pieceFile(root, p, i).length() != part.bytes) {
          throw RootfsImport.ImportError("a peça ${p.name} dos complementos não terminou de baixar: toque em Baixar complementos")
        }
      }
    }
    val version = a.manifest.version
    val total = needed.sumOf { it.bytes }
    // Daqui em diante o rootfs em uso muda: sem o fim, rootfs.addons.pending
    // fica e a próxima vez reaplica as peças que não ficaram inteiras.
    progressLabel = "Instalando os complementos…"
    progressState = "applying"
    lastPercent = -1
    writeProgress("applying", 0, total, null)
    l.addonsPending.writeText(version)
    l.addons.delete()
    var base = 0L
    RootfsImport.applyPieces(l.root, l.addonsState, a, needed.map { it.name }.toSet()) { piece, skip ->
      var next = 0
      val sequence = SequenceInputStream(object : java.util.Enumeration<InputStream> {
        override fun hasMoreElements() = next < piece.parts.size
        override fun nextElement(): InputStream = BufferedInputStream(FileInputStream(pieceFile(root, piece, next++)), 1 shl 20)
      })
      val written = ArrayList<String>()
      val counted = CountingStream(sequence) { read -> reportProgress(base + read, total) }
      unpackEntries(counted, l.root, piece.uncompressedBytes, skip, written)
      base += piece.bytes
      Log.i(TAG, "complementos: peça ${piece.name} aplicada (${written.size} arquivos)")
      written
    }
    File(l.root, "tmp").apply { mkdirs(); chmod(this, 0x1FF) }
    l.addons.writeText(version)
    l.addonsPending.delete()
    RootfsImport.deleteTree(root)
  }

  /** Os complementos de formato 1: um pacote só, baixado e extraído por cima. */
  private fun legacyAddons(
    l: RootfsImport.Layout,
    gh: RootfsDownload,
    release: RootfsDownload.Release,
    addons: RootfsImport.Addons,
    root: File,
  ): String {
    val manifest = addons.manifest
    if (RootfsImport.readTrim(l.addons) == manifest.version && !l.addonsPending.exists()) {
      RootfsImport.deleteTree(root)
      return manifest.version
    }
    val dir = File(root, manifest.version)
    root.listFiles()?.filter { it.name != dir.name }?.forEach { RootfsImport.deleteTree(it) }
    check(dir.isDirectory || dir.mkdirs()) { "não foi possível criar ${dir.path}" }
    val files = manifest.parts.indices.map { File(dir, "part-%03d".format(it)) }

    val have = manifest.parts.indices.sumOf { minOf(files[it].length(), manifest.parts[it].bytes) }
    val free = StatFs(filesDir.path).availableBytes
    val need = (manifest.bytes - have) + RootfsImport.spaceNeeded(manifest)
    if (free < need) {
      throw RootfsImport.ImportError(
        "falta espaço: baixar (${RootfsImport.mib(manifest.bytes)}) e instalar os complementos precisa de " +
          "${RootfsImport.mib(need)} livres e há ${RootfsImport.mib(free)}"
      )
    }

    progressLabel = "Baixando os complementos…"
    progressState = "downloading"
    lastPercent = -1
    var base = 0L
    for ((i, part) in manifest.parts.withIndex()) {
      gh.part(release.assets.getValue(part.name), part, files[i]) { got -> reportProgress(base + got, manifest.bytes) }
      base += part.bytes
    }

    // Daqui em diante o rootfs em uso muda: sem o fim, rootfs.addons.pending
    // fica e a tela pede para aplicar de novo (apagar e extrair se repetem).
    progressLabel = "Instalando os complementos…"
    progressState = "applying"
    lastPercent = -1
    writeProgress("applying", 0, manifest.bytes, null)
    l.addonsPending.writeText(manifest.version)
    l.addons.delete()
    RootfsImport.deleteTree(l.addonsState.dir)
    val removed = RootfsImport.applyRemoved(l.root, addons.removed)
    Log.i(TAG, "complementos ${manifest.version}: $removed caminhos apagados")
    var next = 0
    val sequence = SequenceInputStream(object : java.util.Enumeration<InputStream> {
      override fun hasMoreElements() = next < files.size
      override fun nextElement(): InputStream = BufferedInputStream(FileInputStream(files[next++]), 1 shl 20)
    })
    unpackEntries(CountingStream(sequence) { read -> reportProgress(read, manifest.bytes) }, l.root, manifest.uncompressedBytes)
    File(l.root, "tmp").apply { mkdirs(); chmod(this, 0x1FF) }
    l.addons.writeText(manifest.version)
    l.addonsPending.delete()
    RootfsImport.deleteTree(root)
    return manifest.version
  }

  /**
   * Confere a release dos complementos sem baixar as peças: se ela é desta
   * bancada, se já está instalada, quais peças faltam e quantos bytes. Vai
   * para `rootfs.addons.check`.
   */
  private fun checkAddons(token: String, repo: String) {
    val l = layout(this)
    val out = JSONObject().put("checked", System.currentTimeMillis()).put("metered", meteredNow())
    try {
      if (token.isBlank()) throw RootfsImport.ImportError("falta o token do GitHub")
      val installed = RootfsImport.readTrim(l.full)
      if (!l.isFull() || installed == null) {
        out.put("state", "no-bench")
      } else {
        val gh = RootfsDownload(token, repo, sleep = { Thread.sleep(minOf(it, 5_000L)) })
        val release = gh.find(RootfsDownload.ADDONS_SUFFIX)
        val a = gh.addons(release)
        val root = addonsDownloadDir(this)
        out.put("state", "ok")
          .put("tag", release.tag)
          .put("version", a.manifest.version)
          .put("format", a.format)
          .put("baseMatches", a.baseVersion == installed)
          .put("current", current(l, a))
          .put("failed", JSONArray(a.failed))
        if (a.format == 2) {
          val needed = RootfsImport.piecesNeeded(l.addonsState, a)
          val have = needed.sumOf { p -> p.parts.withIndex().sumOf { (i, part) -> minOf(pieceFile(root, p, i).length(), part.bytes) } }
          out.put("pieces", JSONArray(needed.map { it.name }))
            .put("bytes", needed.sumOf { it.bytes } - have)
            .put("staged", RootfsImport.readTrim(File(root, "ready")) == a.manifest.version)
        } else {
          out.put("pieces", JSONArray()).put("bytes", a.manifest.bytes).put("staged", false)
        }
      }
    } catch (t: Throwable) {
      Log.w(TAG, "conferindo os complementos: ${t.message}")
      out.put("state", "error").put("error", t.message ?: t.javaClass.simpleName)
    }
    try {
      writeAtomic(addonsCheckFile(this), out.toString().toByteArray())
    } catch (e: IOException) {
      Log.w(TAG, "rootfs.addons.check: ${e.message}")
    }
  }

  /** A rede em uso é cobrada por dados (ou não há rede). */
  private fun meteredNow(): Boolean = getSystemService(ConnectivityManager::class.java)?.isActiveNetworkMetered ?: true

  /** [meteredNow] no máximo a cada 3 s: o download pergunta a cada bloco lido. */
  private class MeteredWatch(private val read: () -> Boolean) {
    private var at = 0L
    private var last = false

    fun metered(): Boolean {
      val now = System.currentTimeMillis()
      if (now - at >= 3000) {
        at = now
        last = read()
      }
      return last
    }
  }

  /**
   * Algum processo do PRoot deste app está rodando (terminal, a IA, "Baixar
   * o que falta"): os complementos não mudam o rootfs debaixo dele. Só os
   * processos do próprio app aparecem em /proc.
   */
  private fun prootBusy(): Boolean {
    val lib = applicationInfo.nativeLibraryDir
    val names = setOf("$lib/libproot.so", "$lib/libproot-loader.so")
    for (d in File("/proc").listFiles() ?: return false) {
      if (d.name.toIntOrNull() == null) continue
      val exe = try {
        Os.readlink("${d.path}/exe")
      } catch (_: ErrnoException) {
        null
      }
      if (exe in names) return true
      val argv0 = try {
        File(d, "cmdline").readBytes().takeWhile { it != 0.toByte() }.toByteArray().toString(Charsets.UTF_8)
      } catch (_: IOException) {
        ""
      }
      if (argv0 in names) return true
    }
    return false
  }

  private fun writeAtomic(f: File, bytes: ByteArray) {
    val tmp = File(f.path + ".tmp")
    tmp.writeBytes(bytes)
    if (!tmp.renameTo(f)) throw IOException("não foi possível gravar ${f.path}")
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
    return RootfsImport.parseManifest(bytes)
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

  /** Também é onde a bancada completa para quando a pessoa cancela. */
  private fun reportProgress(read: Long, total: Long) {
    // Os complementos, depois de começar a aplicar, vão até o fim.
    if (progressKind == "import" && progressState != "applying" && cancelRequested.get()) throw RootfsDownload.Cancelled()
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
    if (progressKind == "import") json.put("via", progressVia)
    if (progressKind == "import" && progressVia == "addons") json.put("mode", progressMode)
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
