package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.agent.PlatformSkillLibrary;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class RuntimeSkillPublicationTest {
  @TempDir Path tempDir;

  private void writeSkillFile(String relative, String content) throws Exception {
    Path file = tempDir.resolve(relative);
    Files.createDirectories(file.getParent());
    Files.writeString(file, content, StandardCharsets.UTF_8);
  }

  @Test
  void publishesPlatformSkillsFromDiskWithoutMutatingFiles() throws Exception {
    writeSkillFile("en/ontoplato-query/SKILL.md", "# Query EN\n");
    writeSkillFile("en/ontoplato-query/application.yml", "mode: external\n");
    writeSkillFile("en/ontoplato-query/scripts/query.mjs", "console.log('query');\n");
    writeSkillFile("zh/ontoplato-query/SKILL.md", "# 查询 ZH\n");
    writeSkillFile("zh/ontoplato-query/scripts/query.mjs", "console.log('query');\n");
    writeSkillFile("en/ontoplato-knowledge-governance/SKILL.md", "# Governance\n");
    writeSkillFile("en/ontoplato-knowledge-governance/references/commands.md", "cmds\n");

    var runtime = mock(AgentRuntimeClient.class);
    var code = new RuntimeCodeClient(runtime, new PlatformSkillLibrary(tempDir));
    String digest = "a".repeat(64);
    var publications = new ArrayList<Map<String, Object>>();
    var files = new ArrayList<List<Map<String, String>>>();
    when(runtime.publishSkill(anyString(), anyMap(), anyList()))
        .thenAnswer(
            call -> {
              publications.add(call.getArgument(1));
              files.add(call.getArgument(2));
              return new AgentRuntimeClient.SkillVersion(call.getArgument(1), digest);
            });

    assertEquals(digest, code.registerSkill().digest());
    assertEquals(digest, code.registerSkill("ontoplato-query", "zh-CN").digest());
    assertEquals(digest, code.registerSkill("ontoplato-knowledge-governance", "en").digest());

    assertEquals(
        List.of(
            PlatformSkillLibrary.skillRef("ontoplato-query"),
            PlatformSkillLibrary.skillRef("ontoplato-query"),
            PlatformSkillLibrary.skillRef("ontoplato-knowledge-governance")),
        publications);
    assertEquals(
        List.of("SKILL.md", "application.yml", "scripts/query.mjs"),
        files.get(0).stream().map(file -> file.get("path")).toList());
    assertEquals(
        Base64.getEncoder().encodeToString("# Query EN\n".getBytes(StandardCharsets.UTF_8)),
        files.get(0).get(0).get("content"));
    assertEquals(
        List.of("SKILL.md", "scripts/query.mjs"),
        files.get(1).stream().map(file -> file.get("path")).toList());
    assertEquals(
        Base64.getEncoder().encodeToString("# 查询 ZH\n".getBytes(StandardCharsets.UTF_8)),
        files.get(1).get(0).get("content"));
    assertEquals(
        List.of("SKILL.md", "references/commands.md"),
        files.get(2).stream().map(file -> file.get("path")).toList());
    assertThrows(IllegalStateException.class, () -> code.registerSkill("unknown-skill", "en"));
  }

  @Test
  void pythonHelperStillReadsClasspathResource() throws Exception {
    var runtime = mock(AgentRuntimeClient.class);
    var code = new RuntimeCodeClient(runtime, new PlatformSkillLibrary(tempDir));
    assertFalse(code.pythonHelper().isBlank());
  }
}
