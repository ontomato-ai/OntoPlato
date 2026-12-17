package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.util.DslUtil;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/** Uses the ordinary ontology row and field boundary for native knowledge operations. */
@Component
public class EpistemeAuthority {
    private final OntologyQueryService queries;
    private final UserPermissionSvc permissions;
    private final AdminService metadata;
    public EpistemeAuthority(OntologyQueryService queries, UserPermissionSvc permissions, AdminService metadata) {
        this.queries = queries; this.permissions = permissions; this.metadata = metadata;
    }

    public void require(User user, String type, String id) {
        if (id == null || id.isBlank()) throw new IllegalArgumentException("Object identity is required");
        var access = access(user);
        var definitions = (List<?>) metadata.getJSONRule(user.getDomainId()).get("classDef");
        var definition = definitions.stream().map(JSONObject::from).filter(item -> type.equals(item.getString("className"))).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("Unknown target type"));
        String key = DslUtil.getPrimaryKey(definition);
        var object = JSONObject.of("idx", 0, "variable", "member", "class", type,
            "conditions", JSONObject.of("properties", JSONObject.of("field", key, "operator", "=", "value", id)));
        var step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))),
            "output", JSONObject.of("to_user", true, "fields", JSONArray.of(JSONObject.of("variable", "member", "field", key, "as", "id")),
            "limit", JSONObject.of("count", 1)));
        var result = JSONObject.from(queries.execute(JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step))), access));
        var data = result.getJSONArray("data");
        if (Boolean.FALSE.equals(result.getBoolean("success")) || data == null || data.isEmpty()
            || data.getJSONObject(0).getJSONArray("answer") == null || data.getJSONObject(0).getJSONArray("answer").isEmpty())
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Knowledge object is unavailable in the caller's scope");
    }

    public QueryAccessService.Access access(User user) {
        return new QueryAccessService.Access(user, permissions.getDataPermission(user.getId(), user.getDomainId()), null, null, null)
            .withOriginSessionToken(io.ontomato.dataengine.util.SaTokenSession.currentInteractiveTokenFor(user.getId(), user.getDomainId()));
    }

    public void requireMember(User user, String memberId) {
        // A newly selected collaborator need not have appeared in an earlier request lookup.
        if (!user.getId().equals(memberId)) permissions.resolveRoles(memberId, user.getDomainId());
        if (!user.getId().equals(memberId) && !permissions.hasResolvedDomainMember(memberId, user.getDomainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The responsible person must belong to this domain");
    }

    public void requireProperty(User user, String type, String property) {
        if (property == null || property.isBlank()) return;
        var schema = JSONObject.from(queries.schema(List.of(type), access(user)));
        boolean visible = schema.getJSONArray("classes").stream().map(JSONObject::from)
            .flatMap(definition -> definition.getJSONArray("attrs").stream()).map(JSONObject::from)
            .anyMatch(attribute -> property.equals(attribute.getString("name")));
        if (!visible) throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The assertion property is unavailable");
    }

    public void requireRelationship(User user, String type, String relationship) {
        var schema = JSONObject.from(queries.schema(List.of(type), access(user)));
        if (schema.getJSONArray("relationships").stream().map(JSONObject::from).noneMatch(item -> relationship.equals(item.getString("name"))))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The assertion relationship is unavailable");
    }
}
