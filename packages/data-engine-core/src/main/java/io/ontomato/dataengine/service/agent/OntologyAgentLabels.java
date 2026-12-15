package io.ontomato.dataengine.service.agent;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.productstorage.PresetAgentCatalog;
import io.ontomato.dataengine.service.LangService;
import java.util.Map;
import org.springframework.stereotype.Service;

/** The ontology provider's shipped labels; domain-authored names and cleared descriptions are retained verbatim. */
@Service
public class OntologyAgentLabels {
  private static final Map<String,String> BUILTINS=Map.of(OntologyAgentStore.RETRIEVER,"OntologyAgent.retrieval");
  static final String USE_DENIED_KEY="OntologyAgent.useDenied";
  private final LangService language;
  private final PresetAgentCatalog catalog;

  public OntologyAgentLabels(LangService language, PresetAgentCatalog catalog) {
    this.language = language;
    this.catalog = catalog;
  }

  public JSONObject localize(String agentId, JSONObject agent, String locale) {
    String prefix = BUILTINS.get(agentId);
    if (prefix == null) return agent;
    var result = new JSONObject(agent);
    result.put("name", localizeName(agentId, result.getString("name"), locale));
    result.put("description", localizeDescription(agentId, result.getString("description"), locale));
    return result;
  }

  public String useDenied(String agentId, String locale) {
    return useDenied(agentId, null, locale);
  }

  public String useDenied(String agentId, String storedName, String locale) {
    String name = localizeName(agentId, storedName, locale);
    String template = language.get(locale, USE_DENIED_KEY);
    if (template == null || template.isBlank() || USE_DENIED_KEY.equals(template)) {
      return "The current account does not have permission to use " + name + ". Please contact an administrator.";
    }
    return template.replace("{agent}", name);
  }

  private String localizeName(String agentId, String current, String locale) {
    String shippedDefault = shippedDefaultName(agentId);
    if (current != null && !current.isBlank() && !current.equals(shippedDefault)) {
      return current;
    }
    return localizedField(agentId, locale, ".name", shippedDefault);
  }

  private String localizeDescription(String agentId, String current, String locale) {
    String shippedDefault = shippedDefaultDescription(agentId);
    if (current != null && !current.equals(shippedDefault)) {
      return current;
    }
    return localizedField(agentId, locale, ".description", shippedDefault);
  }

  public String localizedName(String agentId,String locale) {
    return localizedField(agentId,locale,".name",shippedDefaultName(agentId));
  }
  public String localizedDescription(String agentId,String locale) {
    return localizedField(agentId,locale,".description",shippedDefaultDescription(agentId));
  }

  private String shippedDefaultName(String agentId) {
    if (OntologyAgentStore.RETRIEVER.equals(agentId)) {
      return catalog.findByKind("retrieval").map(PresetAgentCatalog.Preset::defaultName).orElse(agentId);
    }
    return agentId;
  }

  private String shippedDefaultDescription(String agentId) {
    if (OntologyAgentStore.RETRIEVER.equals(agentId)) {
      return catalog.findByKind("retrieval").map(PresetAgentCatalog.Preset::defaultDescription).orElse("");
    }
    return "";
  }

  private String localizedField(String agentId,String locale,String suffix,String fallback) {
    String prefix=BUILTINS.get(agentId);
    if(prefix==null) return fallback;
    String key=prefix+suffix;
    String translated=language.get(locale,key);
    return translated==null || translated.isBlank() || key.equals(translated) ? fallback : translated;
  }
}
