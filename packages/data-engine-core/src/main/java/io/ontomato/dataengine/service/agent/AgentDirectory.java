package io.ontomato.dataengine.service.agent;

import com.alibaba.fastjson2.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.util.Set;
import org.springframework.stereotype.Service;

/** Definition owners authorize their own entries; the directory stores no definition or permission copy. */
@Service
public class AgentDirectory {
  private final AgentCaller callers;
  private final OntologyAgentLabels labels;
  private final RetrieverAccess retrieverAccess;
  private final OntologyAgentDefinitions definitions;

  public AgentDirectory(AgentCaller callers,OntologyAgentLabels labels,RetrieverAccess retrieverAccess,OntologyAgentDefinitions definitions) {
    this.callers=callers; this.labels=labels;this.retrieverAccess=retrieverAccess; this.definitions=definitions;
  }
  public JSONObject list(JSONObject actor,String domain,String language) { return list(actor,domain,language,null,null,null); }
  public JSONObject list(JSONObject actor,String domain,String language,JSONObject executionActor) { return list(actor,domain,language,executionActor,null,null); }
  public JSONObject list(JSONObject actor,String domain,String language,JSONObject executionActor,String agentId) { return list(actor,domain,language,executionActor,agentId,null); }
  public JSONObject list(JSONObject actor,String domain,String language,JSONObject executionActor,String agentId,Set<String> listedAgentIds) {
    var restored=callers.restore(actor,domain);
    var executor=callers.executionUser(restored,executionActor);
    var executionOwner=new OntologyAgentStore.Owner(executor.getId(),domain);
    var agents=new JSONArray();
    boolean retrieverListed = listedAgentIds != null && listedAgentIds.contains(OntologyAgentStore.RETRIEVER);
    boolean retrieverAllowed = retrieverListed || retrieverAccess.decide(retrieverAccess.subject(executionOwner), Verb.USE).allowed();
    var stored = definitions.readRetrieverDefinition(domain);
    String storedName = stored.getString("name");
    String storedDescription = stored.containsKey("description") ? stored.getString("description") : null;
    if (retrieverAllowed) {
      var entry = new JSONObject();
      entry.put("ref", OntologyAgentStore.retrieverRef());
      entry.put("name", storedName);
      entry.put("description", storedDescription);
      agents.add(entry);
    }
    if (agentId != null && !agentId.isBlank()) {
      if (OntologyAgentStore.RETRIEVER.equals(agentId) && !retrieverAllowed) {
        throw new AgentHttpException(403, "AGENT_USE_DENIED", labels.useDenied(agentId, storedName, language));
      }
    }
    for(int index=0;index<agents.size();index++) {
      var entry=agents.getJSONObject(index);
      agents.set(index,labels.localize(entry.getJSONObject("ref").getString("agentId"),entry,language));
    }
    return JSONObject.of("agents",agents);
  }
}
