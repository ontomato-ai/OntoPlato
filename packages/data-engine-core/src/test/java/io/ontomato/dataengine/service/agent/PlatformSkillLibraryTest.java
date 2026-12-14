package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class PlatformSkillLibraryTest {
  @TempDir Path tempDir;

  private static String b64(String text) {
    return Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
  }

  private Path writeFile(Path root, String relative, String content) throws Exception {
    Path file = root.resolve(relative);
    Files.createDirectories(file.getParent());
    Files.writeString(file, content, StandardCharsets.UTF_8);
    return file;
  }

  @Test
  void readsLocaleSpecificFilesRecursivelyInSortedOrder() throws Exception {
    writeFile(tempDir, "zh/ontoplato-query/SKILL.md", "# 查询技能\n");
    writeFile(tempDir, "zh/ontoplato-query/scripts/query.mjs", "console.log('zh');\n");
    writeFile(tempDir, "zh/ontoplato-query/references/dsl.md", "DSL\n");
    writeFile(tempDir, "en/ontoplato-query/SKILL.md", "# Query Skill\n");
    writeFile(tempDir, "en/ontoplato-query/scripts/query.mjs", "console.log('en');\n");

    var library = new PlatformSkillLibrary(tempDir);

    var zhFiles = library.readSkillFiles("ontoplato-query", "zh-CN");
    assertEquals(
        List.of("SKILL.md", "references/dsl.md", "scripts/query.mjs"),
        zhFiles.stream().map(file -> file.get("path")).toList());
    assertEquals(b64("# 查询技能\n"), zhFiles.get(0).get("content"));

    var enFiles = library.readSkillFiles("ontoplato-query", "en-US");
    assertEquals(
        List.of("SKILL.md", "scripts/query.mjs"),
        enFiles.stream().map(file -> file.get("path")).toList());
    assertEquals(b64("# Query Skill\n"), enFiles.get(0).get("content"));

    var defaultFiles = library.readSkillFiles("ontoplato-query", null);
    assertEquals(b64("# Query Skill\n"), defaultFiles.get(0).get("content"));
  }

  @Test
  void readsBinaryAssetsVerbatimAsBase64() throws Exception {
    writeFile(tempDir, "en/ontoplato-query/SKILL.md", "# Query Skill\n");
    byte[] png = new byte[] {(byte) 0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, (byte) 0xff};
    Path image = tempDir.resolve("en/ontoplato-query/assets/logo.png");
    Files.createDirectories(image.getParent());
    Files.write(image, png);

    var library = new PlatformSkillLibrary(tempDir);
    var files = library.readSkillFiles("ontoplato-query", "en");
    assertEquals(List.of("SKILL.md", "assets/logo.png"), files.stream().map(f -> f.get("path")).toList());
    assertArrayEquals(png, Base64.getDecoder().decode(files.get(1).get("content")));
  }

  @Test
  void fallsBackToEnglishWhenChineseSkillDirectoryIsAbsent() throws Exception {
    writeFile(tempDir, "en/ontoplato-data-retrieval/SKILL.md", "# Retrieval\n");

    var library = new PlatformSkillLibrary(tempDir);
    var files = library.readSkillFiles("ontoplato-data-retrieval", "zh");
    assertEquals(1, files.size());
    assertEquals("SKILL.md", files.getFirst().get("path"));
    assertEquals(b64("# Retrieval\n"), files.getFirst().get("content"));
  }

  @Test
  void resolvesConfiguredSkillsDirectory() throws Exception {
    writeFile(tempDir, "en/ontoplato-capability-builder/SKILL.md", "# Builder\n");

    var library = new PlatformSkillLibrary(tempDir.toString());
    var files = library.readSkillFiles("ontoplato-capability-builder", "en");
    assertEquals(List.of(Map.of("path", "SKILL.md", "content", b64("# Builder\n"))), files);
  }

  @Test
  void rejectsMissingSkillsAndInvalidNames() {
    var library = new PlatformSkillLibrary(tempDir);

    assertThrows(IllegalStateException.class, () -> library.readSkillFiles("missing-skill", "en"));
    assertThrows(IllegalArgumentException.class, () -> library.readSkillFiles("../escape", "en"));
    assertThrows(IllegalArgumentException.class, () -> library.readSkillFiles("nested/name", "en"));
    assertThrows(IllegalArgumentException.class, () -> library.readSkillFiles(" ", "en"));
    assertThrows(IllegalArgumentException.class, () -> library.readSkillFiles(null, "en"));
  }

  @Test
  void rejectsSymbolicLinksInsideSkillDirectory() throws Exception {
    Path outside = writeFile(tempDir, "secret.txt", "do-not-read");
    Path skillDir = tempDir.resolve("en/ontoplato-query");
    writeFile(tempDir, "en/ontoplato-query/SKILL.md", "# Query\n");
    Files.createSymbolicLink(skillDir.resolve("leak.txt"), outside);

    var library = new PlatformSkillLibrary(tempDir);
    assertThrows(IllegalStateException.class, () -> library.readSkillFiles("ontoplato-query", "en"));
  }

  @Test
  void rejectsSymbolicLinkAsSkillDirectory() throws Exception {
    Path realDir = tempDir.resolve("outside-skill");
    writeFile(realDir, "SKILL.md", "# Outside\n");
    Files.createDirectories(tempDir.resolve("en"));
    Files.createSymbolicLink(tempDir.resolve("en/linked-skill"), realDir);

    var library = new PlatformSkillLibrary(tempDir);
    assertThrows(IllegalStateException.class, () -> library.readSkillFiles("linked-skill", "en"));
  }

  @Test
  void skillRefUsesUnifiedPlatformProviderNamespace() {
    assertEquals(
        Map.of("namespace", Map.of("kind", "provider", "provider", "platform"), "name", "ontoplato-query"),
        PlatformSkillLibrary.skillRef("ontoplato-query"));
  }
}
