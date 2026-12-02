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
  private final ActionCreationService actions;
  private final RetrieverAccess retrieverAccess;
  public AgentDirectory(AgentCaller callers,ActionCreationService actions,OntologyAgentLabels labels,RetrieverAccess retrieverAccess) {
    this.callers=callers; this.actions=actions;this.labels=labels;this.retrieverAccess=retrieverAccess;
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
    if (retrieverAllowed) {
      agents.add(JSONObject.of(
          "ref", OntologyAgentStore.retrieverRef(),
          "name", "Data retrieval",
          "description", "Answer data questions with retrieval results"
      ));
    }
    boolean actionAllowed = false;
    try {
      callers.requireQueryUser(executor);
      actions.authorize(executionOwner);
      actionAllowed = true;
      agents.add(JSONObject.of("ref",JSONObject.of("providerId","ontology","agentId",ActionCreationService.AGENT),"name","Action creation","description","Draft and test an action"));
    } catch (AgentHttpException denied) {
      if (denied.status() != 403 || !"CREATE_FORBIDDEN".equals(denied.code())) throw denied;
    } catch (org.springframework.web.server.ResponseStatusException denied) {
      if (denied.getStatusCode().value() != 403) throw denied;
    }
    if (agentId != null && !agentId.isBlank()) {
      if (OntologyAgentStore.RETRIEVER.equals(agentId) && !retrieverAllowed) {
        throw new AgentHttpException(403, "AGENT_USE_DENIED", labels.useDenied(agentId, language));
      }
      if (ActionCreationService.AGENT.equals(agentId) && !actionAllowed) {
        throw new AgentHttpException(403, "AGENT_USE_DENIED", labels.useDenied(agentId, language));
      }
    }
    for(int index=0;index<agents.size();index++) {
      var entry=agents.getJSONObject(index);
      agents.set(index,labels.localize(entry.getJSONObject("ref").getString("agentId"),entry,language));
    }
    return JSONObject.of("agents",agents);
  }
}
