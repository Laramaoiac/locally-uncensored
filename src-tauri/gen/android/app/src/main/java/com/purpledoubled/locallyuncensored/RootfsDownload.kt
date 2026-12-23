package com.purpledoubled.locallyuncensored

import org.json.JSONArray
import org.json.JSONException
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * Bancada completa direto do GitHub, sem a pessoa escolher arquivos: acha a
 * release mais nova do CI que tem o `…-full.manifest.json`, baixa as partes
 * com o token guardado no app e confere cada uma pelo sha256. Só JVM
 * (HttpURLConnection e org.json), testada com um servidor local.
 *
 * O repositório é privado. A API recebe o token; o arquivo em si vem de um
 * endereço assinado em outro host, que a API indica num redirect, e o token
 * não vai para lá. Uma parte pela metade fica no disco e o próximo download
 * continua dela (`Range`); uma parte que não bate com o manifesto é apagada.
 */
class RootfsDownload(
  private val token: String,
  private val repo: String = DEFAULT_REPO,
  private val api: String = "https://api.github.com",
  private val cancelled: () -> Boolean = { false },
  private val sleep: (Long) -> Unit = { Thread.sleep(it) },
) {
  class Asset(val id: Long, val name: String, val size: Long)

  class Release(val tag: String, val manifest: Asset, val assets: Map<String, Asset>)

  /** A pessoa cancelou: o que já veio fica para a próxima vez. */
  class Cancelled : IOException("download cancelado")

  companion object {
    const val DEFAULT_REPO = "Laramaoiac/bancada-workbench-apk"
    const val MANIFEST_SUFFIX = "-full.manifest.json"
    /** O manifesto dos complementos (release `rootfs-addons-arm64-N`). */
    const val ADDONS_SUFFIX = "-addons.manifest.json"
    /** Tentativas seguidas sem receber nada antes de desistir. */
    const val TRIES = 10
    private const val LIST_MAX = 16L shl 20
    private const val REDIRECTS = 5
  }

  private val apiUrl = URL(api)

  /**
   * A release mais nova com o manifesto (`suffix`: o da bancada completa ou o
   * dos complementos) e todos os arquivos já enviados.
   */
  fun find(suffix: String = MANIFEST_SUFFIX): Release {
    val text = String(fetchSmall("$api/repos/$repo/releases?per_page=50", "application/vnd.github+json", LIST_MAX, "a lista de releases"), Charsets.UTF_8)
    val list = try {
      JSONArray(text)
    } catch (e: JSONException) {
      throw RootfsImport.ImportError("o GitHub respondeu algo que não é a lista de releases de $repo")
    }
    // O created_at é a data do commit da tag, igual em todas as releases da
    // noite: a mais nova é a publicada por último.
    val releases = (0 until list.length()).mapNotNull { list.optJSONObject(it) }
      .filter { !it.optBoolean("draft") }
      .sortedByDescending { it.optString("published_at") }
    for (r in releases) {
      val assets = r.optJSONArray("assets") ?: continue
      val all = (0 until assets.length()).mapNotNull { assets.optJSONObject(it) }
        .filter { it.optString("state", "uploaded") == "uploaded" }
        .map { Asset(it.optLong("id"), it.optString("name"), it.optLong("size", -1)) }
      val manifest = all.firstOrNull { it.name.endsWith(suffix) } ?: continue
      return Release(r.optString("tag_name"), manifest, all.associateBy { it.name })
    }
    val (what, workflow) = if (suffix == ADDONS_SUFFIX) "os complementos prontos" to "build-rootfs-addons-arm64" else "a bancada completa pronta" to "build-rootfs-full-arm64"
    throw RootfsImport.ImportError(
      "nenhuma release do $repo tem $what (o …$suffix). Rode o workflow $workflow e espere ele terminar com sucesso."
    )
  }

  /** O manifesto da release, conferido, com cada parte presente nela e do tamanho certo. */
  fun manifest(r: Release): RootfsImport.Manifest {
    val m = RootfsImport.parseManifest(manifestBytes(r))
      ?: throw RootfsImport.ImportError("o ${r.manifest.name} da release ${r.tag} não é um manifesto da bancada completa")
    return checked(r, m)
  }

  /** O manifesto dos complementos da release, conferido como o da bancada. */
  fun addons(r: Release): RootfsImport.Addons = addons(r, manifestBytes(r))

  /** Os complementos de `bytes`, o manifesto da release `r` já baixado (o app o guarda com as peças). */
  fun addons(r: Release, bytes: ByteArray): RootfsImport.Addons {
    val a = RootfsImport.parseAddons(bytes)
      ?: throw RootfsImport.ImportError("o ${r.manifest.name} da release ${r.tag} não é um manifesto dos complementos")
    if (!Regex("[0-9a-f]{16}").matches(a.baseVersion)) {
      throw RootfsImport.ImportError("o manifesto dos complementos da release ${r.tag} não diz de que bancada eles são")
    }
    RootfsImport.validate(a)
    present(r, a.manifest)
    return a
  }

  /** Os bytes do manifesto da release, como estão nela. */
  fun manifestBytes(r: Release): ByteArray =
    fetchSmall(assetUrl(r.manifest), "application/octet-stream", RootfsImport.MANIFEST_MAX, r.manifest.name)

  private fun checked(r: Release, m: RootfsImport.Manifest): RootfsImport.Manifest {
    RootfsImport.validate(m)
    return present(r, m)
  }

  private fun present(r: Release, m: RootfsImport.Manifest): RootfsImport.Manifest {
    for (p in m.parts) {
      val a = r.assets[p.name] ?: throw RootfsImport.ImportError("a release ${r.tag} não tem a parte ${p.name}")
      if (a.size != p.bytes) {
        throw RootfsImport.ImportError("a parte ${p.name} da release ${r.tag} tem ${a.size} bytes e o manifesto diz ${p.bytes}")
      }
    }
    return m
  }

  /**
   * Leva `asset` para `dest`, continuando do que já houver lá, e confere o
   * sha256. `onBytes` recebe quantos bytes da parte já estão no disco.
   * Uma parte corrompida é apagada e baixada de novo uma vez.
   */
  fun part(asset: Asset, part: RootfsImport.Part, dest: File, onBytes: (Long) -> Unit) {
    val want = part.sha256.lowercase()
    if (dest.length() == part.bytes && hash(dest) == want) {
      onBytes(part.bytes)
      return
    }
    if (dest.length() >= part.bytes) dest.delete()
    for (round in 1..2) {
      fill(asset, part, dest, onBytes)
      if (hash(dest) == want) return
      dest.delete()
      onBytes(0)
      if (round == 2) {
        throw RootfsImport.ImportError("${part.name} chegou corrompida duas vezes (o sha256 não bate com o manifesto)")
      }
    }
  }

  /** Baixa até `dest` ter `part.bytes`, tentando de novo enquanto a rede falha. */
  private fun fill(asset: Asset, part: RootfsImport.Part, dest: File, onBytes: (Long) -> Unit) {
    var failures = 0
    while (dest.length() < part.bytes) {
      if (cancelled()) throw Cancelled()
      val before = dest.length()
      try {
        receive(asset, part.bytes, dest, onBytes)
      } catch (e: RootfsImport.ImportError) {
        throw e
      } catch (e: Cancelled) {
        throw e
      } catch (e: IOException) {
        if (cancelled()) throw Cancelled()
        // Só conta a tentativa que não trouxe nada: uma rede lenta que avança não desiste.
        failures = if (dest.length() > before) 0 else failures + 1
        if (failures >= TRIES) {
          throw RootfsImport.ImportError(
            "o download de ${part.name} falhou $TRIES vezes seguidas (${e.message}). " +
              "O que já veio fica guardado: toque em baixar de novo para continuar."
          )
        }
        sleep(backoff(failures))
      }
    }
  }

  /** Uma requisição: continua de `dest.length()` se o servidor aceitar o Range, senão recomeça. */
  private fun receive(asset: Asset, size: Long, dest: File, onBytes: (Long) -> Unit) {
    val from = dest.length()
    val c = open(assetUrl(asset), "application/octet-stream", from)
    try {
      val code = c.responseCode
      val append = when (code) {
        206 -> {
          val range = c.getHeaderField("Content-Range").orEmpty()
          if (!range.startsWith("bytes $from-")) throw IOException("o servidor devolveu outro intervalo ($range)")
          true
        }
        200 -> false
        416 -> {
          // O que está no disco não é o começo deste arquivo: recomeça do zero.
          dest.delete()
          throw IOException("intervalo recusado (HTTP 416)")
        }
        else -> throw httpError(code, c, asset.name)
      }
      var total = if (append) from else 0L
      onBytes(total)
      c.inputStream.use { input ->
        FileOutputStream(dest, append).use { out ->
          val buffer = ByteArray(1 shl 16)
          while (true) {
            if (cancelled()) throw Cancelled()
            val n = input.read(buffer)
            if (n < 0) break
            if (total + n > size) {
              dest.delete()
              throw RootfsImport.ImportError("${asset.name} veio maior que o manifesto diz (${RootfsImport.mib(size)})")
            }
            out.write(buffer, 0, n)
            total += n
            onBytes(total)
          }
        }
      }
      if (total < size) throw IOException("a conexão terminou em ${RootfsImport.mib(total)} de ${RootfsImport.mib(size)}")
    } finally {
      c.disconnect()
    }
  }

  /** Um arquivo pequeno (a lista, o manifesto) inteiro na memória, com novas tentativas. */
  private fun fetchSmall(url: String, accept: String, limit: Long, what: String): ByteArray {
    var failures = 0
    while (true) {
      if (cancelled()) throw Cancelled()
      try {
        val c = open(url, accept, 0)
        try {
          val code = c.responseCode
          if (code != 200) throw httpError(code, c, what)
          return c.inputStream.use { readLimited(it, limit, what) }
        } finally {
          c.disconnect()
        }
      } catch (e: RootfsImport.ImportError) {
        throw e
      } catch (e: Cancelled) {
        throw e
      } catch (e: IOException) {
        if (++failures >= TRIES) throw RootfsImport.ImportError("sem conexão com o GitHub ao pedir $what: ${e.message}")
        sleep(backoff(failures))
      }
    }
  }

  /**
   * Abre `url` seguindo os redirects à mão: o `Authorization` só vai para o
   * host da API, nunca para o endereço assinado do arquivo.
   */
  private fun open(url: String, accept: String, from: Long): HttpURLConnection {
    var target = URL(url)
    repeat(REDIRECTS + 1) {
      val c = target.openConnection() as HttpURLConnection
      c.instanceFollowRedirects = false
      c.connectTimeout = 30_000
      c.readTimeout = 60_000
      c.setRequestProperty("User-Agent", "trecompi-studio")
      c.setRequestProperty("Accept", accept)
      if (target.protocol == apiUrl.protocol && target.authority == apiUrl.authority) {
        c.setRequestProperty("Authorization", "Bearer $token")
        c.setRequestProperty("X-GitHub-Api-Version", "2022-11-28")
      }
      if (from > 0) c.setRequestProperty("Range", "bytes=$from-")
      val code = c.responseCode
      if (code !in setOf(301, 302, 303, 307, 308)) return c
      val location = c.getHeaderField("Location")
      c.disconnect()
      if (location.isNullOrEmpty()) throw IOException("redirect sem destino (HTTP $code)")
      val next = URL(target, location)
      if (target.protocol == "https" && next.protocol != "https") throw IOException("redirect para fora do https: ${next.host}")
      target = next
    }
    throw IOException("redirects demais a partir de $url")
  }

  /** 4xx é decisão do GitHub (não adianta repetir); 5xx e o resto, falha de rede. */
  private fun httpError(code: Int, c: HttpURLConnection, what: String): IOException {
    val limited = c.getHeaderField("X-RateLimit-Remaining") == "0" || code == 429
    return when {
      code == 401 -> RootfsImport.ImportError(
        "o GitHub recusou o token (HTTP 401): ele expirou ou foi revogado. Guarde um novo em Token do GitHub."
      )
      limited -> RootfsImport.ImportError("o GitHub limitou as requisições deste token (HTTP $code): tente de novo daqui a alguns minutos")
      code == 403 || code == 404 -> RootfsImport.ImportError(
        "o token não tem acesso a $what em $repo (HTTP $code): ele precisa de leitura de conteúdo " +
          "(Contents: Read) nesse repositório"
      )
      code == 408 || code >= 500 -> IOException("HTTP $code do GitHub")
      else -> RootfsImport.ImportError("o GitHub respondeu HTTP $code ao pedir $what")
    }
  }

  private fun assetUrl(a: Asset) = "$api/repos/$repo/releases/assets/${a.id}"

  /** 2 s, 4 s … até 1 min: uns cinco minutos sem rede antes de desistir. */
  private fun backoff(failures: Int): Long = minOf(60_000L, 1000L shl failures.coerceAtMost(6))

  private fun hash(f: File): String = f.inputStream().buffered(1 shl 20).use { RootfsImport.sha256(it) }

  private fun readLimited(input: InputStream, limit: Long, what: String): ByteArray {
    val out = ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (true) {
      val n = input.read(buffer)
      if (n < 0) break
      out.write(buffer, 0, n)
      if (out.size() > limit) throw RootfsImport.ImportError("$what passa de ${RootfsImport.mib(limit)}: não é o que o app espera")
    }
    return out.toByteArray()
  }
}
