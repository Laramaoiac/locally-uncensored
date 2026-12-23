package com.purpledoubled.locallyuncensored

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.net.InetSocketAddress
import java.security.MessageDigest
import java.util.Collections

/**
 * Dois servidores locais: `api` faz o papel de api.github.com (exige o
 * token e redireciona os arquivos) e `cdn` o do host assinado, que nunca
 * pode receber o token.
 */
class RootfsDownloadTest {
  @get:Rule val tmp = TemporaryFolder()

  private val token = "tok-teste"
  private val repo = "dono/bancada"
  private val part0 = ByteArray(300_000) { (it * 7).toByte() }
  private val part1 = ByteArray(123_457) { (it * 13 + 1).toByte() }
  private val requests: MutableList<String> = Collections.synchronizedList(ArrayList())
  private val cdnAuth: MutableList<String?> = Collections.synchronizedList(ArrayList())

  /** Bytes servidos por arquivo; trocável no meio de um teste. */
  private val files = HashMap<Long, ByteArray>()
  /** Quantas respostas de um arquivo ainda são cortadas na metade. */
  private val cutOnce = HashMap<Long, Int>()
  private var ignoreRange = false
  private var listStatus = 200
  private var assetFailures = 0

  private val cdn = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
    createContext("/f/") { ex -> serveFile(ex) }
    start()
  }
  private val apiServer = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
    createContext("/") { ex -> serveApi(ex) }
    start()
  }
  private val api = "http://127.0.0.1:${apiServer.address.port}"
  private val cdnBase = "http://127.0.0.1:${cdn.address.port}"

  private var releases = JSONArray()

  @After
  fun stop() {
    apiServer.stop(0)
    cdn.stop(0)
  }

  @Test
  fun theNewestReleaseWithAManifestIsChosen() {
    releases = JSONArray()
      .put(release("rootfs-full-arm64-3", "2026-12-14T10:00:00Z", asset(31, "build.log", 10)))
      .put(release("rootfs-full-arm64-1", "2026-12-01T10:00:00Z", asset(11, "x-full.manifest.json", 10)))
      .put(release("rootfs-full-arm64-2", "2026-12-10T10:00:00Z", asset(21, "x-full.manifest.json", 10)))
      .put(release("rootfs-full-arm64-4", "2026-12-14T12:00:00Z", asset(41, "x-full.manifest.json", 10, state = "starter")))
    val r = download().find()
    assertEquals("rootfs-full-arm64-2", r.tag)
    assertEquals(21L, r.manifest.id)
  }

  /** O created_at é a data do commit, igual em todas as releases da noite, e a lista vem fora de ordem. */
  @Test
  fun nightlyReleasesOfOneCommitAreOrderedByPublication() {
    releases = JSONArray()
      .put(release("rootfs-addons-arm64-9", "2026-12-18T13:13:10Z", asset(9, "x-addons.manifest.json", 10)))
      .put(release("rootfs-addons-arm64-13", "2026-12-22T14:35:22Z", asset(13, "x-addons.manifest.json", 10)))
      .put(release("rootfs-addons-arm64-10", "2026-12-19T12:44:23Z", asset(10, "x-addons.manifest.json", 10)))
      .put(release("rootfs-addons-arm64-14", null, asset(14, "x-addons.manifest.json", 10)))
    assertEquals("rootfs-addons-arm64-13", download().find(RootfsDownload.ADDONS_SUFFIX).tag)
  }

  @Test
  fun everyPartArrivesCheckedAndTheTokenNeverLeavesTheApi() {
    publish()
    val d = download()
    val r = d.find()
    val m = d.manifest(r)
    assertEquals(listOf("x-full.tar.zst.part-00", "x-full.tar.zst.part-01"), m.parts.map { it.name })
    for (p in m.parts) {
      val dest = tmp.root.resolve(p.name)
      d.part(r.assets.getValue(p.name), p, dest) {}
      assertArrayEquals(if (p.name.endsWith("00")) part0 else part1, dest.readBytes())
    }
    assertTrue(cdnAuth.isNotEmpty())
    assertTrue("o token foi para o host do arquivo", cdnAuth.all { it == null })
  }

  @Test
  fun aCutConnectionContinuesFromWhereItStopped() {
    publish()
    cutOnce[100] = 2
    val d = download()
    val r = d.find()
    val p = d.manifest(r).parts[0]
    val dest = tmp.root.resolve(p.name)
    d.part(r.assets.getValue(p.name), p, dest) {}
    assertArrayEquals(part0, dest.readBytes())
    val ranges = requests.filter { it.startsWith("cdn 100") }
    assertEquals(3, ranges.size)
    assertEquals("cdn 100 null", ranges[0])
    assertEquals("cdn 100 bytes=150000-", ranges[1])
    assertEquals("cdn 100 bytes=225000-", ranges[2])
  }

  @Test
  fun aPartialFileOnDiskIsResumed() {
    publish()
    val d = download()
    val r = d.find()
    val p = d.manifest(r).parts[0]
    val dest = tmp.root.resolve(p.name)
    dest.writeBytes(part0.copyOf(1000))
    var last = -1L
    d.part(r.assets.getValue(p.name), p, dest) { last = it }
    assertArrayEquals(part0, dest.readBytes())
    assertEquals(part0.size.toLong(), last)
    assertEquals(listOf("cdn 100 bytes=1000-"), requests.filter { it.startsWith("cdn 100") })
  }

  @Test
  fun aServerThatIgnoresTheRangeStartsOver() {
    publish()
    ignoreRange = true
    val d = download()
    val r = d.find()
    val p = d.manifest(r).parts[0]
    val dest = tmp.root.resolve(p.name)
    dest.writeBytes(part0.copyOf(5000))
    d.part(r.assets.getValue(p.name), p, dest) {}
    assertArrayEquals(part0, dest.readBytes())
  }

  @Test
  fun aCompleteRightPartIsNotDownloadedAgain() {
    publish()
    val d = download()
    val r = d.find()
    val p = d.manifest(r).parts[1]
    val dest = tmp.root.resolve(p.name)
    dest.writeBytes(part1)
    requests.clear()
    d.part(r.assets.getValue(p.name), p, dest) {}
    assertTrue(requests.isEmpty())
  }

  @Test
  fun aCorruptPartIsDeletedAfterASecondTry() {
    publish()
    val d = download()
    val r = d.find()
    val p = d.manifest(r).parts[1]
    files[101] = ByteArray(part1.size) { 9 }
    val dest = tmp.root.resolve(p.name)
    val e = assertThrows(RootfsImport.ImportError::class.java) { d.part(r.assets.getValue(p.name), p, dest) {} }
    assertTrue(e.message!!, e.message!!.contains("corrompida"))
    assertFalse(dest.exists())
    assertEquals(2, requests.count { it.startsWith("cdn 101") })
  }

  @Test
  fun serverErrorsAreRetriedAndClientErrorsAreNot() {
    publish()
    val d = download()
    val r = d.find()
    val p = d.manifest(r).parts[1]
    assetFailures = 2
    d.part(r.assets.getValue(p.name), p, tmp.root.resolve(p.name)) {}
    assertEquals(0, assetFailures)

    listStatus = 401
    val e401 = assertThrows(RootfsImport.ImportError::class.java) { download().find() }
    assertTrue(e401.message!!, e401.message!!.contains("401"))
    listStatus = 404
    val e404 = assertThrows(RootfsImport.ImportError::class.java) { download().find() }
    assertTrue(e404.message!!, e404.message!!.contains("Contents: Read"))
  }

  @Test
  fun aNetworkThatNeverAnswersGivesUpWithoutLosingWhatCame() {
    publish()
    var sleeps = 0
    val d = RootfsDownload(token, repo, api, sleep = { sleeps++ })
    val r = d.find()
    val p = d.manifest(r).parts[0]
    assetFailures = 1000
    val dest = tmp.root.resolve(p.name)
    dest.writeBytes(part0.copyOf(10))
    val e = assertThrows(RootfsImport.ImportError::class.java) { d.part(r.assets.getValue(p.name), p, dest) {} }
    assertTrue(e.message!!, e.message!!.contains("${RootfsDownload.TRIES} vezes"))
    assertEquals(RootfsDownload.TRIES - 1, sleeps)
    assertEquals(10L, dest.length())
  }

  @Test
  fun cancellingKeepsThePartialFile() {
    publish()
    var cancel = false
    val d = RootfsDownload(token, repo, api, cancelled = { cancel }, sleep = {})
    val r = d.find()
    val p = d.manifest(r).parts[0]
    val dest = tmp.root.resolve(p.name)
    assertThrows(RootfsDownload.Cancelled::class.java) {
      d.part(r.assets.getValue(p.name), p, dest) { if (it > 100_000) cancel = true }
    }
    assertTrue(dest.length() in 100_001 until part0.size)
  }

  @Test
  fun aReleaseMissingAPartIsRefusedBeforeDownloading() {
    publish(skipPart1 = true)
    val d = download()
    val e = assertThrows(RootfsImport.ImportError::class.java) { d.manifest(d.find()) }
    assertTrue(e.message!!, e.message!!.contains("não tem a parte x-full.tar.zst.part-01"))
  }

  @Test
  fun theAddonsReleaseIsFoundBesideTheFullOneAndReadWithItsBase() {
    publish()
    val full = (0 until releases.length()).map { releases.getJSONObject(it) }
    val addons = JSONObject()
      .put("format", 1)
      .put("kind", RootfsImport.KIND_ADDONS)
      .put("version", "fedcba9876543210")
      .put("base_version", "0123456789abcdef")
      .put("bytes", part1.size)
      .put("uncompressed_bytes", 5_000_000)
      .put("removed", JSONArray().put("opt/workbench/velho.txt"))
      .put("compiled", JSONArray().put("ruffle").put("FEX"))
      .put("failed", JSONArray().put("gdsdecomp"))
      .put("parts", JSONArray().put(JSONObject().put("name", "x-addons.tar.zst.part-00").put("bytes", part1.size).put("sha256", sha(part1))))
      .toString()
      .toByteArray()
    files[201] = addons
    files[202] = part1
    releases = JSONArray(full)
      .put(
        release(
          "rootfs-addons-arm64-1",
          "2026-12-14T09:00:00Z",
          asset(201, "x-addons.manifest.json", addons.size.toLong()),
          asset(202, "x-addons.tar.zst.part-00", part1.size.toLong()),
        ),
      )
    val gh = download()
    // A bancada completa continua achando a release dela, mesmo sendo mais velha.
    assertEquals("rootfs-full-arm64-7", gh.find().tag)
    val r = gh.find(RootfsDownload.ADDONS_SUFFIX)
    assertEquals("rootfs-addons-arm64-1", r.tag)
    val a = gh.addons(r)
    assertEquals("0123456789abcdef", a.baseVersion)
    assertEquals(listOf("opt/workbench/velho.txt"), a.removed)
    assertEquals(listOf("ruffle", "FEX"), a.compiled)
    assertEquals(listOf("gdsdecomp"), a.failed)
    // O manifesto da bancada não passa por manifesto dos complementos, nem o contrário.
    assertThrows(RootfsImport.ImportError::class.java) { gh.addons(gh.find()) }
    assertThrows(RootfsImport.ImportError::class.java) { gh.manifest(r) }
  }

  @Test
  fun addonsInPiecesComeWithEveryPartOfEveryPiece() {
    publish()
    val full = (0 until releases.length()).map { releases.getJSONObject(it) }
    fun piece(name: String, part: String, data: ByteArray) = JSONObject()
      .put("name", name)
      .put("sha256", sha(data))
      .put("bytes", data.size)
      .put("uncompressed_bytes", 1_000)
      .put("removed", JSONArray())
      .put("parts", JSONArray().put(JSONObject().put("name", part).put("bytes", data.size).put("sha256", sha(data))))
    val estado = "estado".toByteArray()
    val manifest = JSONObject()
      .put("format", 2)
      .put("kind", RootfsImport.KIND_ADDONS)
      .put("version", "fedcba9876543210")
      .put("base_version", "0123456789abcdef")
      .put("bytes", part1.size + estado.size)
      .put("uncompressed_bytes", 2_000)
      .put("failed", JSONArray().put("bad"))
      .put("pieces", JSONArray().put(piece("apt", "x-addons.apt.tar.zst.part-00", part1)).put(piece("estado", "x-addons.estado.tar.zst.part-00", estado)))
      .toString()
      .toByteArray()
    files[301] = manifest
    files[302] = part1
    files[303] = estado
    fun publishAddons(vararg assets: JSONObject) {
      releases = JSONArray(full).put(release("rootfs-addons-arm64-2", "2026-12-15T09:00:00Z", *assets))
    }
    publishAddons(
      asset(301, "x-addons.manifest.json", manifest.size.toLong()),
      asset(302, "x-addons.apt.tar.zst.part-00", part1.size.toLong()),
      asset(303, "x-addons.estado.tar.zst.part-00", estado.size.toLong()),
    )
    val gh = download()
    val r = gh.find(RootfsDownload.ADDONS_SUFFIX)
    val bytes = gh.manifestBytes(r)
    val a = gh.addons(r, bytes)
    assertEquals(2, a.format)
    assertEquals(listOf("apt", "estado"), a.pieces.map { it.name })
    assertEquals(listOf("bad"), a.failed)
    val dest = tmp.root.resolve("estado.part")
    gh.part(r.assets.getValue("x-addons.estado.tar.zst.part-00"), a.pieces[1].parts[0], dest) {}
    assertEquals("estado", dest.readText())

    publishAddons(
      asset(301, "x-addons.manifest.json", manifest.size.toLong()),
      asset(302, "x-addons.apt.tar.zst.part-00", part1.size.toLong()),
    )
    val e = assertThrows(RootfsImport.ImportError::class.java) { gh.addons(gh.find(RootfsDownload.ADDONS_SUFFIX)) }
    assertTrue(e.message!!, e.message!!.contains("x-addons.estado.tar.zst.part-00"))
  }

  @Test
  fun withoutAnAddonsReleaseTheMessageNamesItsWorkflow() {
    publish()
    val e = assertThrows(RootfsImport.ImportError::class.java) { download().find(RootfsDownload.ADDONS_SUFFIX) }
    assertTrue(e.message!!, e.message!!.contains("build-rootfs-addons-arm64"))
  }

  // ── servidores ──────────────────────────────────────────────────────────

  private fun download() = RootfsDownload(token, repo, api, sleep = {})

  private fun publish(skipPart1: Boolean = false) {
    val manifest = JSONObject()
      .put("format", 1)
      .put("kind", RootfsImport.KIND)
      .put("version", "0123456789abcdef")
      .put("bytes", part0.size + part1.size)
      .put("uncompressed_bytes", 10_000_000)
      .put(
        "parts",
        JSONArray()
          .put(JSONObject().put("name", "x-full.tar.zst.part-00").put("bytes", part0.size).put("sha256", sha(part0)))
          .put(JSONObject().put("name", "x-full.tar.zst.part-01").put("bytes", part1.size).put("sha256", sha(part1))),
      )
      .toString()
      .toByteArray()
    files[99] = manifest
    files[100] = part0
    files[101] = part1
    val assets = mutableListOf(
      asset(99, "x-full.manifest.json", manifest.size.toLong()),
      asset(100, "x-full.tar.zst.part-00", part0.size.toLong()),
    )
    if (!skipPart1) assets.add(asset(101, "x-full.tar.zst.part-01", part1.size.toLong()))
    releases = JSONArray().put(release("rootfs-full-arm64-7", "2026-12-14T15:00:00Z", *assets.toTypedArray()))
  }

  /** Sem data de publicação, é um rascunho. */
  private fun release(tag: String, published: String?, vararg assets: JSONObject) =
    JSONObject().put("tag_name", tag).put("created_at", "2026-12-15T17:45:34Z").put("published_at", published ?: JSONObject.NULL)
      .put("draft", published == null).put("assets", JSONArray(assets.toList()))

  private fun asset(id: Long, name: String, size: Long, state: String = "uploaded") =
    JSONObject().put("id", id).put("name", name).put("size", size).put("state", state)

  private fun serveApi(ex: HttpExchange) {
    ex.use {
      if (ex.requestHeaders.getFirst("Authorization") != "Bearer $token") return reply(ex, 401, "{}")
      val path = ex.requestURI.path
      when {
        path == "/repos/$repo/releases" -> {
          if (listStatus != 200) return reply(ex, listStatus, "{}")
          reply(ex, 200, releases.toString())
        }
        path.startsWith("/repos/$repo/releases/assets/") -> {
          if (ex.requestHeaders.getFirst("Accept") != "application/octet-stream") return reply(ex, 415, "{}")
          if (assetFailures > 0) {
            assetFailures--
            return reply(ex, 502, "{}")
          }
          val id = path.substringAfterLast('/')
          ex.responseHeaders.add("Location", "$cdnBase/f/$id?sig=1")
          ex.sendResponseHeaders(302, -1)
        }
        else -> reply(ex, 404, "{}")
      }
    }
  }

  private fun serveFile(ex: HttpExchange) {
    ex.use {
      val id = ex.requestURI.path.substringAfterLast('/').toLong()
      val range = ex.requestHeaders.getFirst("Range")
      requests.add("cdn $id $range")
      cdnAuth.add(ex.requestHeaders.getFirst("Authorization"))
      val data = files.getValue(id)
      val from = if (range != null && !ignoreRange) range.removePrefix("bytes=").removeSuffix("-").toInt() else 0
      if (from >= data.size) return reply(ex, 416, "")
      val body = data.copyOfRange(from, data.size)
      if (from > 0) ex.responseHeaders.add("Content-Range", "bytes $from-${data.size - 1}/${data.size}")
      ex.sendResponseHeaders(if (from > 0) 206 else 200, body.size.toLong())
      val cut = cutOnce[id] ?: 0
      if (cut > 0) {
        cutOnce[id] = cut - 1
        // Metade do que falta e a conexão cai: o cliente vê o fim antes do Content-Length.
        ex.responseBody.write(body, 0, body.size / 2)
        ex.responseBody.flush()
        throw java.io.IOException("corte simulado")
      }
      ex.responseBody.write(body)
    }
  }

  private fun reply(ex: HttpExchange, code: Int, body: String) {
    val bytes = body.toByteArray()
    ex.sendResponseHeaders(code, if (bytes.isEmpty()) -1 else bytes.size.toLong())
    if (bytes.isNotEmpty()) ex.responseBody.write(bytes)
  }

  private fun sha(b: ByteArray) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }
}
