package com.purpledoubled.locallyuncensored

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.file.Files

class RootfsImportTest {
  @get:Rule val tmp = TemporaryFolder()

  private val shaA = "a".repeat(64)
  private val shaB = "b".repeat(64)
  private val manifest = RootfsImport.Manifest(
    version = "0123456789abcdef",
    bytes = 300,
    uncompressedBytes = 1000,
    parts = listOf(RootfsImport.Part("x.part-00", 200, shaA), RootfsImport.Part("x.part-01", 100, shaB)),
  )

  @Test
  fun onlyAManifestOfAKnownFormatIsRead() {
    val json = """{"format":1,"kind":"trecompi-rootfs-full","version":"0123456789abcdef","bytes":300,
      "uncompressed_bytes":1000,"parts":[{"name":"x.part-00","bytes":300,"sha256":"$shaA"}]}"""
    val m = RootfsImport.parseManifest(json.toByteArray())!!
    assertEquals(listOf("x.part-00"), m.parts.map { it.name })
    assertEquals(1000L, m.uncompressedBytes)
    assertNull(RootfsImport.parseManifest("""{"kind":"outra-coisa"}""".toByteArray()))
    assertNull(RootfsImport.parseManifest(ByteArray(10) { 0x7f }))
    val e = assertThrows(RootfsImport.ImportError::class.java) {
      RootfsImport.parseManifest("""{"format":2,"kind":"trecompi-rootfs-full"}""".toByteArray())
    }
    assertTrue(e.message!!.contains("atualize o app"))
  }

  @Test
  fun partsAreMatchedByHashWhateverTheirNames() {
    val first = RootfsImport.Picked("u1", "download.bin", 200L)
    val second = RootfsImport.Picked("u2", "x.part-01 (1)", 100L)
    val ordered = RootfsImport.match(manifest, mapOf(second to shaB, first to shaA.uppercase()))
    assertEquals(listOf("u1", "u2"), ordered.map { it.second.handle })
    assertEquals(listOf("x.part-00", "x.part-01"), ordered.map { it.first.name })
  }

  @Test
  fun aMissingPartIsNamedAndAShortDownloadIsPointedOut() {
    val short = RootfsImport.Picked("u2", "x.part-01 (1)", 40L)
    val first = RootfsImport.Picked("u1", "x.part-00", 200L)
    val e = assertThrows(RootfsImport.ImportError::class.java) {
      RootfsImport.match(manifest, mapOf(first to shaA, short to "c".repeat(64)))
    }
    assertTrue(e.message, e.message!!.contains("x.part-01"))
    assertTrue(e.message, e.message!!.contains("não terminou"))
    assertFalse(e.message, e.message!!.contains("x.part-00 ("))
  }

  @Test
  fun candidatesAreFilesOfAPartSizeOrOfUnknownSize() {
    val m = RootfsImport.Picked("m", "x.manifest.json", 900L)
    val picked = listOf(
      m,
      RootfsImport.Picked("a", "a", 200L),
      RootfsImport.Picked("b", "b", 100L),
      RootfsImport.Picked("c", "c", 150L),
      RootfsImport.Picked("d", "d", -1L),
    )
    assertEquals(listOf("a", "b", "d"), RootfsImport.candidates(manifest, picked, m).map { it.handle })
  }

  @Test
  fun manifestsThatCannotBeCheckedAreRefused() {
    RootfsImport.validate(manifest)
    fun refused(m: RootfsImport.Manifest) = assertThrows(RootfsImport.ImportError::class.java) { RootfsImport.validate(m) }
    refused(RootfsImport.Manifest("../../x", 300, 1000, manifest.parts))
    refused(RootfsImport.Manifest(manifest.version, 301, 1000, manifest.parts))
    refused(RootfsImport.Manifest(manifest.version, 300, 0, manifest.parts))
    refused(RootfsImport.Manifest(manifest.version, 0, 1000, emptyList()))
    refused(RootfsImport.Manifest(manifest.version, 400, 1000, manifest.parts + RootfsImport.Part("x.part-02", 100, shaB)))
    refused(RootfsImport.Manifest(manifest.version, 300, 1000, listOf(RootfsImport.Part("x", 300, "nope"))))
  }

  @Test
  fun spaceCoversMoreThanTheTar() {
    assertTrue(RootfsImport.spaceNeeded(manifest) > manifest.uncompressedBytes + (1L shl 30))
  }

  @Test
  fun sha256OfAKnownText() {
    var seen = 0L
    val sha = RootfsImport.sha256("abc".byteInputStream()) { seen = it }
    assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", sha)
    assertEquals(3L, seen)
  }

  @Test
  fun carryOverMovesOnlyWhatTheNewTreeLacks() {
    val old = tmp.newFolder("old")
    val fresh = tmp.newFolder("fresh")
    write(old, "projeto/a.txt", "meu")
    write(old, "LIEF/README", "antigo")
    write(fresh, "LIEF/README", "novo")
    write(fresh, "LIEF/src/x.cpp", "novo")
    write(old, "LIEF/notas.txt", "minhas")

    val moved = RootfsImport.carryOver(old, fresh, recursive = false)
    assertEquals(listOf("projeto"), moved)
    assertEquals("meu", File(fresh, "projeto/a.txt").readText())
    assertEquals("novo", File(fresh, "LIEF/README").readText())
    assertFalse(File(fresh, "LIEF/notas.txt").exists())

    val deep = RootfsImport.carryOver(old, fresh, recursive = true)
    assertEquals(listOf("LIEF/notas.txt"), deep)
    assertEquals("novo", File(fresh, "LIEF/README").readText())
  }

  @Test
  fun carryOverDoesNotEnterALinkedDirectory() {
    val outside = tmp.newFolder("fora")
    write(outside, "segredo", "x")
    val old = tmp.newFolder("old")
    val fresh = tmp.newFolder("fresh")
    File(fresh, "link").mkdirs()
    Files.createSymbolicLink(File(old, "link").toPath(), outside.toPath())
    assertEquals(emptyList<String>(), RootfsImport.carryOver(old, fresh, recursive = true))
    assertTrue(File(outside, "segredo").exists())
  }

  @Test
  fun settleInstallsTheNewTreeAndKeepsWhatThePersonHad() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    debian(l.root)
    write(l.root, "opt/workbench/meu-repo/x", "meu")
    write(l.root, "opt/workbench/LIEF/velho", "velho")
    write(l.root, "root/.bashrc", "antigo")
    write(l.root, "root/notas.txt", "minhas")
    write(l.root, "home/ana/a", "a")
    l.version.writeText("9ae7c7f7ed3de732")
    debian(l.fresh)
    write(l.fresh, "opt/workbench/LIEF/README", "novo")
    write(l.fresh, "root/.bashrc", "novo")
    l.pending.writeText("0123456789abcdef")

    val steps = ArrayList<String>()
    RootfsImport.settle(l) { steps.add(it) }

    assertTrue(l.isFull())
    assertEquals("0123456789abcdef", RootfsImport.readTrim(l.version))
    assertEquals("meu", File(l.root, "opt/workbench/meu-repo/x").readText())
    assertFalse(File(l.root, "opt/workbench/LIEF/velho").exists())
    assertEquals("novo", File(l.root, "root/.bashrc").readText())
    assertEquals("minhas", File(l.root, "root/notas.txt").readText())
    assertEquals("a", File(l.root, "home/ana/a").readText())
    assertFalse(l.hasLeftovers())
    assertEquals(listOf("merging", "cleaning"), steps)
  }

  @Test
  fun settleResumesASwapCutAfterTheOldTreeMoved() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    debian(File(l.dir, "rootfs.old-1"))
    write(l.dir, "rootfs.old-1/root/notas.txt", "minhas")
    debian(l.fresh)
    l.version.writeText("9ae7c7f7ed3de732")
    l.pending.writeText("0123456789abcdef")

    RootfsImport.settle(l)

    assertTrue(l.isFull())
    assertEquals("minhas", File(l.root, "root/notas.txt").readText())
    assertFalse(l.hasLeftovers())
  }

  @Test
  fun settleResumesASwapCutBeforeTheVersionWasWritten() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    debian(l.root)
    debian(File(l.dir, "rootfs.old-1"))
    l.version.writeText("9ae7c7f7ed3de732")
    l.pending.writeText("0123456789abcdef")

    RootfsImport.settle(l)

    assertEquals("0123456789abcdef", RootfsImport.readTrim(l.version))
    assertTrue(l.isFull())
    assertFalse(l.hasLeftovers())
  }

  @Test
  fun anUnfinishedExtractionIsDroppedAndTheCurrentTreeStays() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    debian(l.root)
    write(l.root, "root/notas.txt", "minhas")
    l.version.writeText("9ae7c7f7ed3de732")
    write(l.fresh, "usr/lib/pela-metade", "x")

    RootfsImport.settle(l)

    assertFalse(l.fresh.exists())
    assertEquals("minhas", File(l.root, "root/notas.txt").readText())
    assertEquals("9ae7c7f7ed3de732", RootfsImport.readTrim(l.version))
    assertFalse(l.isFull())
  }

  @Test
  fun aGivenUpSwapPutsTheOldTreeBack() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    debian(File(l.dir, "rootfs.old-1"))
    write(l.dir, "rootfs.old-1/root/notas.txt", "minhas")
    debian(l.fresh)
    l.version.writeText("9ae7c7f7ed3de732")
    // A importação falhou depois de tirar o rootfs do lugar e desistiu da troca.

    RootfsImport.settle(l)

    assertEquals("minhas", File(l.root, "root/notas.txt").readText())
    assertEquals("9ae7c7f7ed3de732", RootfsImport.readTrim(l.version))
    assertFalse(l.hasLeftovers())
    assertFalse(l.isFull())
  }

  @Test
  fun deleteTreeOpensReadOnlyFoldersAndDoesNotFollowLinks() {
    val outside = tmp.newFolder("fora")
    write(outside, "fica", "x")
    val tree = tmp.newFolder("arvore")
    write(tree, "ro/a", "a")
    Files.createSymbolicLink(File(tree, "ro/link").toPath(), outside.toPath())
    File(tree, "ro").setWritable(false, false)

    RootfsImport.deleteTree(tree)

    assertFalse(tree.exists())
    assertTrue(File(outside, "fica").exists())
  }

  @Test
  fun anAddonsManifestNeedsSafePaths() {
    fun json(removed: String) = """{"format":1,"kind":"trecompi-rootfs-addons","version":"fedcba9876543210",
      "base_version":"0123456789abcdef","bytes":300,"uncompressed_bytes":1000,"removed":[$removed],
      "parts":[{"name":"x.part-00","bytes":300,"sha256":"$shaA"}]}""".toByteArray()
    val a = RootfsImport.parseAddons(json("\"opt/a\", \"usr/lib/b c\""))!!
    assertEquals(listOf("opt/a", "usr/lib/b c"), a.removed)
    assertEquals("0123456789abcdef", a.baseVersion)
    for (bad in listOf("\"/etc/passwd\"", "\"opt/../../x\"", "\"\"", "\"opt//x\"", "\"./opt\"")) {
      assertThrows(bad, RootfsImport.ImportError::class.java) { RootfsImport.parseAddons(json(bad)) }
    }
    // Um manifesto da bancada não é dos complementos, e vice-versa.
    assertNull(RootfsImport.parseManifest(json("")))
    assertNull(RootfsImport.parseAddons("""{"format":1,"kind":"trecompi-rootfs-full","parts":[]}""".toByteArray()))
  }

  @Test
  fun removedPathsGoWithoutFollowingLinks() {
    val root = tmp.newFolder("rootfs")
    val outside = tmp.newFolder("fora")
    write(outside, "run/x", "fica")
    write(root, "opt/velho/a", "a")
    write(root, "opt/arquivo", "b")
    write(root, "usr/bin/fica", "c")
    Files.createSymbolicLink(File(root, "var").toPath(), outside.toPath())
    Files.createSymbolicLink(File(root, "opt/link").toPath(), outside.toPath())

    val n = RootfsImport.applyRemoved(root, listOf("opt/velho", "opt/arquivo", "var/run/x", "opt/link", "nao/existe"))

    assertEquals(3, n)
    assertFalse(File(root, "opt/velho").exists())
    assertFalse(File(root, "opt/arquivo").exists())
    assertFalse(Files.exists(File(root, "opt/link").toPath(), java.nio.file.LinkOption.NOFOLLOW_LINKS))
    assertTrue(File(outside, "run/x").exists())
    assertTrue(File(root, "usr/bin/fica").exists())
    assertThrows(RootfsImport.ImportError::class.java) { RootfsImport.applyRemoved(root, listOf("../fora")) }
  }

  @Test
  fun aNewFullBenchDropsTheAddonsOfTheOldOne() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    debian(l.root)
    l.version.writeText("9ae7c7f7ed3de732")
    l.full.writeText("9ae7c7f7ed3de732")
    l.addons.writeText("fedcba9876543210")
    debian(l.fresh)
    l.pending.writeText("0123456789abcdef")

    RootfsImport.settle(l)

    assertTrue(l.isFull())
    assertEquals("0123456789abcdef", RootfsImport.readTrim(l.full))
    assertFalse(l.addons.exists())
  }

  private fun debian(root: File) = write(root, "usr/bin/env", "#!")

  @Test
  fun anAddonsManifestInPiecesIsReadPieceByPiece() {
    val a = RootfsImport.parseAddons(piecesJson(listOf(piece("apt", shaA, removed = "\"etc/delme\""), piece("estado", shaB))))!!
    RootfsImport.validate(a)
    assertEquals(2, a.format)
    assertEquals(listOf("apt", "estado"), a.pieces.map { it.name })
    assertEquals(listOf("etc/delme"), a.pieces[0].removed)
    assertEquals(200L, a.manifest.bytes)
    assertEquals(listOf("x.apt.part-00", "x.estado.part-00"), a.manifest.parts.map { it.name })

    val bad = listOf(
      piecesJson(listOf(piece("apt", shaA), piece("apt", shaB))),
      piecesJson(listOf(piece("../x", shaA))),
      piecesJson(listOf(piece("apt", "123"))),
      piecesJson(listOf(piece("apt", shaA)), bytes = 999),
    )
    for (b in bad) assertThrows(RootfsImport.ImportError::class.java) { RootfsImport.validate(RootfsImport.parseAddons(b)!!) }
    assertThrows(RootfsImport.ImportError::class.java) {
      RootfsImport.parseAddons(piecesJson(listOf(piece("apt", shaA, removed = "\"/etc\""))))
    }
    val future = String(piecesJson(listOf(piece("apt", shaA)))).replace("\"format\":2", "\"format\":3")
    val e = assertThrows(RootfsImport.ImportError::class.java) { RootfsImport.parseAddons(future.toByteArray()) }
    assertTrue(e.message!!.contains("atualize o app"))
  }

  @Test
  fun onlyTheChangedPiecesAreAppliedAndWhatOnlyTheOldOnesHadLeaves() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    write(l.root, "etc/delme", "da bancada")
    write(l.root, "etc/fica", "da bancada")
    val state = l.addonsState
    val contents = mapOf(
      "apt1" to mapOf("opt/a/1" to "apt1", "opt/shared" to "apt1"),
      "apt2" to mapOf("opt/a/2" to "apt2", "opt/shared" to "apt2"),
      "two" to mapOf("opt/b/x" to "two", "opt/shared" to "two"),
      "estado" to mapOf("opt/workbench/STATUS.txt" to "estado"),
    )
    val v1 = addons(
      RootfsImport.Piece("apt", "1".repeat(64), 1, 1, listOf("etc/delme"), listOf(RootfsImport.Part("p1", 1, shaA))),
      RootfsImport.Piece("two", "2".repeat(64), 1, 1, emptyList(), listOf(RootfsImport.Part("p2", 1, shaA))),
      RootfsImport.Piece("estado", "3".repeat(64), 1, 1, emptyList(), listOf(RootfsImport.Part("p3", 1, shaA))),
    )
    val applied = ArrayList<String>()
    fun extract(versions: Map<String, String>) = { p: RootfsImport.Piece, skip: (String) -> Boolean ->
      val files = contents.getValue(versions[p.name] ?: p.name)
      applied.add(p.name)
      for ((rel, text) in files) if (!skip(rel)) write(l.root, rel, text)
      files.keys.toList()
    }

    assertEquals(3, RootfsImport.piecesNeeded(state, v1).size)
    RootfsImport.applyPieces(l.root, state, v1, setOf("apt", "two", "estado"), extract(mapOf("apt" to "apt1")))
    assertFalse(File(l.root, "etc/delme").exists())
    assertEquals("two", File(l.root, "opt/shared").readText())
    assertTrue(RootfsImport.piecesNeeded(state, v1).isEmpty())

    // Só o apt mudou: o que o "two" (depois dele) trouxe continua dele, e o
    // que só o apt antigo trazia sai.
    val v2 = addons(v1.pieces[0].copy(sha = "4".repeat(64)), v1.pieces[1], v1.pieces[2])
    assertEquals(listOf("apt"), RootfsImport.piecesNeeded(state, v2).map { it.name })
    applied.clear()
    RootfsImport.applyPieces(l.root, state, v2, setOf("apt"), extract(mapOf("apt" to "apt2")))
    assertEquals(listOf("apt"), applied)
    assertEquals("two", File(l.root, "opt/shared").readText())
    assertEquals("apt2", File(l.root, "opt/a/2").readText())
    assertFalse(File(l.root, "opt/a/1").exists())
    assertEquals("da bancada", File(l.root, "etc/fica").readText())

    // O "two" saiu do manifesto: o que só ele trazia sai; o que o apt também traz fica.
    val v3 = addons(v2.pieces[0], v2.pieces[2])
    RootfsImport.applyPieces(l.root, state, v3, emptySet(), extract(emptyMap()))
    assertFalse(File(l.root, "opt/b/x").exists())
    assertTrue(File(l.root, "opt/shared").exists())
    assertEquals(setOf("apt", "estado"), state.names())
  }

  @Test
  fun aPieceInterruptedMidwayIsAppliedAgainAndItsOldFilesStillLeave() {
    val l = RootfsImport.Layout(tmp.newFolder("files"))
    val state = l.addonsState
    val p1 = RootfsImport.Piece("apt", "1".repeat(64), 1, 1, emptyList(), listOf(RootfsImport.Part("p1", 1, shaA)))
    RootfsImport.applyPieces(l.root, state, addons(p1), setOf("apt")) { _, _ -> write(l.root, "opt/velho", "v1"); listOf("opt/velho") }
    val p2 = p1.copy(sha = "2".repeat(64))
    assertThrows(java.io.IOException::class.java) {
      RootfsImport.applyPieces(l.root, state, addons(p2), setOf("apt")) { _, _ -> throw java.io.IOException("o app morreu") }
    }
    assertEquals(listOf("apt"), RootfsImport.piecesNeeded(state, addons(p2)).map { it.name })
    RootfsImport.applyPieces(l.root, state, addons(p2), setOf("apt")) { _, _ -> write(l.root, "opt/novo", "v2"); listOf("opt/novo") }
    assertFalse(File(l.root, "opt/velho").exists())
    assertTrue(File(l.root, "opt/novo").exists())
    assertEquals(listOf("opt/novo"), state.files("apt"))
  }

  @Test
  fun removingADirectoryKeepsWhatALaterPieceOwnsInIt() {
    val root = tmp.newFolder("rootfs")
    write(root, "opt/b/x", "do two")
    write(root, "opt/b/y", "velho")
    write(root, "opt/b/sub/z", "velho")
    RootfsImport.applyRemoved(root, listOf("opt/b"), keep = setOf("opt/b/x"))
    assertTrue(File(root, "opt/b/x").exists())
    assertFalse(File(root, "opt/b/y").exists())
    assertFalse(File(root, "opt/b/sub").exists())
    assertTrue(RootfsImport.covered("opt/b/sub/z", setOf("opt/b")))
    assertFalse(RootfsImport.covered("opt/bb", setOf("opt/b")))
  }

  private fun RootfsImport.Piece.copy(sha: String) = RootfsImport.Piece(name, sha, bytes, uncompressedBytes, removed, parts)

  private fun addons(vararg pieces: RootfsImport.Piece) = RootfsImport.Addons(
    RootfsImport.Manifest("fedcba9876543210", pieces.sumOf { it.bytes }, 1, pieces.flatMap { it.parts }),
    "0123456789abcdef", emptyList(), emptyList(), emptyList(), pieces.toList(), 2,
  )

  private fun piece(name: String, sha: String, removed: String = "") =
    """{"name":"$name","sha256":"$sha","bytes":100,"uncompressed_bytes":500,"removed":[$removed],
      "parts":[{"name":"x.$name.part-00","bytes":100,"sha256":"$sha"}]}"""

  private fun piecesJson(pieces: List<String>, bytes: Int = 100 * pieces.size) =
    """{"format":2,"kind":"trecompi-rootfs-addons","version":"fedcba9876543210","base_version":"0123456789abcdef",
      "bytes":$bytes,"uncompressed_bytes":1000,"pieces":[${pieces.joinToString(",")}]}""".toByteArray()

  @Test
  fun targetsNeverLeaveTheRoot() {
    val root = tmp.newFolder("root")
    val t = RootfsImport.Targets(root)
    assertEquals(File(root, "usr/bin/env"), t.of("./usr/bin/env"))
    assertNull(t.of("./"))
    assertThrows(java.io.IOException::class.java) { t.of("usr/../../fora") }
    // Link absoluto do Debian: seguido dentro do rootfs, não no host.
    File(root, "run").mkdirs()
    File(root, "var").mkdirs()
    Files.createSymbolicLink(File(root, "var/run").toPath(), File("/run").toPath())
    t.changed()
    assertEquals(File(root, "run/lock"), t.of("var/run/lock"))
    // Link relativo que sobe além da raiz para na raiz (como num chroot).
    Files.createSymbolicLink(File(root, "sobe").toPath(), File("../../..").toPath())
    t.changed()
    assertEquals(File(root, "etc/passwd"), t.of("sobe/etc/passwd"))
    // Um link criado pelo próprio pacote, apontando para fora.
    Files.createSymbolicLink(File(root, "x").toPath(), tmp.root.toPath())
    t.changed()
    assertEquals(File(root, tmp.root.path.trimStart('/') + "/mal"), t.of("x/mal"))
    // Ciclo de links.
    Files.createSymbolicLink(File(root, "a").toPath(), File("b").toPath())
    Files.createSymbolicLink(File(root, "b").toPath(), File("a").toPath())
    t.changed()
    assertThrows(java.io.IOException::class.java) { t.of("a/f") }
  }

  @Test
  fun targetsForgetResolvedDirsWhenAskedTo() {
    val root = tmp.newFolder("root")
    val t = RootfsImport.Targets(root)
    assertEquals(File(root, "lib/x"), t.of("lib/x"))
    File(root, "usr/lib").mkdirs()
    Files.createSymbolicLink(File(root, "lib").toPath(), File("usr/lib").toPath())
    assertEquals(File(root, "lib/x"), t.of("lib/x")) // ainda a resposta guardada
    t.changed()
    assertEquals(File(root, "usr/lib/x"), t.of("lib/x"))
  }

  @Test
  fun limitedStopsPastTheDeclaredSize() {
    val data = ByteArray(1000) { 1 }
    RootfsImport.Limited(data.inputStream(), 1000).use { it.readBytes() }
    val e = assertThrows(java.io.IOException::class.java) {
      RootfsImport.Limited(data.inputStream(), 999).use { it.readBytes() }
    }
    assertTrue(e.message!!.contains("declarados no manifesto"))
  }

  private fun write(dir: File, rel: String, text: String) {
    val f = File(dir, rel)
    f.parentFile.mkdirs()
    f.writeText(text)
  }
}
