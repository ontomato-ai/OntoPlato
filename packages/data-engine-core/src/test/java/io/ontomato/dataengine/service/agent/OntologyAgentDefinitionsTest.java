package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.RuntimeCodeClient;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient.SkillVersion;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class OntologyAgentDefinitionsTest {
  @TempDir Path tempDir;

  private AgentRuntimeClient runtime;
  private RuntimeCodeClient code;
  private OntologyAgentModelSettings models;
  private OntologyAgentDefinitions definitions;
  private List<Map<String, Object>> publishedRefs;
  private List<List<Map<String, String>>> publishedFiles;

  private void writeSkillFile(String relative, String content) throws Exception {
    Path file = tempDir.resolve(relative);
    Files.createDirectories(file.getParent());
    Files.writeString(file, content, StandardCharsets.UTF_8);
  }

  @BeforeEach
  void setup() throws Exception {
    writeSkillFile("en/ontoplato-data-retrieval/SKILL.md", "# Data Retrieval EN\n");
    writeSkillFile("en/ontoplato-data-retrieval/scripts/dataset.mjs", "console.log('ds');\n");
    writeSkillFile("zh/ontoplato-data-retrieval/SKILL.md", "# 取数交付 ZH\n");
    writeSkillFile("zh/ontoplato-data-retrieval/scripts/dataset.mjs", "console.log('ds');\n");
    writeSkillFile("en/ontoplato-capability-builder/SKILL.md", "# Capability Builder EN\n");
    writeSkillFile("en/ontoplato-capability-builder/references/function-package.md", "fn\n");
    writeSkillFile("en/ontoplato-capability-builder/scripts/generation.mjs", "console.log('gen');\n");
    writeSkillFile("zh/ontoplato-capability-builder/SKILL.md", "# 能力构建 ZH\n");
    writeSkillFile("zh/ontoplato-capability-builder/scripts/generation.mjs", "console.log('gen');\n");

    runtime = mock(AgentRuntimeClient.class);
    code = mock(RuntimeCodeClient.class);
    models = mock(OntologyAgentModelSettings.class);
    definitions = new OntologyAgentDefinitions(runtime, code, models, new PlatformSkillLibrary(tempDir));
    publishedRefs = new ArrayList<>();
    publishedFiles = new ArrayList<>();

    String digest = "a".repeat(64);
    when(code.registerSkill(eq("ontoplato-query"), anyString()))
        .thenReturn(new SkillVersion(RuntimeCodeClient.SKILL, digest));
    when(runtime.publishSkill(anyString(), anyMap(), anyList()))
        .thenAnswer(
            call -> {
              publishedRefs.add(call.getArgument(1));
              publishedFiles.add(call.getArgument(2));
              return new SkillVersion(call.getArgument(1), digest);
            });
  }

  private static List<String> names(List<SkillVersion> skills) {
    return skills.stream().map(skill -> skill.skill().get("name").toString()).toList();
  }

  @Test
  void retrieverDefinitionShowsWhatItsRunsCarry() throws Exception {
    when(models.selection("domain", OntologyAgentStore.RETRIEVER)).thenReturn(com.alibaba.fastjson2.JSONObject.of("modelId", "chat"));
    var skills = definitions.publish("zh-CN");
    var run = definitions.definition("domain", "zh-CN", 60_000, skills);
    var shown = definitions.retrieverDefinition("zh-CN");

    assertEquals(run.getString("systemPrompt"), shown.getString("systemPrompt"));
    assertEquals(names(skills), OntologyAgentDefinitions.RETRIEVER_SKILLS.stream().map(skill -> skill.get("name")).toList());
    // The page shows each skill as the run loads it: at the start.
    var runSkills = (List<?>) run.get("skills");
    assertTrue(runSkills.stream().allMatch(skill -> ((SkillVersion) skill).preload()));
    for (var skill : (List<?>) shown.get("skills")) assertEquals(true, ((Map<?, ?>) skill).get("preload"));
    assertEquals(List.of(), shown.get("delegationTargets"));
  }

  @Test
  void retrievalPublishesPlatformQueryAndDataRetrievalForRequestedLanguage() throws Exception {
    var skills = definitions.publish("zh-CN");

    assertEquals(List.of("ontoplato-query", "ontoplato-data-retrieval"), names(skills));
    verify(code).registerSkill("ontoplato-query", "zh-CN");
    assertEquals(List.of(PlatformSkillLibrary.skillRef("ontoplato-data-retrieval")), publishedRefs);
    assertEquals(
        List.of("SKILL.md", "scripts/dataset.mjs"),
        publishedFiles.getFirst().stream().map(file -> file.get("path")).toList());
    assertEquals(
        Base64.getEncoder().encodeToString("# 取数交付 ZH\n".getBytes(StandardCharsets.UTF_8)),
        publishedFiles.getFirst().getFirst().get("content"));
  }

  @Test
  void generationAgentsPublishPlatformQueryAndCapabilityBuilderWithoutDynamicInjection() throws Exception {
    assertEquals(
        List.of("ontoplato-query", "ontoplato-capability-builder"),
        names(definitions.publishGeneration("en")));
    assertEquals(
        List.of("ontoplato-query", "ontoplato-capability-builder"),
        names(definitions.publishMetricView("zh")));
    assertEquals(
        List.of("ontoplato-query", "ontoplato-capability-builder"),
        names(definitions.publishActionCreation("zh-CN")));

    verify(code).registerSkill("ontoplato-query", "en");
    verify(code).registerSkill("ontoplato-query", "zh");
    verify(code).registerSkill("ontoplato-query", "zh-CN");
    assertEquals(
        List.of("SKILL.md", "references/function-package.md", "scripts/generation.mjs"),
        publishedFiles.get(0).stream().map(file -> file.get("path")).toList());
    // Chinese fixture intentionally omits references/ to prove no dynamic sourceContract injection happens.
    assertEquals(
        List.of("SKILL.md", "scripts/generation.mjs"),
        publishedFiles.get(1).stream().map(file -> file.get("path")).toList());
    assertEquals(
        Base64.getEncoder().encodeToString("# 能力构建 ZH\n".getBytes(StandardCharsets.UTF_8)),
        publishedFiles.get(1).getFirst().get("content"));
  }

  @Test
  void agentDefinitionsMarkOnlyTheirOwnPreloadSkills() {
    when(models.selection(eq("d"), anyString())).thenReturn(JSONObject.of("modelId", null));
    var retrieval = definitions.definition("d", "en", 1000, List.of(
        new SkillVersion(RuntimeCodeClient.SKILL, "a".repeat(64)),
        new SkillVersion(OntologyAgentDefinitions.DATASET_SKILL, "b".repeat(64))));
    var retrievalSkills = retrieval.getList("skills", SkillVersion.class);
    assertTrue(retrievalSkills.get(0).preload());
    assertTrue(retrievalSkills.get(1).preload());
    assertFalse(retrieval.containsKey("openingKnowledgeLimit"));

    var generationSkills = List.of(
        new SkillVersion(OntologyAgentDefinitions.DATASET_SKILL, "a".repeat(64)),
        new SkillVersion(OntologyAgentDefinitions.GENERATION_SKILL, "b".repeat(64)));
    var generation = definitions.generation("d", "action", "prompt", "en", 1000, generationSkills)
        .getList("skills", SkillVersion.class);
    assertFalse(generation.get(0).preload());
    assertTrue(generation.get(1).preload());

    var metric = definitions.metricView("d", "prompt", "en", 1000,
        List.of(new SkillVersion(OntologyAgentDefinitions.METRICVIEW_SKILL, "c".repeat(64))))
        .getList("skills", SkillVersion.class);
    assertTrue(metric.getFirst().preload());
    assertFalse(definitions.generation("d", "action", "prompt", "en", 1000, generationSkills)
        .getString("systemPrompt").contains("name: ontoplato-capability-builder"));
  }
}
