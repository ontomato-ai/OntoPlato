package io.ontomato.dataengine.service.agent;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.LangService;
import java.util.Map;
import org.springframework.stereotype.Service;

/** The ontology provider's shipped labels; names authored in the domain are retained. */
@Service
public class OntologyAgentLabels {
  private static final Map<String,String> BUILTINS=Map.of(OntologyAgentStore.RETRIEVER,"OntologyAgent.retrieval",
      ActionCreationService.AGENT,"OntologyAgent.action");
  private static final Map<String,String> DEFAULT_NAMES=Map.of(OntologyAgentStore.RETRIEVER,"Data retrieval",
      ActionCreationService.AGENT,"Action creation");
  static final String USE_DENIED_KEY="OntologyAgent.useDenied";
  private final LangService language;
  public OntologyAgentLabels(LangService language) { this.language=language; }
  public JSONObject localize(String agentId,JSONObject agent,String locale) {
    String prefix=BUILTINS.get(agentId);
    if(prefix==null) return agent;
    var result=new JSONObject(agent);
    result.put("name",language.get(locale,prefix+".name"));
    result.put("description",language.get(locale,prefix+".description"));
    return result;
  }
  public String useDenied(String agentId,String locale) {
    String name=localizedName(agentId,locale);
    String template=language.get(locale,USE_DENIED_KEY);
    if(template==null || template.isBlank() || USE_DENIED_KEY.equals(template)) {
      return "The current account does not have permission to use "+name+". Please contact an administrator.";
    }
    return template.replace("{agent}",name);
  }
  private String localizedName(String agentId,String locale) {
    String prefix=BUILTINS.get(agentId);
    String fallback=DEFAULT_NAMES.getOrDefault(agentId,agentId);
    if(prefix==null) return fallback;
    String key=prefix+".name";
    String translated=language.get(locale,key);
    return translated==null || translated.isBlank() || key.equals(translated) ? fallback : translated;
  }
}
