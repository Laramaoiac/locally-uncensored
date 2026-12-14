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
