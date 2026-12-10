package io.ontomato.dataengine.controller.sys;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import java.util.List;
import java.util.stream.Stream;

import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.controller.sys.GovernanceOperationSchemas.*;

public final class GovernanceOperationDeclarations {
    private static final String GOVERNANCE_PATH = "/panel/governance/";
    private static final String COPY = "panels.governance.";
    private static final String CONFIRMATION = "panels.confirmation.";
    private static final LabelSource GOVERNANCE_COPY = new LabelSource("governance_panel", COPY);
    private static final LabelSource CONFIRMATION_COPY = new LabelSource("governance_panel", CONFIRMATION);
    private static final String TARGET_ID = "target.primaryKey";
    private static final String SAVED_ID_PATH = "data.id";
    private static final String RECIPIENT = "data.recipient";
    private static final JSONObject NO_TARGET = of("source", "none");
    private static final JSONObject DRAFT = of("source", "draft");

    private static final Owner MEMBER = new Owner("User", "user", "users", "USER");
    private static final Owner ATTRIBUTE = new Owner("PermissionAttribute", "permissionAttribute", "permission-attributes",
            "PERMISSION_ATTRIBUTE");
    private static final Owner ROLE = new Owner("Role", "role", "roles", "ROLE");
    private static final Owner POLICY = new Owner("PermissionPolicy", "policy", "policies", "PERMISSION_POLICY");
    private static final Owner UNIT = new Owner("OrgUnit", "orgUnit", "org-units", "ORG_UNIT");
    private static final Owner MEMBERSHIP = new Owner("OrgMembership", "orgMembership", "org-memberships", "ORG_MEMBERSHIP");
    private static final Owner POSITION = new Owner("OrgPosition", "orgPosition", "org-positions", "ORG_POSITION");
    private static final Owner GRANT = new Owner("OrgGrant", "orgGrant", "org-grants", "ORG_GRANT");
    private static final List<String> POLICY_DEPENDENTS = types(POLICY, ROLE, MEMBER);
    private static final List<String> OBJECT_PERMISSION_DEPENDENTS = List.of(
            "platform:PermissionPolicy",
            "platform:Role",
            "platform:User",
            "platform:ProductPanel",
            "platform:ProductProjection",
            "platform:SDKComponent",
            "platform:AgentDefinition",
            "platform:MetricView",
            "platform:Function",
            "platform:Action",
            "platform:Workflow",
            "platform:Trigger",
            "platform:Application");
    private static final List<String> ATTRIBUTE_DEPENDENTS = types(ATTRIBUTE, POLICY, MEMBER);

    private GovernanceOperationDeclarations() {}

    public static List<Declaration> declarations() {
        return Stream.of(members(), attributes(), roles(), policies(), organization())
                .flatMap(List::stream)
                .map(operation -> new Declaration(operation, GOVERNANCE_COPY, CONFIRMATION_COPY))
                .toList();
    }

    private static List<JSONObject> members() {
        var issueKeys = action(MEMBER, "users.issueApiKeyBatch", NO_TARGET, UserController.Operations.API_KEYS_ISSUE_BATCH,
                schema(of("scope", of("type", "string", "enum", List.of("all", "selected")),
                        "userIds", array(ID), "regenerate", BOOLEAN), "scope"),
                schema(of("issuedCount", COUNT, "skippedCount", COUNT), "issuedCount", "skippedCount"))
                .fluentPut("request", request(MEMBER.path("issue-api-key-batch"), "USER_API_KEY_BATCH_FAILED", "issueApiKeyBatch")
                        .fluentPut("defaults", of("regenerate", false)))
                .fluentPut("availability", availability("refusals", "operationRefusals"))
                .fluentPut("impact", impact("issueUserApiKeyBatchImpact")
                        .fluentPut("path", MEMBER.path("api-key/batch/inspect"))
                        .fluentPut("dataSchema", counts(false, "targetCount", "existingKeyCount", "overwriteCount", "issueCount"))
                        .fluentPut("failureCode", "USER_API_KEY_BATCH_FAILED")
                        .fluentPut("failureKey", error("inspectApiKeyBatch"))
                        .fluentPut("ownerRefusalCode", true)
                        .fluentPut("totalField", "targetCount"))
                .fluentPut("result", result(types(MEMBER), identity("data.issuedUserIds", MEMBER))
                        .fluentPut("fields", List.of("issuedCount", "skippedCount"))
                        .fluentPut("download", of("from", "data.csv", "titleKey", MEMBER.label("operations.issueApiKeyBatch"),
                                "summaryKey", MEMBER.label("apiKeysIssued"))));
        return List.of(
                save(MEMBER, UserController.Operations.SAVE, types(MEMBER, ROLE), identity("data.changedRoleIds", ROLE))
                        .fluentPut("secretFields", List.of("/loginPasswd")),
                delete(MEMBER, "users.remove", "user", UserController.Operations.REMOVE, "remove",
                        "USER_REMOVE_FAILED", "deleteRecord", "removed", impact("removeUserImpact"),
                        types(MEMBER, ROLE, UNIT, MEMBERSHIP, POSITION, GRANT))
                        .fluentPut("batch", true)
                        .fluentPut("availability", availability("refusals", "operationRefusals")),
                selected(MEMBER, "users.resetPassword", "user", UserController.Operations.RESET_PASSWORD,
                        schema(of("newPassword", ID), "newPassword"), SAVED_ID,
                        "reset-password", "USER_RESET_PASSWORD_FAILED", "resetUserPassword",
                        result(types(MEMBER), identity(TARGET_ID, MEMBER)).fluentPut("fields", List.of("id")))
                        .fluentPut("secretFields", List.of("/newPassword"))
                        .fluentPut("doneKey", MEMBER.label("passwordReset"))
                        .fluentPut("fields", of("newPassword", of("format", "password",
                                "titleKey", MEMBER.label("newPassword.title"),
                                "descriptionKey", MEMBER.label("newPassword.description")))),
                action(MEMBER, "users.addMember", NO_TARGET, UserController.Operations.ADD,
                        schema(of("userId", ID, "loginCode", ID, "roleIds", array(ID))), SAVED_ID)
                        .fluentPut("request", request(MEMBER.path("add-member"), "USER_ADD_MEMBER_FAILED", "addDomainMember"))
                        .fluentPut("result", result(types(MEMBER, ROLE),
                                identity(SAVED_ID_PATH, MEMBER), identity("input.roleIds", ROLE).fluentPut("optional", true))),
                selected(MEMBER, "users.revokeApiKey", "user", UserController.Operations.API_KEY_REVOKE, EMPTY, SAVED_ID,
                        "revoke-api-key", "USER_API_KEY_FAILED", "revokeUserApiKeys",
                        result(types(MEMBER), identity(TARGET_ID, MEMBER)))
                        .fluentPut("doneKey", MEMBER.label("apiKeyRevoked"))
                        .fluentPut("impact", impact("revokeUserApiKeyImpact"))
                        .fluentPut("availability", availability("refusals", "operationRefusals")),
                issueKeys,
                special(MEMBER, "users.accessContext", "member",
                        List.of(AuthorizationPolicies.READ, UserController.Operations.READ, RoleController.Operations.READ),
                        schema(of("inspectingPolicyId", ID)),
                        "Java authorization owns entry roots and policy change admission; the Java member, role and policy directories own the member-role and role-policy assignments and names that Workbench joins to build the member access options."),
                special(MEMBER, "users.inspectAccess", "member", AuthorizationPolicies.READ, inspectAccess(false),
                        "Java authorization owns entry roots, workflow action references and effective-access decisions; Workbench owns object-detail mappings, panel dependencies, product catalog labels and distribution facts used to construct and present the decision."),
                policyWrite(MEMBER, "users.grantAccess", NO_TARGET, policyGrantInput(true),
                        policyCounts("grantedEntryCount", "grantedObjectCount"), "entries:grant", "input.policyId"));
    }

    private static List<JSONObject> attributes() {
        var defineAccess = availability("decision", "defineAccess");
        return List.of(
                save(ATTRIBUTE, UserController.Operations.ATTRIBUTES_DEFINE, ATTRIBUTE_DEPENDENTS)
                        .fluentPut("availability", defineAccess),
                delete(ATTRIBUTE, "permissionAttributes.delete", "attribute", UserController.Operations.ATTRIBUTES_DEFINE,
                        "delete", "PERMISSION_ATTRIBUTE_DELETE_FAILED", "deleteRecord", "deleted",
                        impact("deletePermissionAttributeImpact"), ATTRIBUTE_DEPENDENTS)
                        .fluentPut("availability", defineAccess));
    }

    private static List<JSONObject> roles() {
        return List.of(
                save(ROLE, RoleController.Operations.SAVE, types(ROLE, MEMBER, GRANT, POLICY),
                        identity("data.changedUserIds", MEMBER), identity("data.changedPolicyIds", POLICY)),
                delete(ROLE, "roles.delete", "role", RoleController.Operations.DELETE, "delete",
                        "ROLE_DELETE_FAILED", "deleteRecord", "deleted", impact("deleteRoleImpact"), types(ROLE, MEMBER, GRANT))
                        .fluentPut("availability", availability("refusal", "deleteRefusal")),
                roleRelation("roles.addMembers", "add-members", "userIds", MEMBER),
                roleRelation("roles.removeMembers", "remove-members", "userIds", MEMBER),
                roleRelation("roles.addPolicies", "add-policies", "policyIds", POLICY),
                roleRelation("roles.removePolicies", "remove-policies", "policyIds", POLICY));
    }

    private static List<JSONObject> policies() {
        return List.of(
                save(POLICY, AuthorizationPolicies.CHANGE, POLICY_DEPENDENTS),
                delete(POLICY, "permissionPolicies.delete", "policy", AuthorizationPolicies.CHANGE, "delete",
                        "PERMISSION_POLICY_DELETE_FAILED", "deleteRecord", "deleted",
                        impact("deletePermissionPolicyImpact"), types(POLICY, ROLE))
                        .fluentPut("availability", availability("refusal", "deleteRefusal")),
                special(POLICY, "permissionPolicies.previewEntryGrant", "policy", AuthorizationPolicies.READ,
                        schema(of("entryIds", array(ID)), "entryIds"),
                        "Java authorization owns entry roots, existing grants, workflow action references and grant restrictions; Java governance owns policy usage and role names; Workbench owns object-detail mappings, panel dependencies and the product catalog labels and distribution facts for grant candidates."),
                policyWrite(POLICY, "permissionPolicies.grantEntries", target("policy"), policyGrantInput(false),
                        policyCounts("grantedEntryCount", "grantedObjectCount"), "entries:grant", TARGET_ID),
                special(POLICY, "permissionPolicies.previewEntryRevoke", "policy", AuthorizationPolicies.READ,
                        schema(of("entryId", ID), "entryId"),
                        "Java authorization owns entry roots and existing grants and Java governance owns policy usage counts and roles; Workbench owns object-detail mappings and panel dependencies needed to determine which grants are still used by other entries."),
                policyWrite(POLICY, "permissionPolicies.revokeEntries", target("policy"), policyGrantInput(false),
                        policyCounts("revokedEntryCount", "revokedObjectCount"), "entries:revoke", TARGET_ID),
                special(POLICY, "permissionPolicies.listPending", "policy", AuthorizationPolicies.READ, EMPTY,
                        "Java authorization owns pending grants and change admission and Java governance owns policy usage and role names; Workbench owns the product catalog labels for the pending targets."),
                operation(POLICY, "permissionPolicies.listPendingSummary", "action", "read", NO_TARGET,
                        AuthorizationPolicies.READ, EMPTY, JSON_RESULT)
                        .fluentPut("request", request(POLICY.path("pending/summary"), "PERMISSION_POLICY_PENDING_UNAVAILABLE",
                                "listPendingGrants").fluentPut("dataSchema", pendingSummary())),
                policyWrite(POLICY, "permissionPolicies.resolvePending", target("policy"), pendingResolutions(),
                        schema(of("policyId", ID, "resolvedCount", COUNT), "policyId", "resolvedCount"), "pending:resolve", TARGET_ID),
                action(POLICY, "permissionPolicies.changeObjectPermission", NO_TARGET, AuthorizationPolicies.CHANGE,
                        changeObjectPermissionInput(), changeObjectPermissionResult())
                        .fluentPut("request", request("/authorization/objects/change",
                                "OBJECT_PERMISSION_CHANGE_REFUSED", "ownerRequestFailed")
                                .fluentPut("transport", "productOwner"))
                        .fluentPut("result", result(OBJECT_PERMISSION_DEPENDENTS, identity("data.policyId", POLICY))
                                .fluentPut("fields", List.of("kind", "id", "policyId", "action", "changed"))),
                special(POLICY, "permissionPolicies.inspectAccess", "policy", AuthorizationPolicies.READ, inspectAccess(true),
                        "Java authorization owns the selected policy's entry roots, workflow action references and effective-access decisions; Workbench owns object-detail mappings, panel dependencies, product catalog labels and distribution facts used to construct and present the decision."));
    }

    private static List<JSONObject> organization() {
        var grantSave = save(GRANT, OrganizationController.Operations.GRANT_SAVE, types(GRANT, UNIT))
                .fluentPut("create", false)
                .fluentPut("request", request(GRANT.path("save"), "ORG_GRANT_SAVE_FAILED", "saveOrgGrant"))
                .fluentPut("result", grantResult(SAVED_ID_PATH).fluentPut("removeWhen", "data.deleted"));
        return List.of(
                save(UNIT, OrganizationController.Operations.UNIT_SAVE, types(UNIT)),
                delete(UNIT, "orgUnits.delete", "orgUnit", OrganizationController.Operations.UNIT_DELETE, "delete",
                        "ORG_UNIT_DELETE_FAILED", "deleteRecord", "deleted", impact("deleteOrgUnitImpact")
                                .fluentPut("path", UNIT.path("delete/inspect"))
                                .fluentPut("dataSchema", counts(true, "descendantCount", "memberCount", "positionCount",
                                        "grantCount", "sharedScopeCount"))
                                .fluentPut("failureCode", "ORG_UNIT_DELETE_INSPECT_FAILED")
                                .fluentPut("failureStatus", 502)
                                .fluentPut("failureKey", error("inspectOrgUnitDeletion")),
                        types(UNIT, MEMBERSHIP, POSITION, GRANT))
                        .fluentPut("availability", availability("refusal", "deleteRefusal")),
                selected(UNIT, "orgUnits.addMember", "orgUnit", OrganizationController.Operations.MEMBERSHIP_ADD,
                        schema(of("userId", ID), "userId"), membershipResult(false),
                        "add-member", "ORG_UNIT_ADD_MEMBER_FAILED", "addOrgUnitMember",
                        result(types(UNIT, MEMBERSHIP), identity(TARGET_ID, UNIT), identity(SAVED_ID_PATH, MEMBERSHIP))),
                selected(MEMBERSHIP, "orgMemberships.setLocked", "membership", OrganizationController.Operations.MEMBERSHIP_LOCK,
                        schema(of("locked", BOOLEAN), "locked"), membershipResult(true),
                        "set-locked", "ORG_MEMBERSHIP_LOCK_FAILED", "updateOrgMembershipLock",
                        result(types(MEMBERSHIP, UNIT), identity(SAVED_ID_PATH, MEMBERSHIP), identity("data.orgId", UNIT))),
                delete(MEMBERSHIP, "orgMemberships.remove", "membership", OrganizationController.Operations.MEMBERSHIP_REMOVE,
                        "remove", "ORG_MEMBERSHIP_REMOVE_FAILED", "removeOrgUnitMember", "removed",
                        impact("removeOrgMembershipImpact").fluentPut("path", MEMBERSHIP.path("remove/inspect"))
                                .fluentPut("failureCode", "ORG_MEMBERSHIP_REMOVE_INSPECT_FAILED")
                                .fluentPut("failureKey", error("inspectRemovalImpact")).fluentPut("failureStatus", 502)
                                .fluentPut("list", of("field", "positions", "separatorKey",
                                        CONFIRMATION + "removeOrgMembershipPositionsSeparator", "emptyKey",
                                        CONFIRMATION + "removeOrgMembershipImpactNoPositions")),
                        types(MEMBERSHIP, UNIT, POSITION, GRANT), identity("data.orgId", UNIT))
                        .fluentPut("availability", availability("refusal", "deleteRefusal")),
                save(POSITION, OrganizationController.Operations.POSITION_SAVE, types(POSITION, UNIT), identity("data.orgId", UNIT)),
                delete(POSITION, "orgPositions.delete", "position", OrganizationController.Operations.POSITION_DELETE, "delete",
                        "ORG_POSITION_DELETE_FAILED", "deleteOrgPosition", "deleted",
                        impact("deleteOrgPositionImpact").fluentPut("path", POSITION.path("delete/inspect"))
                                .fluentPut("failureCode", "ORG_POSITION_DELETE_INSPECT_FAILED")
                                .fluentPut("failureKey", error("inspectRemovalImpact")).fluentPut("failureStatus", 502)
                                .fluentPut("defaults", of("roleCount", 0, "scopeCount", 0)),
                        types(POSITION, UNIT, GRANT), identity("data.orgId", UNIT))
                        .fluentPut("availability", availability("refusal", "deleteRefusal")),
                grantSave,
                delete(GRANT, "orgGrants.delete", "grant", OrganizationController.Operations.GRANT_DELETE, "delete",
                        "ORG_GRANT_DELETE_FAILED", "deleteOrgGrant", "deleted",
                        impact("deleteOrgGrantImpact"), types(GRANT, UNIT))
                        .fluentPut("result", grantResult(TARGET_ID).fluentPut("fields", List.of())));
    }

    private static JSONObject save(Owner owner, String permission, List<String> types, JSONObject... related) {
        var objects = Stream.concat(Stream.of(identity(SAVED_ID_PATH, owner)), Stream.of(related)).toList();
        return operation(owner, owner.type() + ".save", "form.save", "write", DRAFT, permission, SAVE, SAVED_ID)
                .fluentPut("create", true)
                .fluentPut("formErrorKeys", of("draft", error("draftIdPresent"), "existing", error("targetIdMismatch")))
                .fluentPut("request", request(owner.path("save"), owner.errorPrefix() + "_SAVE_FAILED", "saveRecord"))
                .fluentPut("result", of("objectTypes", types, "objects", objects));
    }

    private static JSONObject roleRelation(String id, String path, String inputField, Owner related) {
        return selected(ROLE, id, "role", RoleController.Operations.SAVE,
                schema(of(inputField, array(ID).fluentPut("minItems", 1)), inputField), SAVED_ID,
                path, "ROLE_RELATION_WRITE_FAILED", "updateRoleAssignments",
                result(types(ROLE, MEMBER, POLICY), identity(TARGET_ID, ROLE), identity("input." + inputField, related)))
                .fluentPut("availability", availability("refusal", "assignRefusal"));
    }

    private static JSONObject policyWrite(Owner owner, String id, JSONObject target, JSONObject inputSchema,
            JSONObject resultSchema, String endpoint, String policySource) {
        var request = request("/authorization/policies/" + endpoint, "POLICY_GRANT_WRITE_REFUSED", "ownerRequestFailed")
                .fluentPut("transport", "productOwner");
        var declaration = action(owner, id, target, AuthorizationPolicies.CHANGE, inputSchema, resultSchema)
                .fluentPut("request", request)
                .fluentPut("result", result(POLICY_DEPENDENTS, identity(policySource, POLICY))
                        .fluentPut("fields", resultSchema.get("required")));
        if (TARGET_ID.equals(policySource)) {
            request.put("targetField", "policyId");
            declaration.put("record", record(POLICY));
        }
        return declaration;
    }

    private static JSONObject policyCounts(String entryCount, String objectCount) {
        return schema(of("policyId", ID, entryCount, COUNT, objectCount, COUNT), "policyId", entryCount, objectCount);
    }

    private static JSONObject delete(Owner owner, String id, String input, String permission,
            String endpoint, String failureCode, String failure, String done, JSONObject impact,
            List<String> types, JSONObject... related) {
        var target = identity(TARGET_ID, owner);
        var objects = Stream.concat(Stream.of(target), Stream.of(related)).toList();
        return selected(owner, id, input, permission, EMPTY, EMPTY, endpoint, failureCode, failure,
                of("fields", List.of(), "objectTypes", types, "objects", objects, "removed", List.of(target)))
                .fluentPut("doneKey", owner.label(done))
                .fluentPut("impact", impact);
    }

    private static JSONObject grantResult(String from) {
        var grant = identity(from, GRANT);
        return result(types(GRANT, UNIT), grant, of("from", RECIPIENT))
                .fluentPut("removed", List.of(grant))
                .fluentPut("includeType", identity(RECIPIENT, POSITION));
    }

    private static JSONObject selected(Owner owner, String id, String input, String permission,
            JSONObject inputSchema, JSONObject resultSchema, String endpoint, String failureCode, String failure,
            JSONObject result) {
        return action(owner, id, target(input), permission, inputSchema, resultSchema)
                .fluentPut("record", record(owner))
                .fluentPut("request", request(owner.path(endpoint), failureCode, failure).fluentPut("targetField", "id"))
                .fluentPut("result", result);
    }

    private static JSONObject special(Owner owner, String id, String input, Object permission,
            JSONObject inputSchema, String reason) {
        return operation(owner, id, "action", "read", target(input), permission, inputSchema, JSON_RESULT)
                .fluentPut("special", of("implementation", id, "reason", reason));
    }

    private static JSONObject action(Owner owner, String id, JSONObject target, String permission,
            JSONObject inputSchema, JSONObject resultSchema) {
        return operation(owner, id, "action", "write", target, permission, inputSchema, resultSchema);
    }

    private static JSONObject operation(Owner owner, String id, String kind, String effect, JSONObject target,
            Object permission, JSONObject inputSchema, JSONObject resultSchema) {
        return of("id", id, "objectType", owner.type(), "labelKey", owner.label("operations." + id.substring(id.lastIndexOf('.') + 1)),
                "kind", kind, "effect", effect, "target", target, "batch", false, "permission", permission,
                "inputSchema", inputSchema, "resultSchema", resultSchema, "requestErrorKey", error("ownerRequestFailed"));
    }

    private static JSONObject request(String path, String failureCode, String failure) {
        return of("path", path, "failureCode", failureCode, "failureKey", error(failure));
    }

    private static JSONObject record(Owner owner) {
        return request(owner.path("record"), owner.errorPrefix() + "_UNAVAILABLE", "readTarget");
    }

    private static JSONObject impact(String summary) {
        return of("summaryKey", CONFIRMATION + summary);
    }

    private static JSONObject availability(String kind, String read) {
        return of("kind", kind, "read", read);
    }

    private static JSONObject result(List<String> types, JSONObject... objects) {
        return of("objectTypes", types, "objects", List.of(objects));
    }

    private static JSONObject target(String input) {
        return of("source", "input", "input", input);
    }

    private static JSONObject identity(String from, Owner owner) {
        return of("from", from, "objectType", owner.type());
    }

    private static List<String> types(Owner... owners) {
        return Stream.of(owners).map(Owner::type).toList();
    }

    private static String error(String failure) {
        return COPY + "error." + failure;
    }

    private record Owner(String name, String copy, String path, String errorPrefix) {
        String type() {
            return "platform:" + name;
        }

        String label(String key) {
            return COPY + copy + "." + key;
        }

        String path(String endpoint) {
            return GOVERNANCE_PATH + path + "/" + endpoint;
        }
    }
}
