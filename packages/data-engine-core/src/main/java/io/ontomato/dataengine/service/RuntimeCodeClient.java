package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient.SkillVersion;
import io.ontomato.dataengine.service.agent.PlatformSkillLibrary;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

/** HTTP-only connection from the ontology host to the platform runtime. */
@Service
public class RuntimeCodeClient {
  public static final Map<String, Object> SKILL = PlatformSkillLibrary.skillRef("ontoplato-query");

  private final AgentRuntimeClient runtime;
  private final PlatformSkillLibrary skills;

  @Autowired
  public RuntimeCodeClient(AgentRuntimeClient runtime, PlatformSkillLibrary skills) {
    this.runtime = runtime;
    this.skills = skills;
  }

  public RuntimeCodeClient(AgentRuntimeClient runtime) {
    this(runtime, new PlatformSkillLibrary());
  }

  @org.springframework.context.event.EventListener(
      org.springframework.boot.context.event.ApplicationReadyEvent.class)
  public void publishAtStartup() {
    Thread.ofPlatform()
        .daemon()
        .name("platform-skill-publication")
        .start(
            () -> {
              String skillName = (String) SKILL.get("name");
              for (int attempt = 0; attempt < 30; attempt++) {
                try {
                  registerSkill(skillName, "zh");
                  registerSkill(skillName, "en");
                  return;
                } catch (Exception error) {
                  if (attempt == 29)
                    org.slf4j.LoggerFactory.getLogger(RuntimeCodeClient.class)
                        .warn(
                            "Platform skill publication failed; query admission will retry"
                                + " publication",
                            error);
                  try {
                    Thread.sleep(1000);
                  } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    return;
                  }
                }
              }
            });
  }

  public String ontologyUrl() {
    return runtime.ontologyUrl();
  }

  public String request(
      String domain, String correlation, String path, String method, Object body, String key)
      throws Exception {
    return runtime.text(domain, correlation, path, method, body, key);
  }

  public String requestMultipart(
      String domain,
      String correlation,
      Object metadata,
      List<ActionExecutionFiles.UploadedFile> uploadedFiles,
      String key,
      long timeoutMs) throws Exception {
    return runtime.postCodeExecutionMultipart(domain, correlation, key, metadata, uploadedFiles, timeoutMs);
  }

  private String classpathResource(String path) throws java.io.IOException {
    try (var in = getClass().getResourceAsStream("/" + path)) {
      if (in == null) throw new IllegalStateException("Classpath resource is missing: " + path);
      return new String(in.readAllBytes(), StandardCharsets.UTF_8);
    }
  }

  public String pythonHelper() throws java.io.IOException {
    return classpathResource("python/query_runtime.py");
  }

  public SkillVersion registerSkill() throws Exception {
    return registerSkill((String) SKILL.get("name"), "en");
  }

  public SkillVersion registerSkill(String name) throws Exception {
    return registerSkill(name, "en");
  }

  /** Publish one platform skill package from disk; callers name the skill and locale, never its files. */
  public SkillVersion registerSkill(String name, String language) throws Exception {
    List<Map<String, String>> files = skills.readSkillFiles(name, language);
    return runtime.publishSkill("platform-skill-registration", PlatformSkillLibrary.skillRef(name), files);
  }

  public JSONObject execution(String domain, String id) throws Exception {
    return JSON.parseObject(request(domain, id, "/v1/code-executions/" + id, "GET", null, null));
  }

  public String output(String domain, String id, String name) throws Exception {
    return request(
        domain,
        id,
        "/v1/code-executions/"
            + id
            + "/outputs/"
            + java.net.URLEncoder.encode(name, StandardCharsets.UTF_8),
        "GET",
        null,
        null);
  }

  public void closeIntent(String domain, String id) throws Exception {
    request(domain, id, "/v1/code-execution-intents/" + id + "/cancel", "POST", Map.of(), null);
  }

  public void cancel(String domain, String id) throws Exception {
    request(domain, id, "/v1/code-executions/" + id + "/cancel", "POST", Map.of(), null);
  }
}
