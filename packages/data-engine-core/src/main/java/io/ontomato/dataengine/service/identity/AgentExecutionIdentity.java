package io.ontomato.dataengine.service.identity;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SaTokenSession;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class AgentExecutionIdentity {
  public record Actor(String userId, String domainId) {}
  public record Option(String id, String name) {}
  public record Selected(String id, String name, boolean available,
      @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) String reason) {}

  private final UserSvc users;
  private final DomainMembershipSvc memberships;

  public Actor operator(HttpServletRequest request) {
    String token = request.getHeader("tk"), key = request.getHeader("X-API-Key");
    User user = token != null && !token.isBlank() ? SaTokenSession.getUserByToken(token) :
      key != null && !key.isBlank() ? users.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(key)) : null;
    if (user == null || user.getDomainId() == null)
      throw new AgentHttpException(401, "UNAUTHENTICATED", "A current domain user credential is required");
    var actor = new Actor(user.getId(), user.getDomainId());
    requireInitiator(actor);
    return actor;
  }
  public void requireInitiator(Actor actor) { requireTarget(actor.domainId(), actor.userId()); }
  public List<Option> options(String domainId, String keyword, int pageNum, int pageSize) {
    return users.getUserInfoPage(pageNum, pageSize, keyword, domainId).getData().stream()
      .filter(DomainMembershipSvc::active).map(user -> new Option(user.getId(), user.getUserName())).toList();
  }
  public Selected selected(String domainId, String userId) {
    var member = memberships.memberStatus(userId, domainId);
    return new Selected(member.id(), member.name(), member.available(), member.reason());
  }
  public User requireTarget(String domainId, String userId) {
    if (domainId == null || domainId.isBlank() || userId == null || userId.isBlank())
      throw new AgentHttpException(403, "EXECUTION_USER_INVALID", "An enabled domain member is required");
    var member = memberships.identity(userId, domainId);
    if (member == null || !member.isEnable() || !domainId.equals(member.getDomainId()))
      throw new AgentHttpException(403, "EXECUTION_USER_INVALID", "An enabled domain member is required");
    return member;
  }
}
