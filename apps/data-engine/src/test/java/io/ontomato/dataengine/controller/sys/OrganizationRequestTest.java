package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.lang.reflect.Proxy;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import com.alibaba.fastjson2.JSON;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.OrganizationWorld;
import io.ontomato.dataengine.util.SpringBeanUtil;

/**
 * The HTTP entries for saving a whole position and a whole organization grant: their own paths (so their own API
 * permission codes), and JSON bodies whose missing relations are rejected instead of being read as "clear".
 */
class OrganizationRequestTest {

    OrganizationWorld world;
    MockMvc mvc;
    String head;

    @BeforeEach
    void setUp() throws Exception {
        world = OrganizationWorld.staffed();
        head = world.positionId("Head");
        GenericApplicationContext context = new GenericApplicationContext();
        User admin = (User) Proxy.newProxyInstance(User.class.getClassLoader(), new Class<?>[] { User.class },
                (proxy, method, args) -> switch (method.getName()) {
                    case "getId" -> "admin";
                    case "getDomainId" -> "A";
                    default -> null;
                });
        var identity = org.mockito.Mockito.mock(SaTokenIdentityService.class);
        org.mockito.Mockito.when(identity.getCurrentUser()).thenReturn(admin);
        context.getBeanFactory().registerSingleton("identity", identity);
        context.refresh();
        new SpringBeanUtil().setApplicationContext(context);
        mvc = MockMvcBuilders.standaloneSetup(new OrganizationController(world.organization)).build();
    }

    Map<String, Object> headState() {
        return Map.of(
                "name", world.positions.records().stream().filter(p -> p.getId().equals(head)).findFirst().orElseThrow().getName(),
                "assignees", world.assignments.records().stream().filter(a -> a.getPositionId().equals(head))
                        .map(SysOrgPositionAssignment::getUserId).collect(Collectors.toSet()),
                "roles", world.grants.records().stream().filter(g -> g.getSourceId().equals(head))
                        .map(SysOrgRoleGrant::getRoleId).collect(Collectors.toSet()),
                "scopes", world.scopes.records().stream().filter(g -> g.getSourceId().equals(head))
                        .map(scope -> scope.getScopeType() + ":" + scope.getTargetId()).collect(Collectors.toSet()));
    }

    void post(String path, String body) throws Exception {
        mvc.perform(MockMvcRequestBuilders.post(path).contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk());
    }

    @Test
    void theReplacedEntriesAreGone() throws Exception {
        for (String path : List.of("/organization/position/save", "/organization/subtree/roles/replace",
                "/organization/sync/relations/save", "/organization/sync/memberships/save")) {
            mvc.perform(MockMvcRequestBuilders.post(path).contentType(MediaType.APPLICATION_JSON).content("{}"))
                    .andExpect(status().isNotFound());
        }
    }

    @Test
    void bodiesWithoutTheRelationsChangeNothing() throws Exception {
        Map<String, Object> before = headState();
        String recipient = "{\"grantType\":\"position\",\"sourceId\":\"" + head + "\"}";
        for (String[] request : List.of(
                new String[] { "/organization/position/state/save",
                        "{\"id\":\"" + head + "\",\"orgId\":\"sales\",\"name\":\"Renamed\",\"description\":\"\"}" },
                new String[] { "/organization/grant/save",
                        "{\"original\":" + recipient + ",\"recipient\":" + recipient + ",\"roleIds\":[\"vip\"]}" },
                new String[] { "/organization/grant/save",
                        "{\"original\":" + recipient + ",\"recipient\":" + recipient + ",\"scopes\":[]}" })) {
            Exception error = assertThrows(Exception.class, () -> post(request[0], request[1]));
            assertInstanceOf(ServiceException.class, error.getCause(), request[1]);
            assertEquals(before, headState(), request[1]);
        }
    }

    @Test
    void anIncompleteOriginalIsRejectedBeforeAnyGrantChanges() throws Exception {
        Set<SysOrgRoleGrant> grants = Set.copyOf(world.grants.records());
        Set<SysOrgGrantScope> scopes = Set.copyOf(world.scopes.records());
        String recipient = "{\"grantType\":\"organization\",\"sourceId\":\"ops\"}";
        for (String original : List.of("{}", "{\"sourceId\":\"" + head + "\"}", "{\"grantType\":\"position\"}",
                "{\"grantType\":\"team\",\"sourceId\":\"" + head + "\"}")) {
            String body = "{\"original\":" + original + ",\"recipient\":" + recipient + ",\"roleIds\":[\"vip\"],\"scopes\":[]}";
            Exception error = assertThrows(Exception.class, () -> post("/organization/grant/save", body));
            assertInstanceOf(ServiceException.class, error.getCause(), body);
            assertEquals(grants, Set.copyOf(world.grants.records()), body);
            assertEquals(scopes, Set.copyOf(world.scopes.records()), body);
        }
        for (String scope : List.of("{\"targetId\":\"sales\"}", "{\"scopeType\":\"member\",\"targetId\":\"sales\"}")) {
            String body = "{\"original\":null,\"recipient\":" + recipient + ",\"roleIds\":[],\"scopes\":[" + scope + "]}";
            Exception error = assertThrows(Exception.class, () -> post("/organization/grant/save", body));
            assertInstanceOf(ServiceException.class, error.getCause(), body);
        }
        Exception error = assertThrows(Exception.class, () -> post("/organization/grant/delete", "{}"));
        assertInstanceOf(ServiceException.class, error.getCause());
        assertEquals(grants, Set.copyOf(world.grants.records()));
    }

    @Test
    void wholeBodiesReplaceThePositionAndItsGrant() throws Exception {
        String recipient = "{\"grantType\":\"position\",\"sourceId\":\"" + head + "\"}";
        post("/organization/grant/save", "{\"original\":" + recipient + ",\"recipient\":" + recipient
                + ",\"roleIds\":[\"vip\"],\"scopes\":[{\"scopeType\":\"member\",\"targetId\":\"east\",\"userId\":\"emp2\"}]}");
        post("/organization/position/state/save", "{\"id\":\"" + head + "\",\"orgId\":\"sales\",\"name\":\"Head\","
                + "\"description\":\"\",\"assigneeIds\":[]}");
        assertEquals(Map.of("name", "Head", "assignees", Set.of(), "roles", Set.of("vip"), "scopes", Set.of("member:east")),
                headState());

        post("/organization/grant/delete", recipient);
        assertEquals(Map.of("name", "Head", "assignees", Set.of(), "roles", Set.of(), "scopes", Set.of()), headState());
    }

    Map<String, Integer> memberships(String userId) {
        Map<String, Integer> result = new java.util.TreeMap<>();
        world.memberships.records().stream().filter(m -> m.getUserId().equals(userId))
                .forEach(m -> result.put(m.getOrgId(), m.getLocked()));
        return result;
    }

    Set<String> positions(String userId) {
        return world.assignments.records().stream().filter(a -> a.getUserId().equals(userId))
                .map(SysOrgPositionAssignment::getPositionId).collect(Collectors.toSet());
    }

    String response(String path, String body) throws Exception {
        return mvc.perform(MockMvcRequestBuilders.post(path).contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    @Test
    void theReplaceEntryWritesWholeMembershipsOfTheCurrentDomainAndCountsTheChangedUsers() throws Exception {
        // Positions, a lock or another domain in the body are not part of the request and have no effect.
        String result = response("/organization/membership/replace", "[{\"userId\":\"emp2\",\"orgIds\":[\"east\",\"sales\"],"
                + "\"positionIds\":[\"" + world.positionId("Clerk") + "\"],\"locked\":true,\"domainId\":\"B\"}]");
        assertEquals(1, JSON.parseObject(result).getIntValue("data"), result);
        assertEquals(Map.of("east", 0, "sales", 0), memberships("emp2"));
        assertEquals(Set.of(), positions("emp2"));

        Map<String, Integer> before = memberships("emp2");
        for (String body : List.of("[]", "[{\"userId\":\"emp2\"}]", "[{\"orgIds\":[]}]",
                "[{\"userId\":\"emp2\",\"orgIds\":[]},{\"userId\":\"emp2\",\"orgIds\":[]}]")) {
            Exception error = assertThrows(Exception.class, () -> post("/organization/membership/replace", body));
            assertInstanceOf(ServiceException.class, error.getCause(), body);
            assertEquals(before, memberships("emp2"), body);
        }
        String foreignUserBody = "[{\"userId\":\"bUser\",\"orgIds\":[]}]";
        Exception foreignError = assertThrows(Exception.class, () -> post("/organization/membership/replace", foreignUserBody));
        assertInstanceOf(OwnerRefusal.class, foreignError.getCause(), foreignUserBody);
        assertEquals(before, memberships("emp2"), foreignUserBody);
    }

    @Test
    void aLockNeedsAnExplicitValueAndKeepsTheMembershipUntilUnlocked() throws Exception {
        String clerk = world.positionId("Clerk");
        String emp1 = "{\"userId\":\"emp1\",\"orgId\":\"sales\"";
        for (String body : List.of(emp1 + "}", emp1 + ",\"locked\":null}")) {
            Exception error = assertThrows(Exception.class, () -> post("/organization/membership/lock", body));
            assertInstanceOf(ServiceException.class, error.getCause(), body);
        }
        post("/organization/membership/lock", emp1 + ",\"locked\":true}");
        assertEquals(Map.of("sales", 1), memberships("emp1"));
        Exception error = assertThrows(Exception.class, () -> post("/organization/membership/remove", emp1 + "}"));
        assertInstanceOf(OwnerRefusal.class, error.getCause());
        // A request without the value is never read as "unlock".
        assertThrows(Exception.class, () -> post("/organization/membership/lock", emp1 + "}"));
        assertEquals(Map.of("sales", 1), memberships("emp1"));
        assertEquals(Set.of(clerk), positions("emp1"));

        post("/organization/membership/lock", emp1 + ",\"locked\":false}");
        String removed = response("/organization/membership/remove", emp1 + "}");
        assertTrue(JSON.parseObject(removed).getBooleanValue("data"), removed);
        assertEquals(Map.of(), memberships("emp1"));
        assertEquals(Set.of(), positions("emp1"));
    }
}
