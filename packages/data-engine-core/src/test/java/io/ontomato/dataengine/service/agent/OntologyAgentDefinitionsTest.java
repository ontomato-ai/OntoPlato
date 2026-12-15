package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.PresetAgentCatalog;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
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
  private GovernedProductStorageService products;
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
    writeSkillFile("en/extra-compatible/SKILL.md", "# Extra Compatible\n");
    writeSkillFile("en/extra-compatible/ontoplato.json", "{\"callbacks\":[\"retrieval\"]}\n");
    writeSkillFile("en/extra-incompatible/SKILL.md", "# Extra Incompatible\n");
    writeSkillFile("en/extra-incompatible/ontoplato.json", "{\"callbacks\":[\"app-builder\"]}\n");

    runtime = mock(AgentRuntimeClient.class);
    code = mock(RuntimeCodeClient.class);
    models = mock(OntologyAgentModelSettings.class);
    products = mock(GovernedProductStorageService.class);
    definitions = new OntologyAgentDefinitions(
        runtime, code, models, new PlatformSkillLibrary(tempDir), products, new PresetAgentCatalog(new ObjectMapper()));
    publishedRefs = new ArrayList<>();
    publishedFiles = new ArrayList<>();

    String digest = "a".repeat(64);
    when(code.registerSkill(eq("ontoplato-query"), anyString()))
        .thenReturn(new SkillVersion(RuntimeCodeClient.SKILL, digest));
    when(runtime.publishSkill(anyString(), anyMap(), anyList()))
        .thenAnswer(call -> {
          publishedRefs.add(call.getArgument(1));
          publishedFiles.add(call.getArgument(2));
          return new SkillVersion(call.getArgument(1), digest);
        });
    when(runtime.publishSkill(anyString(), anyString(), anyMap(), anyList()))
        .thenAnswer(call -> {
          publishedRefs.add(call.getArgument(2));
          publishedFiles.add(call.getArgument(3));
          return new SkillVersion(call.getArgument(2), digest);
        });
  }

  private static List<String> names(List<SkillVersion> skills) {
    return skills.stream().map(skill -> skill.skill().get("name").toString()).toList();
  }

  @Test
  void retrieverRunsConsumeStoredOrdinaryDefinitionAndMergeExtraPlatformAndDomainSkills() throws Exception {
    var mapper = new ObjectMapper();
    String domainSkillMd = Base64.getEncoder().encodeToString("# Domain Rule\n".getBytes(StandardCharsets.UTF_8));
    var storedDomainSkill = new ProductStorageTypes.StoredRecord(
        "domain", ProductStorageTypes.Kind.SKILL, "sales-rules", "u1", "Sales Rules", "ACTIVE", 1, "1", null, null,
        mapper.readTree("{\"files\":[{\"path\":\"SKILL.md\",\"content\":\"" + domainSkillMd + "\"}]}"), List.of());
    when(products.get(new ProductStorageTypes.GetInput("domain", ProductStorageTypes.Kind.SKILL, List.of("sales-rules"), null, false)))
        .thenReturn(new ProductStorageTypes.GetResult(List.of(storedDomainSkill), List.of()));

    var storedDef = JSONObject.parseObject("""
        {
          "engine": "pi",
          "modelSelection": {"modelId": "chat", "reasoningLevel": "low"},
          "enabledMcpServiceIds": ["mcp-1"],
          "delegationTargets": [{"providerId": "workbench", "agentId": "helper-1"}],
          "skills": [
            {"namespace": {"kind": "provider", "provider": "platform"}, "name": "extra-compatible", "preload": false},
            {"namespace": {"kind": "provider", "provider": "platform"}, "name": "extra-incompatible", "preload": true},
            {"namespace": {"kind": "domain", "domainId": "domain"}, "name": "sales-rules", "preload": true}
          ]
        }
        """);

    var skills = definitions.publish("domain", "en", storedDef);
    assertEquals(List.of("ontoplato-query", "ontoplato-data-retrieval", "extra-compatible", "sales-rules"), names(skills));
    assertTrue(skills.get(0).preload());
    assertTrue(skills.get(1).preload());
    assertFalse(skills.get(2).preload());
    assertTrue(skills.get(3).preload());
    verify(runtime).publishSkill(eq("domain"), eq("ontology-retrieval-skills"),
        eq(Map.of("namespace", Map.of("kind", "domain", "domainId", "domain"), "name", "sales-rules")), anyList());

    var run = definitions.definition("domain", "en", 60_000, skills, storedDef);
    assertEquals(definitions.retrieverSystemPrompt("en"), run.getString("systemPrompt"));
    assertEquals("chat", run.getString("modelId"));
    assertEquals("low", run.getString("reasoningLevel"));
    assertEquals("pi", run.getString("engine"));
    assertEquals(List.of(Map.of("id", "mcp-1")), run.get("externalMcp"));
    assertEquals(1, run.getJSONArray("delegationTargets").size());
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

    verify(code).registerSkill("ontoplato-query", "en");
    verify(code).registerSkill("ontoplato-query", "zh");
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
    when(products.get(any())).thenReturn(new ProductStorageTypes.GetResult(List.of(), List.of()));
    var datasetSkill = PlatformSkillLibrary.skillRef("ontoplato-data-retrieval");
    var retrieval = definitions.definition("d", "en", 1000, List.of(
        new SkillVersion(RuntimeCodeClient.SKILL, "a".repeat(64), true),
        new SkillVersion(datasetSkill, "b".repeat(64), true)));
    var retrievalSkills = retrieval.getList("skills", SkillVersion.class);
    assertTrue(retrievalSkills.get(0).preload());
    assertTrue(retrievalSkills.get(1).preload());
    assertFalse(retrieval.containsKey("openingKnowledgeLimit"));

    var generationSkills = List.of(
        new SkillVersion(datasetSkill, "a".repeat(64)),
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
