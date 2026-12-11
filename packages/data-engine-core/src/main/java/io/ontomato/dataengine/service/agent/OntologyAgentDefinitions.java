package io.ontomato.dataengine.service.agent;

import com.alibaba.fastjson2.*;
import io.ontomato.dataengine.service.RuntimeCodeClient;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient.SkillVersion;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

/** Ontology owns definitions and publishes unified platform skill packages; runtime only executes them. */
@Service
public class OntologyAgentDefinitions {
  private final AgentRuntimeClient runtime;
  private final RuntimeCodeClient code;
  private final OntologyAgentModelSettings models;
  private final PlatformSkillLibrary skills;

  public static final Map<String, Object> DATASET_SKILL =
      PlatformSkillLibrary.skillRef("ontoplato-data-retrieval");
  public static final Map<String, Object> CAPABILITY_BUILDER_SKILL =
      PlatformSkillLibrary.skillRef("ontoplato-capability-builder");
  public static final Map<String, Object> GENERATION_SKILL = CAPABILITY_BUILDER_SKILL;
  public static final Map<String, Object> METRICVIEW_SKILL = CAPABILITY_BUILDER_SKILL;

  @Autowired
  public OntologyAgentDefinitions(
      AgentRuntimeClient runtime,
      RuntimeCodeClient code,
      OntologyAgentModelSettings models,
      PlatformSkillLibrary skills) {
    this.runtime = runtime;
    this.code = code;
    this.models = models;
    this.skills = skills;
  }

  public OntologyAgentDefinitions(
      AgentRuntimeClient runtime,
      RuntimeCodeClient code,
      OntologyAgentModelSettings models) {
    this(runtime, code, models, new PlatformSkillLibrary());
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
    var dataset = publishPlatformSkill("ontology-retrieval-skills", DATASET_SKILL, language);
    return List.of(code.registerSkill((String) RuntimeCodeClient.SKILL.get("name"), language), dataset);
  }

  public List<SkillVersion> publishGeneration() throws Exception {
    return publishGeneration("en");
  }

  public List<SkillVersion> publishGeneration(String language) throws Exception {
    return publishGenerationSkills(GENERATION_SKILL, language);
  }

  public List<SkillVersion> publishActionCreation() throws Exception {
    return publishActionCreation("en");
  }

  public List<SkillVersion> publishActionCreation(String language) throws Exception {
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
    definition.putAll(models.selection(domain, OntologyGenerationService.agentId(kind)));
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

  /** The platform skills every retriever run carries, in the order its runs publish them; each is loaded at the start. */
  public static final List<Map<String, Object>> RETRIEVER_SKILLS = List.of(RuntimeCodeClient.SKILL, DATASET_SKILL);

  /** The retriever's instructions, as its runs are given them. */
  public String retrieverSystemPrompt(String language) {
    return prompt(language, "data-retrieval", "system") + "\n\n"
        + JSON.parseObject(resource("ontology-contracts/agent-artifact-markdown-prompt.json"), String.class);
  }

  /**
   * What the retriever runs with, for showing it: the platform defines it, so the agent page shows it read-only. It
   * delegates to no other agent.
   */
  public JSONObject retrieverDefinition(String language) {
    var shown = RETRIEVER_SKILLS.stream().map(skill -> {
      var preloaded = new LinkedHashMap<String, Object>(skill);
      preloaded.put("preload", true);
      return preloaded;
    }).toList();
    return JSONObject.of("systemPrompt", retrieverSystemPrompt(language), "skills", shown, "delegationTargets", List.of());
  }

  public JSONObject definition(String domain, String language, long remainingMs, List<SkillVersion> skills) {
    var loaded = skills;
    for (var skill : RETRIEVER_SKILLS) loaded = preload(loaded, skill);
    var definition = baseDefinition(domain, remainingMs, loaded);
    definition.put("agentId", OntologyAgentStore.RETRIEVER);
    definition.put("systemPrompt", retrieverSystemPrompt(language));
    definition.putAll(models.selection(domain, OntologyAgentStore.RETRIEVER));
    return definition;
  }
  /**
   * The conversational action creator: the action maker task prompt plus the generation skill, in
   * a persistent session. It has a write sandbox and can revise the files from the previous turn.
   */
  public JSONObject actionCreation(String domain, String prompt, String language, long remainingMs, List<SkillVersion> skills) {
    var value = baseDefinition(domain, remainingMs, preload(skills, GENERATION_SKILL));
    value.put("toolCallPolicy", TOOL_LOOP_POLICY);
    value.put("agentId", ActionCreationService.AGENT);
    value.putAll(models.selection(domain, ActionCreationService.AGENT));
    // The conversation guardrails go last: they are the rules the model must apply after reading
    // the action-maker task and the generation skill, not before them.
    value.put(
        "systemPrompt",
        prompt
            + "\n\n"
            + JSON.parseObject(
                resource("ontology-contracts/agent-artifact-markdown-prompt.json"), String.class)
            + "\n\n"
            + prompt(language, "generation", "action_creation"));
    return value;
  }

}
