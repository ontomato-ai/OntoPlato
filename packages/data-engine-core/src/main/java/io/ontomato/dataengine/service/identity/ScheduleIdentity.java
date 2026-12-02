package io.ontomato.dataengine.service.identity;

import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SaTokenSession;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

@Component
@RequiredArgsConstructor
public class ScheduleIdentity {
  private final UserSvc users;
  private final DomainMembershipSvc memberships;
  private final UserPermissionSvc permissions;
  public User creator(String domain, String creator) { return memberships.identity(creator, domain); }
  public UserDataPermission dataPermission(String domain, String creator) { return permissions.getDataPermission(creator, domain); }
  public String onlineToken() { return StpUtil.isLogin() ? StpUtil.getTokenValue() : null; }
  public String onlineApiKey() {
    var context = RequestContextHolder.getRequestAttributes();
    return context instanceof ServletRequestAttributes servlet ? servlet.getRequest().getHeader("X-API-Key") : null;
  }
  public boolean interactiveLogin() {
    String token = onlineToken();
    return token != null && !SaTokenSession.isApiKeySession(token);
  }
  public String issueKey(User user) { return users.issueInternalApiKey(user.getId(), user.getDomainId()); }
  public boolean accepts(String key, String domain, String creator) {
    if (key == null) return false;
    var member = users.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(key));
    return member != null && creator.equals(member.getId()) && domain.equals(member.getDomainId());
  }

  public String hostOwner(String creator) {
    return creator;
  }
}
