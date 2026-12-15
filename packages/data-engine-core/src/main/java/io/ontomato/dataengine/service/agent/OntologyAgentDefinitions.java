package io.ontomato.dataengine.service.agent;

import com.alibaba.fastjson2.*;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.PresetAgentCatalog;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.service.RuntimeCodeClient;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient.SkillVersion;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

/** Ontology owns definitions and publishes unified platform skill packages; runtime only executes them. */
@Service
public class OntologyAgentDefinitions {
  private static final Logger LOG = LoggerFactory.getLogger(OntologyAgentDefinitions.class);

  private final AgentRuntimeClient runtime;
  private final RuntimeCodeClient code;
  private final OntologyAgentModelSettings models;
  private final PlatformSkillLibrary skills;
  private final GovernedProductStorageService products;
  private final PresetAgentCatalog catalog;

  public static final Map<String, Object> CAPABILITY_BUILDER_SKILL =
      PlatformSkillLibrary.skillRef("ontoplato-capability-builder");
  public static final Map<String, Object> GENERATION_SKILL = CAPABILITY_BUILDER_SKILL;
  public static final Map<String, Object> METRICVIEW_SKILL = CAPABILITY_BUILDER_SKILL;

  public OntologyAgentDefinitions(
      AgentRuntimeClient runtime,
      RuntimeCodeClient code,
      OntologyAgentModelSettings models,
      PlatformSkillLibrary skills,
      GovernedProductStorageService products,
      PresetAgentCatalog catalog) {
    this.runtime = runtime;
    this.code = code;
    this.models = models;
    this.skills = skills;
    this.products = products;
    this.catalog = catalog;
  }

  /** Applies the provider entry's reader to the prepared run. Auxiliary callers use the definitions directly. */
  public static JSONObject withVisibility(JSONObject prepared, AgentVisibilityPrompt.Reader reader) {
    if (reader != null) {
      var definition = prepared.getJSONObject("definition");
      definition.put("systemPrompt", definition.getString("systemPrompt") + "\n\n" + AgentVisibilityPrompt.forReader(reader));
    }
    return prepared;
  }

  public String resource(String path) {
    try (var in = getClass().getResourceAsStream("/" + path)) {
      if (in == null) throw new IllegalStateException("Missing ontology resource: " + path);
      return new String(in.readAllBytes(), StandardCharsets.UTF_8);
    } catch (java.io.IOException e) {
      throw new IllegalStateException("Cannot read ontology resource", e);
    }
  }

  private String prompt(String language, String topic, String path) {
    String locale = language != null && language.startsWith("zh") ? "zh" : "en";
    String name = "ontology-prompts/" + locale + "/" + topic + "/" + path + ".md";
    if (getClass().getResource("/" + name) == null)
      name = "ontology-prompts/en/" + topic + "/" + path + ".md";
    return resource(name).trim();
  }

  public List<SkillVersion> publish() throws Exception {
    return publish("en");
  }

  public List<SkillVersion> publish(String language) throws Exception {
    return publish(null, language, null);
  }

  /**
   * Publishes the retriever's built-in platform skills from {@link PresetAgentCatalog} followed by any
   * domain-added platform or domain skills whose declared callbacks are supported by the ontology host.
   */
  public List<SkillVersion> publish(String domainId, String language, JSONObject storedDef) throws Exception {
    var result = new ArrayList<SkillVersion>();
    var seen = new HashSet<String>();
    var retriever = retrieverPreset();
    var supportedCallbacks = retriever.supportedCallbacks();
    String runtimeCodeSkillName = (String) RuntimeCodeClient.SKILL.get("name");

    for (JsonNode builtIn : retriever.builtInSkills()) {
      String name = builtIn.path("name").asText();
      boolean preload = builtIn.path("preload").asBoolean(false);
      SkillVersion published = runtimeCodeSkillName.equals(name)
          ? code.registerSkill(name, language)
          : publishPlatformSkill("ontology-retrieval-skills", PlatformSkillLibrary.skillRef(name), language);
      result.add(new SkillVersion(published.skill(), published.digest(), preload));
      seen.add(skillKey(published.skill()));
    }

    var extraSkills = storedDef == null ? null : storedDef.getJSONArray("skills");
    if (extraSkills != null) {
      for (int i = 0; i < extraSkills.size(); i++) {
        var entry = extraSkills.getJSONObject(i);
        if (entry == null) continue;
        var ns = entry.getJSONObject("namespace");
        String name = entry.getString("name");
        if (ns == null || name == null || name.isBlank()) continue;
        boolean preload = Boolean.TRUE.equals(entry.getBoolean("preload"));
        String nsKind = ns.getString("kind");

        if ("provider".equals(nsKind) && "platform".equals(ns.getString("provider"))) {
          var ref = PlatformSkillLibrary.skillRef(name);
          if (!seen.add(skillKey(ref))) continue;
          var files = skills.readSkillFiles(name, language);
          var unsupported = unsupportedCallbacks(files, supportedCallbacks);
          if (!unsupported.isEmpty()) {
            LOG.info("Skipping retriever extra platform skill {} with unsupported callbacks {}", name, unsupported);
            continue;
          }
          var published = runtime.publishSkill("ontology-retrieval-skills", ref, files);
          result.add(new SkillVersion(published.skill(), published.digest(), preload));
        } else if ("domain".equals(nsKind) && domainId != null && domainId.equals(ns.getString("domainId"))) {
          Map<String, Object> ref = Map.of("namespace", Map.of("kind", "domain", "domainId", domainId), "name", name);
          if (!seen.add(skillKey(ref))) continue;
          var files = readDomainSkillFiles(domainId, name);
          if (files == null) {
            LOG.info("Skipping missing domain skill {} configured on retriever in domain {}", name, domainId);
            continue;
          }
          var unsupported = unsupportedCallbacks(files, supportedCallbacks);
          if (!unsupported.isEmpty()) {
            LOG.info("Skipping retriever extra domain skill {} with unsupported callbacks {}", name, unsupported);
            continue;
          }
          var published = runtime.publishSkill(domainId, "ontology-retrieval-skills", ref, files);
          result.add(new SkillVersion(published.skill(), published.digest(), preload));
        }
      }
    }
    return List.copyOf(result);
  }

  private PresetAgentCatalog.Preset retrieverPreset() {
    return catalog.findByKind("retrieval")
        .orElseThrow(() -> new IllegalStateException("Missing retrieval preset in PresetAgentCatalog"));
  }

  /** Reads the domain's stored ordinary definition for the Data Retrieval system agent, or an empty object when absent. */
  public JSONObject readRetrieverDefinition(String domainId) {
    var result = products.get(new ProductStorageTypes.GetInput(
        domainId, ProductStorageTypes.Kind.AGENT, List.of(OntologyAgentStore.RETRIEVER), null, false));
    if (result.items().isEmpty()) return new JSONObject();
    var parsed = JSON.parseObject(result.items().getFirst().definition().toString());
    return parsed == null ? new JSONObject() : parsed;
  }

  private List<Map<String, String>> readDomainSkillFiles(String domainId, String skillName) {
    var result = products.get(new ProductStorageTypes.GetInput(
        domainId, ProductStorageTypes.Kind.SKILL, List.of(skillName), null, false));
    if (result.items().isEmpty()) return null;
    var filesNode = result.items().getFirst().definition().path("files");
    if (!filesNode.isArray() || filesNode.isEmpty()) return null;
    var files = new ArrayList<Map<String, String>>(filesNode.size());
    for (var file : filesNode) {
      files.add(Map.of("path", file.path("path").asText(), "content", file.path("content").asText()));
    }
    return List.copyOf(files);
  }

  static List<String> unsupportedCallbacks(List<Map<String, String>> files, Set<String> supportedCallbacks) {
    for (var file : files) {
      if (!"ontoplato.json".equals(file.get("path"))) continue;
      String raw = new String(Base64.getDecoder().decode(file.get("content")), StandardCharsets.UTF_8);
      var parsed = JSON.parseObject(raw);
      if (parsed == null) return List.of();
      var callbacks = parsed.getList("callbacks", String.class);
      if (callbacks == null || callbacks.isEmpty()) return List.of();
      return callbacks.stream().filter(cb -> !supportedCallbacks.contains(cb)).toList();
    }
    return List.of();
  }

  @SuppressWarnings("unchecked")
  private static String skillKey(Map<String, Object> skill) {
    var ns = (Map<String, Object>) skill.get("namespace");
    String kind = String.valueOf(ns.get("kind"));
    String scope = "domain".equals(kind) ? String.valueOf(ns.get("domainId")) : String.valueOf(ns.get("provider"));
    return kind + ":" + scope + ":" + skill.get("name");
  }

  public List<SkillVersion> publishGeneration() throws Exception {
    return publishGeneration("en");
  }

  public List<SkillVersion> publishGeneration(String language) throws Exception {
    return publishGenerationSkills(GENERATION_SKILL, language);
  }

  private List<SkillVersion> publishGenerationSkills(Map<String, Object> generator, String language)
      throws Exception {
    return List.of(
        code.registerSkill((String) RuntimeCodeClient.SKILL.get("name"), language),
        publishPlatformSkill("ontology-generation-skills", generator, language));
  }

  private SkillVersion publishPlatformSkill(
      String correlation, Map<String, Object> skill, String language) throws Exception {
    var files = skills.readSkillFiles((String) skill.get("name"), language);
    return runtime.publishSkill(correlation, skill, files);
  }

  /**
   * Generation agents have no step limit of their own, so a model can spin on the same command; the runtime stops
   * such a run. The values are the ones the former host-side loop guard used.
   */
  static final Map<String, Object> TOOL_LOOP_POLICY = Map.of("maxCalls", 100, "maxSameShape", 12);
  public static final int RETRIEVAL_OPENING_KNOWLEDGE_LIMIT = 10;

  private static List<SkillVersion> preload(List<SkillVersion> skills, Map<String, Object> target) {
    return skills.stream()
        .map(skill -> skill.skill().equals(target) ? new SkillVersion(skill.skill(), skill.digest(), true) : skill)
        .toList();
  }

  private JSONObject baseDefinition(String domain, long remainingMs, List<SkillVersion> skills) {
    return JSONObject.of(
        "skills",
        skills,
        "externalMcp",
        List.of(),
        "delegationTargets",
        List.of(),
        "sandbox",
        Map.of(
            "limits",
            Map.of(
                "memoryBytes",
                16L * 1024 * 1024 * 1024,
                "wallTimeMs",
                Math.max(1, remainingMs),
                "cpuSeconds",
                Math.max(1, (remainingMs + 999) / 1000))));
  }

  public JSONObject generation(String domain, String kind, String prompt, String language, long remainingMs, List<SkillVersion> skills) {
    var definition = baseDefinition(domain, remainingMs, preload(skills, GENERATION_SKILL));
    definition.put("toolCallPolicy", TOOL_LOOP_POLICY);
    definition.put("agentId", OntologyGenerationService.agentId(kind));
    if (OntologyAgentModelSettings.TASK_KINDS.contains(kind)) {
      definition.putAll(models.selection(domain, OntologyGenerationService.agentId(kind)));
    } else {
      definition.put("modelId", null);
    }
    definition.put("systemPrompt", prompt + "\n\n" + JSON.parseObject(
            resource("ontology-contracts/agent-artifact-markdown-prompt.json"), String.class));
    return definition;
  }

  /** The MetricView generator is the retrieval companion agent; it owns its prompt and skill. */
  public static final String METRICVIEW_AGENT = "2b25aca0-869c-4644-8783-4a53894068bc";

  public List<SkillVersion> publishMetricView() throws Exception {
    return publishMetricView("en");
  }

  public List<SkillVersion> publishMetricView(String language) throws Exception {
    return publishGenerationSkills(METRICVIEW_SKILL, language);
  }

  public JSONObject metricView(String domain, String prompt, String language, long remainingMs, List<SkillVersion> skills) {
    var definition = baseDefinition(domain, remainingMs, preload(skills, METRICVIEW_SKILL));
    definition.put("toolCallPolicy", TOOL_LOOP_POLICY);
    definition.put("agentId", METRICVIEW_AGENT);
    definition.putAll(models.selection(domain, METRICVIEW_AGENT));
    definition.put(
        "systemPrompt",
        prompt
            + "\n\n"
            + JSON.parseObject(
                resource("ontology-contracts/agent-artifact-markdown-prompt.json"), String.class));
    return definition;
  }

  /** The retriever's instructions, as its runs are given them. */
  public String retrieverSystemPrompt(String language) {
    return prompt(language, "data-retrieval", "system") + "\n\n"
        + JSON.parseObject(resource("ontology-contracts/agent-artifact-markdown-prompt.json"), String.class);
  }

  public JSONObject definition(String domain, String language, long remainingMs, List<SkillVersion> skills) {
    return definition(domain, language, remainingMs, skills, readRetrieverDefinition(domain));
  }

  public JSONObject definition(
      String domain, String language, long remainingMs, List<SkillVersion> skills, JSONObject storedDef) {
    var definition = baseDefinition(domain, remainingMs, skills);
    definition.put("agentId", OntologyAgentStore.RETRIEVER);
    definition.put("systemPrompt", retrieverSystemPrompt(language));
    if (storedDef != null) {
      String engine = storedDef.getString("engine");
      if (engine != null && !engine.isBlank()) definition.put("engine", engine);
      var selection = storedDef.getJSONObject("modelSelection");
      if (selection != null) definition.putAll(selection);
      else definition.put("modelId", null);
      var mcpIds = storedDef.getJSONArray("enabledMcpServiceIds");
      if (mcpIds != null && !mcpIds.isEmpty()) {
        definition.put("externalMcp", mcpIds.stream().map(id -> Map.of("id", String.valueOf(id))).toList());
      }
      if (storedDef.containsKey("delegationTargets")) {
        definition.put("delegationTargets", storedDef.get("delegationTargets"));
      }
    } else {
      definition.put("modelId", null);
    }
    return definition;
  }
}
