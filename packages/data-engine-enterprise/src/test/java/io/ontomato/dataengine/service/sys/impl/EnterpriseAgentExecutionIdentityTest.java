package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.EnterpriseAuthorizationSubjects;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.AgentExecutionSettings;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

class EnterpriseAgentExecutionIdentityTest {
  private EnterpriseAgentExecutionIdentity identity(DomainIdentityContractTest.Fixture f) {
    return new EnterpriseAgentExecutionIdentity(f.userSvc, f.memberships);
  }
  @Test void restoresTheOriginalOperatorInTheCurrentDomain() throws Exception {
    var f = new DomainIdentityContractTest.Fixture();
    var role = new io.ontomato.dataengine.dao.sys.SysRole();
    role.setId("governance"); role.setRoleName("governance"); role.setDomainId("A"); role.setRoleType(1);
    f.roleDao.insert(role); f.roleSvc.addUserRolesRlt("admin-a",java.util.Set.of(role.getId()),"A");
    var identity = identity(f);
    var request = new MockHttpServletRequest();
    request.addHeader("tk",f.login("admin-a","A"));
    var actor = identity.operator(request);
    assertEquals(new AgentExecutionIdentity.Actor("admin-a","A"),actor);
    assertThrows(AgentHttpException.class,()->identity.operator(requestWith("tk","ap2.invalid")));
    assertThrows(AgentHttpException.class,()->identity.operator(requestWith("tk",f.login("superAdmin",null))));
    String key=f.userSvc.generateApiKey("alice","A");
    assertEquals(new AgentExecutionIdentity.Actor("alice","A"),identity.operator(requestWith("X-API-Key",key)));
  }
  private MockHttpServletRequest requestWith(String header,String value) {
    var request = new MockHttpServletRequest(); request.addHeader(header,value); return request;
  }
  @Test void targetMustRemainAnEnabledRealMemberOfTheSameDomain() throws Exception {
    var f = new DomainIdentityContractTest.Fixture(); var identity=identity(f);
    assertEquals("alice",identity.requireTarget("A","alice").getId());
    assertThrows(AgentHttpException.class,()->identity.requireTarget("A","only-b"));
    assertThrows(AgentHttpException.class,()->identity.requireTarget("A","superAdmin"));
    assertThrows(AgentHttpException.class,()->identity.requireTarget(null,"superAdmin"));
    var disabled=new SysUser(); disabled.setEnable(0); f.userDao.updateSelective("alice",disabled);
    assertThrows(AgentHttpException.class,()->identity.requireTarget("A","alice"));
    assertTrue(identity.options("A","",1,20).stream().noneMatch(user->user.id().equals("alice")));
    disabled.setEnable(1); disabled.setActive(0); f.userDao.updateSelective("alice",disabled);
    assertThrows(AgentHttpException.class,()->identity.requireTarget("A","alice"));
    var f2=new DomainIdentityContractTest.Fixture();var identity2=identity(f2);
    f2.userSvc.deleteByIds(java.util.Set.of("alice"),"A");
    assertThrows(AgentHttpException.class,()->identity2.requireTarget("A","alice"));
    assertEquals("alice",identity2.requireTarget("B","alice").getId());
  }
  @Test void selectedMemberIsIndependentOfPaginationAndVisibleWithoutTheMemberList() throws Exception {
    var f = new DomainIdentityContractTest.Fixture();
    var role = new io.ontomato.dataengine.dao.sys.SysRole();
    role.setId("governance"); role.setRoleName("governance"); role.setDomainId("A"); role.setRoleType(1);
    f.roleDao.insert(role); f.roleSvc.addUserRolesRlt("admin-a", java.util.Set.of(role.getId()), "A");
    for (int i = 1; i <= 21; i++) {
      var user = new SysUser(); user.setId("member-"+i); user.setLoginCode(user.getId());
      user.setUserName("Member "+i); user.setActive(1); user.setEnable(1);
      f.userDao.insert(user); f.memberships.add(user.getId(), "A", false);
    }
    // Alice and admin-a precede these members: member-19 is the twenty-first member.
    String selected = "member-19";
    var keys = org.mockito.Mockito.mock(io.ontomato.dataengine.service.identity.UserCredentials.class);
    var settings = new AgentExecutionSettings(identity(f), keys, subjects(f));
    var http = org.springframework.test.web.servlet.setup.MockMvcBuilders.standaloneSetup(
      new io.ontomato.dataengine.controller.AgentExecutionController(
        new io.ontomato.dataengine.service.WorkbenchServiceAuthentication("service"), settings, (language, key) -> key))
      .setMessageConverters(new org.springframework.http.converter.json.MappingJackson2HttpMessageConverter()).build();
    var json = new com.fasterxml.jackson.databind.ObjectMapper();
    String admin = f.login("admin-a", "A"), reader = f.login("alice", "A");
    var response = http.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
      .get("/platform/agent-execution/options").header("tk", admin).param("selected", selected))
      .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.status().isOk()).andReturn().getResponse();
    var result = json.readTree(response.getContentAsString());
    assertEquals(20, result.get("users").size());
    assertFalse(java.util.stream.StreamSupport.stream(result.get("users").spliterator(), false)
      .anyMatch(user -> selected.equals(user.get("id").asText())));
    assertEquals("Member 19", result.at("/selected/name").asText());
    assertTrue(result.at("/selected/available").asBoolean());
    var reasons = new java.util.HashSet<String>();
    for (int state = 0; state < 4; state++) {
      if (state == 1) f.userDao.updateSelective(selected, disabled(0, 1));
      if (state == 2) f.userDao.updateSelective(selected, disabled(1, 0));
      if (state == 3) {
        f.userDao.updateSelective(selected, disabled(1, 1));
        f.memberDao.deleteById(f.memberships.get(selected, "A").getId());
      }
      response = http.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
        .get("/platform/agent-execution/options").header("tk", reader).param("selected", selected))
        .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.status().isOk()).andReturn().getResponse();
      result = json.readTree(response.getContentAsString());
      assertEquals(0, result.get("users").size());
      assertFalse(result.get("canSetExecutionUser").asBoolean());
      assertEquals("Member 19", result.at("/selected/name").asText());
      assertEquals(state == 0, result.at("/selected/available").asBoolean());
      if (state > 0) {
        assertFalse(result.at("/selected/reason").asText().isBlank());
        reasons.add(result.at("/selected/reason").asText());
      }
      assertFalse(result.get("selected").has("apiKey"));
    }
    assertEquals(java.util.Set.of("disabled", "deleted", "not-member"), reasons);
    org.mockito.Mockito.verifyNoInteractions(keys);
  }

  @Test void registeredOptionsKeepTheLegacyEffectiveAdministratorCandidateRange() throws Exception {
    var f = new DomainIdentityContractTest.Fixture();
    var role = new SysRole();
    role.setId("execution-admin"); role.setRoleName("execution-admin"); role.setDomainId("A"); role.setRoleType(1);
    f.roleDao.insert(role);
    f.roleSvc.addUserRolesRlt("alice", Set.of(role.getId()), "A");
    f.units.records().add(SysOrgUnit.builder().id("team").domainId("A").parentId("0").name("Team").build());
    f.orgGrants.records().add(SysOrgRoleGrant.builder().id("team-admin").domainId("A")
      .grantType(SysOrgRoleGrant.ORGANIZATION).sourceId("team").roleId(role.getId()).build());
    for (var id : List.of("candidate-one", "candidate-two", "candidate-disabled", "candidate-foreign")) {
      f.userDao.insert(DomainIdentityContractTest.account(id));
      f.memberships.add(id, id.equals("candidate-foreign") ? "B" : "A", false);
    }
    f.userDao.updateSelective("candidate-disabled", disabled(0, 1));
    f.orgMembers.records().add(SysOrgMembership.builder().id("team-member").domainId("A")
      .orgId("team").userId("candidate-one").build());

    var subjects = subjects(f);
    var settings = new AgentExecutionSettings(identity(f), mock(UserCredentials.class), subjects);
    var first = new AgentExecutionIdentity.Option("candidate-one", "candidate-one");
    var second = new AgentExecutionIdentity.Option("candidate-two", "candidate-two");
    record AdministratorCase(String userId, boolean administrator) {}
    for (var caller : List.of(
        new AdministratorCase("alice", true),
        new AdministratorCase("candidate-one", true),
        new AdministratorCase("admin-a", false),
        new AdministratorCase("candidate-two", false))) {
      f.request(f.login(caller.userId(), "A"), "/platform/agent-execution/options");
      var roles = subjects.resolveRoles("A", caller.userId());
      assertEquals(caller.administrator(), roles.administrator(), caller.userId());
      var subject = new SubjectContext(new VerifiedIdentity("A", caller.userId(), CredentialLimit.UNRESTRICTED),
        roles, Map.of(), Set.of(), Set.of());
      var old = settings.options(f.servlet, "candidate", 1, 10, null);
      assertEquals(caller.administrator(), old.canSetExecutionUser(), caller.userId());
      assertEquals(caller.administrator() ? List.of(first, second) : List.of(), old.users(), caller.userId());
      assertEquals(old.users(), settings.options(subject, "candidate", 1, 10), caller.userId());
      assertEquals(caller.administrator() ? List.of(second) : List.of(),
        settings.options(subject, "candidate", 2, 1), caller.userId());
    }
  }

  private EnterpriseAuthorizationSubjects subjects(DomainIdentityContractTest.Fixture f) {
    var members = mock(DomainMemberPolicy.class);
    when(members.require("A")).thenReturn(new PolicyRef("member", "policy", PolicyKind.OBJECT));
    return new EnterpriseAuthorizationSubjects(f.permissions, f.organization, members);
  }

  private SysUser disabled(int enabled, int active) {
    var user = new SysUser(); user.setEnable(enabled); user.setActive(active); return user;
  }

}
