package com.purpledoubled.locallyuncensored

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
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
 */
class RootfsService : Service() {

  companion object {
    private const val TAG = "TrecompiRootfs"
    private const val CHANNEL = "trecompi-rootfs"
    private const val NOTIFICATION_ID = 0x7EC0
    private const val ASSET_DIR = "rootfs"
    private const val CHUNK_PREFIX = "trecompi.zst."
    private const val VERSION_ASSET = "rootfs/trecompi.version"
    private val running = AtomicBoolean(false)

    fun rootfsDir(ctx: Context) = File(ctx.filesDir, "rootfs")
    fun versionFile(ctx: Context) = File(ctx.filesDir, "rootfs.version")
    fun progressFile(ctx: Context) = File(ctx.filesDir, "rootfs.progress")

    /** Os blocos do APK, em ordem numérica de sufixo (.00, .01 … .99, .100). */
    fun chunkNames(ctx: Context): List<String> =
      (ctx.assets.list(ASSET_DIR) ?: emptyArray())
        .filter { it.startsWith(CHUNK_PREFIX) && it.removePrefix(CHUNK_PREFIX).all(Char::isDigit) }
        .sortedBy { it.removePrefix(CHUNK_PREFIX).toInt() }

    /**
     * Versão do rootfs que está no APK: `rootfs/trecompi.version`, gravado pelo
     * script de build. Sem ele, versionCode + hora da instalação: o versionCode
     * do Tauri é fixo entre builds, então só ele faria um APK novo, com outro
     * rootfs, manter o Debian antigo já extraído.
     */
    fun bundledVersion(ctx: Context): String =
      try {
        ctx.assets.open(VERSION_ASSET).bufferedReader().use { it.readText().trim() }.ifEmpty { throw IOException("vazio") }
      } catch (_: IOException) {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
        val code = if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else @Suppress("DEPRECATION") info.versionCode.toLong()
        "vc-$code-${info.lastUpdateTime}"
      }

    fun isCurrent(ctx: Context): Boolean =
      versionFile(ctx).let { it.isFile && it.readText().trim() == bundledVersion(ctx) } &&
        File(rootfsDir(ctx), "usr/bin/env").exists()

    /** Chamado pela MainActivity: só sobe o serviço se houver o que extrair. */
    fun startIfNeeded(ctx: Context) {
      if (running.get() || isCurrent(ctx) || chunkNames(ctx).isEmpty()) return
      val intent = Intent(ctx, RootfsService::class.java)
      if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(intent) else ctx.startService(intent)
    }
  }

  private lateinit var notifications: NotificationManager
  private var lastPercent = -1
  private var lastProgressWrite = 0L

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
    val notification = build("Preparando o Linux embarcado…", 0, true)
    if (Build.VERSION.SDK_INT >= 29) {
      startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
    } else {
      startForeground(NOTIFICATION_ID, notification)
    }
    if (running.compareAndSet(false, true)) {
      Thread({ runExtraction() }, "trecompi-rootfs").start()
    }
    return START_NOT_STICKY
  }

  private fun runExtraction() {
    try {
      if (isCurrent(this)) return
      extract()
      writeProgress("done", 1, 1, null)
      finish("Linux pronto", false)
    } catch (t: Throwable) {
      Log.e(TAG, "extração falhou", t)
      writeProgress("error", 0, 0, t.message ?: t.javaClass.simpleName)
      finish("Falha ao preparar o Linux: ${t.message}", true)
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
    if (root.exists()) deleteTree(root)
    check(root.mkdirs()) { "não foi possível criar ${root.path}" }

    // noCompress garante que cada bloco é armazenado sem compressão no APK,
    // então openFd funciona e dá o tamanho exato para o progresso.
    val total = names.sumOf { name -> assets.openFd("$ASSET_DIR/$name").use { it.length } }
    val streams = names.map { assets.open("$ASSET_DIR/$it", android.content.res.AssetManager.ACCESS_STREAMING) }
    val counted = CountingStream(SequenceInputStream(Collections.enumeration(streams))) { read ->
      reportProgress(read, total)
    }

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

    File(root, "tmp").apply { mkdirs(); chmod(this, 0x1FF) } // 0777
    // /workspace é montado de filesDir/workspace (fora do rootfs): sobrevive
    // a uma nova extração. Dentro do rootfs fica só o ponto de montagem.
    File(root, "workspace").mkdirs()
    File(filesDir, "workspace/.logs").mkdirs()
    versionFile(this).writeText(version)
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

  /** Apaga sem seguir links simbólicos para fora da árvore. */
  private fun deleteTree(f: File) {
    val isLink = try {
      android.system.OsConstants.S_ISLNK(Os.lstat(f.path).st_mode)
    } catch (_: ErrnoException) {
      false
    }
    if (!isLink && f.isDirectory) {
      try {
        Os.chmod(f.path, 0x1C0)
      } catch (_: ErrnoException) {
      }
      f.listFiles()?.forEach { deleteTree(it) }
    }
    f.delete()
  }

  private fun reportProgress(read: Long, total: Long) {
    val percent = if (total > 0) ((read * 100) / total).toInt().coerceIn(0, 100) else 0
    val now = System.currentTimeMillis()
    if (percent != lastPercent) {
      lastPercent = percent
      notifications.notify(NOTIFICATION_ID, build("Preparando o Linux embarcado… $percent%", percent, true))
    }
    if (now - lastProgressWrite > 1000) {
      lastProgressWrite = now
      writeProgress("extracting", read, total, null)
    }
  }

  private fun writeProgress(state: String, done: Long, total: Long, error: String?) {
    val json = JSONObject()
      .put("state", state)
      .put("done", done)
      .put("total", total)
      .put("version", bundledVersion(this))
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

  /** Conta os bytes comprimidos lidos dos assets, para o progresso. */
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
