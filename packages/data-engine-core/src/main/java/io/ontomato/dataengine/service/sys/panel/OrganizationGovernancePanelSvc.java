package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.applyDraftOrSubmitted;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.describe;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.field;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.jsonField;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.nonBlank;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.numberStepperControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.option;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.optionList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.panelOption;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.putText;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.record;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.ref;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.section;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.selectControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.stringList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textControl;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantRecipient;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantScope;
import io.ontomato.dataengine.service.sys.OrganizationSvc.PositionDraft;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.Deque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

/**
 * Panel owner for {@code platform:OrgUnit}, {@code platform:OrgMembership},
 * {@code platform:OrgPosition}, and {@code platform:OrgGrant}.
 */
@Service
@RequiredArgsConstructor
public class OrganizationGovernancePanelSvc {
    private static final String UNIT_TYPE = "platform:OrgUnit";
    private static final String MEMBERSHIP_TYPE = "platform:OrgMembership";
    private static final String POSITION_TYPE = "platform:OrgPosition";
    private static final String GRANT_TYPE = "platform:OrgGrant";
    private static final String USER_TYPE = "platform:User";
    private static final String ROLE_TYPE = "platform:Role";

    private static final List<String> RELATIVE_SCOPE_TYPES = List.of(
            SysOrgGrantScope.SELF_DESCENDANTS,
            SysOrgGrantScope.SELF_SUBTREE,
            SysOrgGrantScope.SELF_ORGANIZATION);

    private static final Set<String> VALID_GRANT_TYPES = Set.of(
            SysOrgRoleGrant.ORGANIZATION,
            SysOrgRoleGrant.SUBTREE,
            SysOrgRoleGrant.POSITION);

    private static final Set<String> SCOPE_FIELD_POINTERS = Set.of(
            "/relativeTypes", "/subtreeIds", "/organizationIds", "/positionIds", "/memberKeys");

    private final OrganizationSvc organizationSvc;
    private final SysDomainMembershipDao domainMembershipDao;
    private final SysUserDao userDao;
    private final SysRoleDao roleDao;

    // -------------------------------------------------------------------------
    // platform:OrgUnit
    // -------------------------------------------------------------------------

    public long countUnits(String domainId) {
        return organizationSvc.countGraphRecords(domainId).units();
    }

    public JSONArray listUnits(String domainId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        JSONArray rows = new JSONArray();
        for (SysOrgUnit unit : ctx.orderedUnits()) {
            rows.add(toUnitRecord(ctx, unit));
        }
        return rows;
    }

    public JSONObject unitOptions(String domainId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        JSONArray options = new JSONArray();
        for (SysOrgUnit unit : ctx.orderedUnits()) {
            options.add(panelOption(unit.getId(), unit.getId(), ctx.unitPathText(unit.getId()), unit.getCode(), null));
        }
        return optionList(options, options.size());
    }

    public JSONObject resolveUnits(String domainId, List<String> ids, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        JSONArray options = new JSONArray();
        if (ids != null) {
            for (String id : ids) {
                if (id == null || id.isBlank()) continue;
                SysOrgUnit unit = ctx.unitsById.get(id);
                if (unit != null) {
                    options.add(panelOption(unit.getId(), unit.getId(), ctx.unitPathText(unit.getId()), unit.getCode(), null));
                }
            }
        }
        return optionList(options, options.size());
    }

    public JSONObject unitRecord(String domainId, String orgId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        SysOrgUnit unit = requireUnit(ctx, orgId, copy);
        return toUnitRecord(ctx, unit);
    }

    public JSONObject unitForm(String domainId, String orgId, JSONObject draft, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        SysOrgUnit unit = requireUnit(ctx, orgId, copy);
        return buildUnitForm(ctx, unit, null, draft, copy);
    }

    public JSONObject unitCreateForm(String domainId, String parentId, JSONObject draft, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        return buildUnitForm(ctx, null, nonBlank(parentId), draft, copy);
    }

    public JSONObject saveUnit(String domainId, String orgId, JSONObject request, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        String resolvedId = nonBlank(orgId) != null ? nonBlank(orgId) : (request == null ? null : nonBlank(request.getString("id")));
        SysOrgUnit existing = resolvedId == null ? null : requireUnit(ctx, resolvedId, copy);
        JSONObject incomingValues = request != null && request.getJSONObject("values") != null
                ? request.getJSONObject("values")
                : (request == null ? new JSONObject() : request);
        JSONObject saved = existing == null
                ? JSONObject.of(
                        "parentId", normalizeParentId(incomingValues.getString("parentId")),
                        "name", "",
                        "description", "",
                        "sort", 0)
                : unitFormValues(existing);
        List<String> submitted = stringList(request == null ? null : request.get("submittedFields"));
        JSONObject merged = applyDraftOrSubmitted(saved, incomingValues, submitted);
        List<ObjectNode> errors = validateUnitForm(ctx, existing, merged, copy);
        if (!errors.isEmpty()) {
            throw new GovernancePanelRefusal("ORG_UNIT_INVALID_FORM", copy.get("org.unit.error.invalidForm"), errors);
        }

        SysOrgUnit entity = new SysOrgUnit();
        entity.setId(existing == null ? null : existing.getId());
        entity.setParentId(normalizeParentId(merged.getString("parentId")));
        entity.setName(nonBlank(merged.getString("name")));
        if (existing != null) {
            entity.setCode(nonBlank(merged.getString("code")));
        }
        entity.setDescription(merged.getString("description"));
        Object rawSort = merged.get("sort");
        entity.setSort(rawSort instanceof Number n ? n.intValue() : 0);

        String savedId = organizationSvc.saveOrgUnit(entity, domainId);
        DomainOrgContext refreshed = loadContext(domainId);
        SysOrgUnit stored = requireUnit(refreshed, savedId, copy);
        return JSONObject.of("id", savedId, "record", toUnitRecord(refreshed, stored));
    }

    public JSONObject deleteUnit(String domainId, String orgId, GovernancePanelCopy copy) {
        String id = nonBlank(orgId);
        if (id == null || organizationSvc.unitCenter(domainId, id).isEmpty()) {
            throw new GovernancePanelRefusal("ORG_UNIT_NOT_FOUND", copy.get("org.unit.error.notFound"));
        }
        organizationSvc.deleteOrgUnit(id, domainId);
        return JSONObject.of("id", id, "deleted", true);
    }

    public JSONObject unitDeleteRefusal(String domainId, String orgId, GovernancePanelCopy copy) {
        String id = nonBlank(orgId);
        if (id == null || organizationSvc.unitCenter(domainId, id).isEmpty()) {
            throw new GovernancePanelRefusal("ORG_UNIT_NOT_FOUND", copy.get("org.unit.error.notFound"));
        }
        return JSONObject.of("reason", null);
    }

    public JSONObject inspectUnitDelete(String domainId, String orgId, GovernancePanelCopy copy) {
        String id = nonBlank(orgId);
        if (id == null || organizationSvc.unitCenter(domainId, id).isEmpty()) {
            throw new GovernancePanelRefusal("ORG_UNIT_NOT_FOUND", copy.get("org.unit.error.notFound"));
        }
        OrganizationSvc.OrgUnitDeleteImpact impact = organizationSvc.inspectDeleteOrgUnit(id, domainId);
        return JSONObject.of(
                "available", true,
                "unitName", impact.unitName(),
                "descendantCount", impact.descendantCount(),
                "memberCount", impact.memberCount(),
                "positionCount", impact.positionCount(),
                "grantCount", impact.grantCount(),
                "sharedScopeCount", impact.sharedScopeCount());
    }

    public record UnitMembersWithRemoveReasons(JSONArray value, Map<String, String> removeReasons) {}

    private record MembershipRows(JSONArray rows, List<SysOrgMembership> memberships) {}

    public JSONArray unitMembers(String domainId, String orgId, GovernancePanelCopy copy) {
        return unitMembershipRows(domainId, orgId, copy).rows();
    }

    public UnitMembersWithRemoveReasons unitMembersWithRemoveReasons(String domainId, String orgId, GovernancePanelCopy copy) {
        MembershipRows result = unitMembershipRows(domainId, orgId, copy);
        Map<String, String> reasons = new LinkedHashMap<>();
        for (SysOrgMembership membership : result.memberships()) {
            reasons.put(membershipKey(membership.getOrgId(), membership.getUserId()), membershipRemoveReason(membership, copy));
        }
        return new UnitMembersWithRemoveReasons(result.rows(), reasons);
    }

    private MembershipRows unitMembershipRows(String domainId, String orgId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        requireUnit(ctx, orgId, copy);
        JSONArray rows = new JSONArray();
        List<SysOrgMembership> memberships = new ArrayList<>(ctx.membershipsByOrg.getOrDefault(orgId, List.of()));
        memberships.sort(Comparator.comparing(m -> ctx.userSortKey(m.getUserId()), String::compareToIgnoreCase));
        List<SysOrgMembership> visibleMemberships = new ArrayList<>();
        for (SysOrgMembership membership : memberships) {
            if (!ctx.usersById.containsKey(membership.getUserId())) continue;
            rows.add(toMembershipRecord(ctx, membership));
            visibleMemberships.add(membership);
        }
        return new MembershipRows(rows, visibleMemberships);
    }

    public JSONObject unitMemberCandidates(String domainId, String orgId, String keyword, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        requireUnit(ctx, orgId, copy);
        Set<String> existingUserIds = ctx.membershipsByOrg.getOrDefault(orgId, List.of()).stream()
                .map(SysOrgMembership::getUserId).collect(Collectors.toSet());
        String needle = nonBlank(keyword) == null ? null : nonBlank(keyword).toLowerCase(Locale.ROOT);
        JSONArray options = new JSONArray();
        for (SysUser user : ctx.domainUsers()) {
            if (existingUserIds.contains(user.getId())) continue;
            if (needle != null && !matchesUser(user, needle)) continue;
            String label = formatUserLabel(user);
            options.add(panelOption(user.getId(), user.getId(), label, user.getLoginCode(), null));
        }
        return optionList(options, options.size());
    }

    public JSONObject addUnitMember(String domainId, String orgId, String userId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        requireUnit(ctx, orgId, copy);
        if (nonBlank(userId) == null || !ctx.usersById.containsKey(userId)) {
            throw new GovernancePanelRefusal(
                    "USER_NOT_FOUND",
                    copy.get("user.error.notFound"),
                    List.of(fieldError("/userId", "invalid_option", copy.get("user.error.notFound"))));
        }
        organizationSvc.saveMembership(userId, orgId, domainId);
        DomainOrgContext refreshed = loadContext(domainId);
        String key = membershipKey(orgId, userId);
        SysOrgMembership stored = requireMembership(refreshed, orgId, userId, copy);
        return JSONObject.of(
                "id", key,
                "orgId", orgId,
                "userId", userId,
                "record", toMembershipRecord(refreshed, stored));
    }

    public record UnitPositionsWithDeleteReasons(JSONArray value, Map<String, String> deleteReasons) {}

    private record PositionRows(JSONArray rows, List<SysOrgPosition> positions, DomainOrgContext context) {}

    public JSONArray unitPositions(String domainId, String orgId, GovernancePanelCopy copy) {
        return unitPositionRows(domainId, orgId, copy).rows();
    }

    public UnitPositionsWithDeleteReasons unitPositionsWithDeleteReasons(String domainId, String orgId, GovernancePanelCopy copy) {
        PositionRows result = unitPositionRows(domainId, orgId, copy);
        Map<String, String> reasons = new LinkedHashMap<>();
        for (SysOrgPosition position : result.positions()) {
            UnitDeleteBlock block = positionDeleteBlock(result.context(), position.getId(), copy);
            reasons.put(position.getId(), block == null ? null : block.reason());
        }
        return new UnitPositionsWithDeleteReasons(result.rows(), reasons);
    }

    private PositionRows unitPositionRows(String domainId, String orgId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        requireUnit(ctx, orgId, copy);
        JSONArray rows = new JSONArray();
        List<SysOrgPosition> positions = new ArrayList<>(ctx.positionsByOrg.getOrDefault(orgId, List.of()));
        positions.sort(Comparator.comparing(SysOrgPosition::getName, Comparator.nullsLast(String::compareToIgnoreCase)));
        for (SysOrgPosition position : positions) {
            rows.add(toPositionRecord(ctx, position, copy));
        }
        return new PositionRows(rows, positions, ctx);
    }

    public JSONArray unitGrants(String domainId, String orgId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        SysOrgUnit unit = requireUnit(ctx, orgId, copy);
        JSONArray rows = new JSONArray();
        rows.add(grantListRow(toGrantRecord(ctx, new GrantRecipient(SysOrgRoleGrant.ORGANIZATION, unit.getId()), copy), unit, false));
        rows.add(grantListRow(toGrantRecord(ctx, new GrantRecipient(SysOrgRoleGrant.SUBTREE, unit.getId()), copy), unit, false));
        for (SysOrgUnit ancestor : ctx.ancestors(orgId)) {
            GrantRecipient recipient = new GrantRecipient(SysOrgRoleGrant.SUBTREE, ancestor.getId());
            if (ctx.grantRoles(recipient).isEmpty() && ctx.grantScopes(recipient).isEmpty()) continue;
            rows.add(grantListRow(toGrantRecord(ctx, recipient, copy), ancestor, true));
        }
        return rows;
    }

    private JSONObject grantListRow(JSONObject rec, SysOrgUnit sourceUnit, boolean inherited) {
        JSONObject fields = rec.getJSONObject("fields");
        fields.put("inherited", inherited);
        fields.put("sourceUnit", ref(UNIT_TYPE, sourceUnit.getId(), sourceUnit.getName()));
        JSONObject display = new JSONObject();
        display.put("label", rec.getString("label"));
        display.put("inherited", inherited);
        display.put("source", sourceUnit.getName());
        fields.put("recipientDisplay", jsonField(display));
        return rec;
    }

    public JSONArray unitInheritedGrants(String domainId, String orgId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        requireUnit(ctx, orgId, copy);
        JSONArray rows = new JSONArray();
        for (SysOrgUnit ancestor : ctx.ancestors(orgId)) {
            GrantRecipient recipient = new GrantRecipient(SysOrgRoleGrant.SUBTREE, ancestor.getId());
            if (ctx.grantRoles(recipient).isEmpty() && ctx.grantScopes(recipient).isEmpty()) continue;
            JSONObject rec = toGrantRecord(ctx, recipient, copy);
            rec.getJSONObject("fields").put("inherited", true);
            rec.getJSONObject("fields").put("sourceUnit", ref(UNIT_TYPE, ancestor.getId(), ancestor.getName()));
            rows.add(rec);
        }
        return rows;
    }

    // -------------------------------------------------------------------------
    // platform:OrgMembership (${orgId}:${userId})
    // -------------------------------------------------------------------------

    public JSONObject membershipRecord(String domainId, String key, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        MembershipKey parsed = parseMembershipKey(key, copy);
        SysOrgMembership membership = requireMembership(ctx, parsed.orgId(), parsed.userId(), copy);
        return toMembershipRecord(ctx, membership);
    }

    public JSONObject setMembershipLocked(String domainId, String key, Boolean locked, GovernancePanelCopy copy) {
        if (locked == null) {
            String msg = copy.get("org.membership.error.lockRequired");
            throw new GovernancePanelRefusal(
                    "ORG_MEMBERSHIP_LOCK_REQUIRED",
                    msg,
                    List.of(fieldError("/locked", "required", msg)));
        }
        DomainOrgContext ctx = loadContext(domainId);
        MembershipKey parsed = parseMembershipKey(key, copy);
        requireMembership(ctx, parsed.orgId(), parsed.userId(), copy);
        organizationSvc.setMembershipLocked(parsed.userId(), parsed.orgId(), locked, domainId);
        DomainOrgContext refreshed = loadContext(domainId);
        SysOrgMembership updated = requireMembership(refreshed, parsed.orgId(), parsed.userId(), copy);
        return JSONObject.of(
                "id", membershipKey(parsed.orgId(), parsed.userId()),
                "orgId", parsed.orgId(),
                "userId", parsed.userId(),
                "locked", Objects.equals(1, updated.getLocked()),
                "record", toMembershipRecord(refreshed, updated));
    }

    public JSONObject removeMembership(String domainId, String key, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        MembershipKey parsed = parseMembershipKey(key, copy);
        SysOrgMembership membership = requireMembership(ctx, parsed.orgId(), parsed.userId(), copy);
        if (Objects.equals(1, membership.getLocked())) {
            throw new GovernancePanelRefusal("ORG_MEMBERSHIP_LOCKED", copy.get("org.membership.unavailable.locked"));
        }
        organizationSvc.removeMembership(parsed.userId(), parsed.orgId(), domainId);
        return JSONObject.of(
                "id", membershipKey(parsed.orgId(), parsed.userId()),
                "orgId", parsed.orgId(),
                "userId", parsed.userId(),
                "removed", true);
    }

    private static String membershipRemoveReason(SysOrgMembership membership, GovernancePanelCopy copy) {
        return Objects.equals(1, membership.getLocked()) ? copy.get("org.membership.unavailable.locked") : null;
    }

    public JSONObject inspectMembershipRemove(String domainId, String key, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        MembershipKey parsed = parseMembershipKey(key, copy);
        SysOrgMembership membership = requireMembership(ctx, parsed.orgId(), parsed.userId(), copy);
        String reason = membershipRemoveReason(membership, copy);
        if (reason != null) {
            return JSONObject.of("available", false, "code", "ORG_MEMBERSHIP_LOCKED", "reason", reason);
        }
        List<SysOrgPosition> heldPositions = ctx.positionsHeldInOrg(parsed.orgId(), parsed.userId());
        JSONArray positionNames = new JSONArray();
        for (SysOrgPosition pos : heldPositions) positionNames.add(pos.getName());
        return JSONObject.of(
                "available", true,
                "positionCount", heldPositions.size(),
                "positions", positionNames);
    }

    // -------------------------------------------------------------------------
    // platform:OrgPosition
    // -------------------------------------------------------------------------

    public JSONObject positionRecord(String domainId, String positionId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        SysOrgPosition position = requirePosition(ctx, positionId, copy);
        return toPositionRecord(ctx, position, copy);
    }

    public JSONObject positionForm(String domainId, String positionId, JSONObject draft, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        SysOrgPosition position = requirePosition(ctx, positionId, copy);
        return buildPositionForm(ctx, position, position.getOrgId(), draft, copy);
    }

    public JSONObject positionCreateForm(String domainId, String orgId, JSONObject draft, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        requireUnit(ctx, orgId, copy);
        return buildPositionForm(ctx, null, orgId, draft, copy);
    }

    public JSONObject savePosition(String domainId, String positionId, JSONObject request, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        String resolvedId = nonBlank(positionId) != null ? nonBlank(positionId) : (request == null ? null : nonBlank(request.getString("id")));
        SysOrgPosition existing = resolvedId == null ? null : requirePosition(ctx, resolvedId, copy);
        JSONObject incomingValues = request != null && request.getJSONObject("values") != null
                ? request.getJSONObject("values")
                : (request == null ? new JSONObject() : request);
        String orgId = existing != null ? existing.getOrgId() : nonBlank(incomingValues.getString("orgId"));
        if (orgId == null || !ctx.unitsById.containsKey(orgId)) {
            throw new GovernancePanelRefusal(
                    "ORG_UNIT_NOT_FOUND",
                    copy.get("org.unit.error.notFound"),
                    List.of(fieldError("/orgId", "required", copy.get("org.unit.error.notFound"))));
        }

        JSONObject saved = existing == null ? defaultPositionValues(orgId) : positionFormValues(ctx, existing);
        List<String> submitted = stringList(request == null ? null : request.get("submittedFields"));
        JSONObject merged = applyDraftOrSubmitted(saved, incomingValues, submitted);
        merged.put("orgId", orgId);

        List<ObjectNode> errors = validatePositionForm(ctx, orgId, merged, copy);
        if (!errors.isEmpty()) {
            throw new GovernancePanelRefusal("ORG_POSITION_INVALID_FORM", copy.get("org.position.error.invalidForm"), errors);
        }

        String savedId = organizationSvc.savePosition(
                new PositionDraft(
                        existing == null ? null : existing.getId(),
                        orgId,
                        nonBlank(merged.getString("name")),
                        merged.getString("description"),
                        new LinkedHashSet<>(stringList(merged.get("assigneeIds")))),
                domainId);
        DomainOrgContext refreshed = loadContext(domainId);
        SysOrgPosition stored = requirePosition(refreshed, savedId, copy);
        return JSONObject.of("id", savedId, "orgId", orgId, "record", toPositionRecord(refreshed, stored, copy));
    }

    public JSONObject deletePosition(String domainId, String positionId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        SysOrgPosition position = requirePosition(ctx, positionId, copy);
        UnitDeleteBlock block = positionDeleteBlock(ctx, positionId, copy);
        if (block != null) {
            throw new GovernancePanelRefusal(block.code(), block.reason());
        }
        organizationSvc.deletePosition(positionId, domainId);
        return JSONObject.of("id", positionId, "orgId", position.getOrgId(), "deleted", true);
    }

    public JSONObject inspectPositionDelete(String domainId, String positionId, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        SysOrgPosition position = requirePosition(ctx, positionId, copy);
        UnitDeleteBlock block = positionDeleteBlock(ctx, positionId, copy);
        if (block != null) {
            return JSONObject.of("available", false, "code", block.code(), "reason", block.reason());
        }
        GrantRecipient recipient = new GrantRecipient(SysOrgRoleGrant.POSITION, positionId);
        return JSONObject.of(
                "available", true,
                "positionName", position.getName(),
                "roleCount", ctx.grantRoles(recipient).size(),
                "scopeCount", ctx.grantScopes(recipient).size());
    }

    // -------------------------------------------------------------------------
    // platform:OrgGrant (${grantType}:${sourceId})
    // -------------------------------------------------------------------------

    public JSONObject grantRecord(String domainId, String key, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        GrantRecipient recipient = parseAndRequireGrantRecipient(ctx, key, copy);
        return toGrantRecord(ctx, recipient, copy);
    }

    public JSONObject grantForm(String domainId, String key, JSONObject draft, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        GrantRecipient recipient = parseAndRequireGrantRecipient(ctx, key, copy);
        return buildGrantForm(ctx, recipient, draft, copy);
    }

    public JSONObject saveGrant(String domainId, String key, JSONObject request, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        String resolvedKey = nonBlank(key) != null ? nonBlank(key) : (request == null ? null : nonBlank(request.getString("id")));
        GrantRecipient recipient = parseAndRequireGrantRecipient(ctx, resolvedKey, copy);
        JSONObject saved = grantFormValues(ctx, recipient);
        List<String> submitted = stringList(request == null ? null : request.get("submittedFields"));
        JSONObject incomingValues = request != null && request.getJSONObject("values") != null
                ? request.getJSONObject("values")
                : (request == null ? new JSONObject() : request);
        JSONObject merged = applyDraftOrSubmitted(saved, incomingValues, submitted);

        boolean validateRoles = submitted.isEmpty() || submitted.contains("/roleIds");
        boolean validateScopes = submitted.isEmpty() || submitted.stream().anyMatch(SCOPE_FIELD_POINTERS::contains);
        List<ObjectNode> errors = validateGrantForm(ctx, merged, validateRoles, validateScopes, copy);
        if (!errors.isEmpty()) {
            throw new GovernancePanelRefusal("ORG_GRANT_INVALID_FORM", copy.get("org.grant.error.invalidForm"), errors);
        }

        Set<String> roleIds = new LinkedHashSet<>(stringList(merged.get("roleIds")));
        Set<GrantScope> scopes = buildGrantScopes(merged);
        boolean existed = ctx.hasGrant(recipient);
        if (roleIds.isEmpty() && scopes.isEmpty()) {
            if (existed) {
                organizationSvc.deleteGrant(recipient, domainId);
            }
            DomainOrgContext refreshed = loadContext(domainId);
            return JSONObject.of(
                    "id", recipient.id(),
                    "deleted", existed,
                    "recipient", recipientIdentity(recipient),
                    "record", toGrantRecord(refreshed, recipient, copy));
        }

        organizationSvc.saveGrant(
                new GrantDraft(existed ? recipient : null, recipient, roleIds, scopes),
                domainId);
        DomainOrgContext refreshed = loadContext(domainId);
        return JSONObject.of(
                "id", recipient.id(),
                "deleted", false,
                "recipient", recipientIdentity(recipient),
                "record", toGrantRecord(refreshed, recipient, copy));
    }

    public JSONObject deleteGrant(String domainId, String key, GovernancePanelCopy copy) {
        DomainOrgContext ctx = loadContext(domainId);
        GrantRecipient recipient = parseAndRequireGrantRecipient(ctx, key, copy);
        if (ctx.hasGrant(recipient)) {
            organizationSvc.deleteGrant(recipient, domainId);
        }
        return JSONObject.of("id", recipient.id(), "deleted", true, "recipient", recipientIdentity(recipient));
    }

    /** The organization unit or position holding a grant: its record and its grant reads change with the grant. */
    private static JSONObject recipientIdentity(GrantRecipient recipient) {
        return JSONObject.of(
                "objectType", SysOrgRoleGrant.POSITION.equals(recipient.grantType()) ? POSITION_TYPE : UNIT_TYPE,
                "primaryKey", recipient.sourceId());
    }

    // -------------------------------------------------------------------------
    // Form builders & validation
    // -------------------------------------------------------------------------

    private JSONObject buildUnitForm(
            DomainOrgContext ctx,
            SysOrgUnit existing,
            String requestedParentId,
            JSONObject draft,
            GovernancePanelCopy copy) {
        boolean creating = existing == null;
        JSONObject saved = creating ? defaultUnitValues(ctx, requestedParentId) : unitFormValues(existing);
        JSONObject values = applyDraftOrSubmitted(saved, draft, null);
        List<ObjectNode> errors = validateUnitForm(ctx, existing, values, copy);

        Set<String> excluded = creating ? Set.of() : ctx.selfAndDescendants(existing.getId());
        boolean hasOtherRoot = ctx.unitsById.values().stream()
                .anyMatch(u -> SystemUtils.ROOT_PARENT_ID.equals(normalizeParentId(u.getParentId()))
                        && (existing == null || !Objects.equals(u.getId(), existing.getId())));

        JSONArray parentOptions = new JSONArray();
        parentOptions.add(option(
                SystemUtils.ROOT_PARENT_ID,
                copy.get("org.unit.parent.root"),
                null,
                hasOtherRoot ? copy.get("org.unit.parent.rootDisabled") : null));
        for (SysOrgUnit candidate : ctx.orderedUnits()) {
            if (excluded.contains(candidate.getId())) continue;
            parentOptions.add(option(candidate.getId(), ctx.unitPathText(candidate.getId()), candidate.getCode(), null));
        }

        boolean editingRoot = !creating && SystemUtils.ROOT_PARENT_ID.equals(normalizeParentId(existing.getParentId()));
        JSONArray fields = new JSONArray();
        fields.add(field(
                "/name",
                copy.get("org.unit.field.name"),
                textControl(false, 100),
                PanelFormFields.schema("string"),
                true,
                false,
                null,
                null,
                null,
                null,
                null,
                false));
        if (!creating) {
            fields.add(field(
                    "/code",
                    copy.get("org.unit.field.code"),
                    textControl(false, 255),
                    PanelFormFields.schema("string"),
                    true,
                    false,
                    null,
                    null,
                    null,
                    null,
                    null,
                    false));
        }
        fields.add(field(
                "/parentId",
                copy.get("org.unit.field.parentId"),
                selectControl(parentOptions, false),
                PanelFormFields.schema("string"),
                true,
                editingRoot,
                editingRoot ? copy.get("org.unit.parent.rootDisabled") : null,
                null,
                null,
                saved.getString("parentId"),
                null,
                false));
        fields.add(field(
                "/description",
                copy.get("org.unit.field.description"),
                textControl(true, 1000, 3),
                PanelFormFields.schema("string"),
                false,
                false,
                null,
                null,
                null,
                null,
                null,
                false));
        fields.add(field(
                "/sort",
                copy.get("org.unit.field.sort"),
                numberStepperControl(0),
                PanelFormFields.schema("integer"),
                false,
                false,
                null,
                null,
                null,
                0,
                null,
                false));

        JSONObject bodyProperties = JSONObject.of(
                "name", PanelFormFields.schema("string"),
                "parentId", PanelFormFields.schema("string"),
                "description", PanelFormFields.schema("string"),
                "sort", PanelFormFields.schema("integer"));
        if (!creating) {
            bodyProperties.put("code", PanelFormFields.schema("string"));
        }
        JSONObject bodySchema = JSONObject.of(
                "type", "object",
                "properties", bodyProperties,
                "required", JSONArray.of("name"));
        return describe(
                fields, null, values, errors,
                "/panel/governance/org-units/save",
                bodySchema);
    }

    private List<ObjectNode> validateUnitForm(
            DomainOrgContext ctx, SysOrgUnit existing, JSONObject values, GovernancePanelCopy copy) {
        List<ObjectNode> errors = new ArrayList<>();
        if (nonBlank(values.getString("name")) == null) {
            errors.add(fieldError("/name", "required", copy.get("org.unit.error.nameRequired")));
        }
        if (existing != null && values.containsKey("code") && nonBlank(values.getString("code")) == null) {
            errors.add(fieldError("/code", "required", copy.get("org.unit.error.codeBlank")));
        }
        String parentId = normalizeParentId(values.getString("parentId"));
        boolean editingRoot = existing != null
                && SystemUtils.ROOT_PARENT_ID.equals(normalizeParentId(existing.getParentId()));
        if (editingRoot && !SystemUtils.ROOT_PARENT_ID.equals(parentId)) {
            errors.add(fieldError("/parentId", "read_only", copy.get("org.unit.parent.rootDisabled")));
        } else if (SystemUtils.ROOT_PARENT_ID.equals(parentId)) {
            boolean anotherRoot = ctx.unitsById.values().stream()
                    .anyMatch(u -> SystemUtils.ROOT_PARENT_ID.equals(normalizeParentId(u.getParentId()))
                            && (existing == null || !Objects.equals(u.getId(), existing.getId())));
            if (anotherRoot) {
                errors.add(fieldError("/parentId", "invalid_option", copy.get("org.unit.error.singleRoot")));
            }
        } else if (!ctx.unitsById.containsKey(parentId)) {
            errors.add(fieldError("/parentId", "invalid_option", copy.get("org.unit.error.parentNotFound")));
        } else if (existing != null && ctx.selfAndDescendants(existing.getId()).contains(parentId)) {
            errors.add(fieldError("/parentId", "invalid_option", copy.get("org.unit.error.parentCycle")));
        }
        Object rawSort = values.get("sort");
        if (rawSort != null && (!(rawSort instanceof Number n) || Math.floor(n.doubleValue()) != n.doubleValue())) {
            errors.add(fieldError("/sort", "invalid_number", copy.get("org.unit.error.sortInvalid")));
        }
        return errors;
    }

    private JSONObject buildPositionForm(
            DomainOrgContext ctx,
            SysOrgPosition existing,
            String orgId,
            JSONObject draft,
            GovernancePanelCopy copy) {
        boolean creating = existing == null;
        JSONObject saved = creating ? defaultPositionValues(orgId) : positionFormValues(ctx, existing);
        JSONObject values = applyDraftOrSubmitted(saved, draft, null);
        values.put("orgId", orgId);
        List<ObjectNode> errors = validatePositionForm(ctx, orgId, values, copy);

        JSONArray assigneeOptions = new JSONArray();
        List<SysOrgMembership> directMembers = new ArrayList<>(ctx.membershipsByOrg.getOrDefault(orgId, List.of()));
        directMembers.sort(Comparator.comparing(m -> ctx.userSortKey(m.getUserId()), String::compareToIgnoreCase));
        for (SysOrgMembership member : directMembers) {
            SysUser user = ctx.usersById.get(member.getUserId());
            if (user == null) continue;
            assigneeOptions.add(option(user.getId(), formatUserLabel(user), user.getLoginCode(), null));
        }

        JSONArray fields = new JSONArray();
        fields.add(field(
                "/orgId",
                copy.get("org.position.field.orgId"),
                JSONObject.of("kind", "hidden"),
                PanelFormFields.schema("string"),
                true,
                true,
                null,
                null,
                null,
                orgId,
                null,
                false));
        fields.add(field(
                "/name",
                copy.get("org.position.field.name"),
                textControl(false, 100),
                PanelFormFields.schema("string"),
                true,
                false,
                null,
                null,
                null,
                null,
                null,
                false));
        fields.add(field(
                "/description",
                copy.get("org.position.field.description"),
                textControl(true, 1000),
                PanelFormFields.schema("string"),
                false,
                false,
                null,
                null,
                null,
                null,
                null,
                false));
        fields.add(field(
                "/assigneeIds",
                copy.get("org.position.field.assigneeIds"),
                selectControl(assigneeOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                copy.get("org.position.field.assigneeIds.help"),
                null,
                new JSONArray(),
                null,
                false));

        JSONObject bodySchema = JSONObject.of(
                "type", "object",
                "properties", JSONObject.of(
                        "orgId", PanelFormFields.schema("string"),
                        "name", PanelFormFields.schema("string"),
                        "description", PanelFormFields.schema("string"),
                        "assigneeIds", PanelFormFields.arraySchema(PanelFormFields.schema("string"))),
                "required", JSONArray.of("orgId", "name"));
        return describe(
                fields, null, values, errors,
                "/panel/governance/org-positions/save",
                bodySchema);
    }

    private List<ObjectNode> validatePositionForm(
            DomainOrgContext ctx, String orgId, JSONObject values, GovernancePanelCopy copy) {
        List<ObjectNode> errors = new ArrayList<>();
        if (nonBlank(values.getString("name")) == null) {
            errors.add(fieldError("/name", "required", copy.get("org.position.error.nameRequired")));
        }
        Set<String> directMemberIds = ctx.membershipsByOrg.getOrDefault(orgId, List.of()).stream()
                .map(SysOrgMembership::getUserId)
                .filter(ctx.usersById::containsKey)
                .collect(Collectors.toSet());
        for (String assigneeId : stringList(values.get("assigneeIds"))) {
            if (!directMemberIds.contains(assigneeId)) {
                errors.add(fieldError("/assigneeIds", "invalid_option", copy.get("org.position.error.assigneeNotMember")));
                break;
            }
        }
        return errors;
    }

    private JSONObject buildGrantForm(
            DomainOrgContext ctx, GrantRecipient recipient, JSONObject draft, GovernancePanelCopy copy) {
        JSONObject saved = grantFormValues(ctx, recipient);
        JSONObject values = applyDraftOrSubmitted(saved, draft, null);
        List<ObjectNode> errors = validateGrantForm(ctx, values, true, true, copy);

        JSONArray roleOptions = new JSONArray();
        for (SysRole role : ctx.rolesById.values()) {
            if (DomainMemberPolicy.isReservedRole(role)) continue;
            roleOptions.add(option(role.getId(), role.getRoleName(), nonBlank(role.getRoleDesc()), null));
        }

        JSONArray relativeOptions = new JSONArray();
        for (String relType : RELATIVE_SCOPE_TYPES) {
            relativeOptions.add(option(relType, copy.get("org.grant.relative." + relType), null, null));
        }

        JSONArray unitOptions = new JSONArray();
        for (SysOrgUnit unit : ctx.orderedUnits()) {
            unitOptions.add(option(unit.getId(), ctx.unitPathText(unit.getId()), unit.getCode(), null));
        }

        JSONArray positionOptions = new JSONArray();
        for (SysOrgPosition pos : ctx.orderedPositions()) {
            positionOptions.add(option(pos.getId(), ctx.positionPathText(pos.getId()), null, null));
        }

        JSONArray memberOptions = new JSONArray();
        Set<String> activeMemberKeys = new LinkedHashSet<>();
        for (SysOrgUnit unit : ctx.orderedUnits()) {
            List<SysOrgMembership> members = new ArrayList<>(ctx.membershipsByOrg.getOrDefault(unit.getId(), List.of()));
            members.sort(Comparator.comparing(m -> ctx.userSortKey(m.getUserId()), String::compareToIgnoreCase));
            for (SysOrgMembership member : members) {
                SysUser user = ctx.usersById.get(member.getUserId());
                if (user == null) continue;
                String key = membershipKey(unit.getId(), user.getId());
                activeMemberKeys.add(key);
                memberOptions.add(option(key, ctx.unitPathText(unit.getId()) + " / " + formatUserLabel(user), null, null));
            }
        }
        for (String selectedKey : stringList(values.get("memberKeys"))) {
            if (activeMemberKeys.contains(selectedKey)) continue;
            memberOptions.add(option(
                    selectedKey,
                    ctx.staleMemberLabel(selectedKey),
                    null,
                    copy.get("org.grant.member.staleReason")));
        }

        JSONArray sections = JSONArray.of(
                section("roles", copy.get("org.grant.section.roles.title"), copy.get("org.grant.section.roles.hint")),
                section("scopes", copy.get("org.grant.section.scopes.title"), copy.get("org.grant.section.scopes.hint")));

        JSONArray fields = new JSONArray();
        fields.add(field(
                "/roleIds",
                copy.get("org.grant.field.roleIds"),
                selectControl(roleOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                null,
                null,
                new JSONArray(),
                "roles",
                false));
        fields.add(field(
                "/relativeTypes",
                copy.get("org.grant.field.relativeTypes"),
                selectControl(relativeOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                null,
                null,
                new JSONArray(),
                "scopes",
                false));
        fields.add(field(
                "/subtreeIds",
                copy.get("org.grant.field.subtreeIds"),
                selectControl(unitOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                null,
                null,
                new JSONArray(),
                "scopes",
                false));
        fields.add(field(
                "/organizationIds",
                copy.get("org.grant.field.organizationIds"),
                selectControl(unitOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                null,
                null,
                new JSONArray(),
                "scopes",
                false));
        fields.add(field(
                "/positionIds",
                copy.get("org.grant.field.positionIds"),
                selectControl(positionOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                null,
                null,
                new JSONArray(),
                "scopes",
                false));
        fields.add(field(
                "/memberKeys",
                copy.get("org.grant.field.memberKeys"),
                selectControl(memberOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                null,
                null,
                new JSONArray(),
                "scopes",
                false));

        JSONObject bodySchema = JSONObject.of(
                "type", "object",
                "properties", JSONObject.of(
                        "roleIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                        "relativeTypes", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                        "subtreeIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                        "organizationIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                        "positionIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                        "memberKeys", PanelFormFields.arraySchema(PanelFormFields.schema("string"))));
        return describe(
                fields, sections, values, errors,
                "/panel/governance/org-grants/save",
                bodySchema);
    }

    private List<ObjectNode> validateGrantForm(
            DomainOrgContext ctx,
            JSONObject values,
            boolean validateRoles,
            boolean validateScopes,
            GovernancePanelCopy copy) {
        List<ObjectNode> errors = new ArrayList<>();
        if (validateRoles) {
            for (String roleId : stringList(values.get("roleIds"))) {
                if (!ctx.rolesById.containsKey(roleId)) {
                    errors.add(fieldError("/roleIds", "invalid_option", copy.get("user.error.roleInvalid")));
                    break;
                }
            }
        }
        if (validateScopes) {
            for (String rel : stringList(values.get("relativeTypes"))) {
                if (!RELATIVE_SCOPE_TYPES.contains(rel)) {
                    errors.add(fieldError("/relativeTypes", "invalid_option", copy.get("org.grant.error.invalidScope")));
                    break;
                }
            }
            for (String orgId : stringList(values.get("subtreeIds"))) {
                if (!ctx.unitsById.containsKey(orgId)) {
                    errors.add(fieldError("/subtreeIds", "invalid_option", copy.get("org.grant.error.invalidScope")));
                    break;
                }
            }
            for (String orgId : stringList(values.get("organizationIds"))) {
                if (!ctx.unitsById.containsKey(orgId)) {
                    errors.add(fieldError("/organizationIds", "invalid_option", copy.get("org.grant.error.invalidScope")));
                    break;
                }
            }
            for (String posId : stringList(values.get("positionIds"))) {
                if (!ctx.positionsById.containsKey(posId)) {
                    errors.add(fieldError("/positionIds", "invalid_option", copy.get("org.grant.error.invalidScope")));
                    break;
                }
            }
            for (String memberKey : stringList(values.get("memberKeys"))) {
                if (!ctx.activeMembershipKeys.contains(memberKey)) {
                    errors.add(fieldError("/memberKeys", "target_unavailable", copy.get("org.grant.error.staleMember")));
                    break;
                }
            }
        }
        return errors;
    }

    private Set<GrantScope> buildGrantScopes(JSONObject values) {
        Set<GrantScope> scopes = new LinkedHashSet<>();
        for (String rel : stringList(values.get("relativeTypes"))) {
            scopes.add(new GrantScope(rel, null, null));
        }
        for (String orgId : stringList(values.get("subtreeIds"))) {
            scopes.add(new GrantScope(SysOrgRoleGrant.SUBTREE, orgId, null));
        }
        for (String orgId : stringList(values.get("organizationIds"))) {
            scopes.add(new GrantScope(SysOrgRoleGrant.ORGANIZATION, orgId, null));
        }
        for (String posId : stringList(values.get("positionIds"))) {
            scopes.add(new GrantScope(SysOrgRoleGrant.POSITION, posId, null));
        }
        for (String memberKey : stringList(values.get("memberKeys"))) {
            int sep = memberKey.indexOf(':');
            if (sep > 0 && sep < memberKey.length() - 1) {
                scopes.add(new GrantScope(
                        SysOrgGrantScope.MEMBER,
                        memberKey.substring(0, sep),
                        memberKey.substring(sep + 1)));
            }
        }
        return scopes;
    }

    // -------------------------------------------------------------------------
    // Record serializers
    // -------------------------------------------------------------------------

    private JSONObject toUnitRecord(DomainOrgContext ctx, SysOrgUnit unit) {
        JSONObject fields = new JSONObject();
        String parentId = normalizeParentId(unit.getParentId());
        fields.put("parentId", parentId);
        SysOrgUnit parent = ctx.unitsById.get(parentId);
        if (parent != null) {
            fields.put("parent", ref(UNIT_TYPE, parent.getId(), parent.getName()));
        }
        putText(fields, "code", unit.getCode());
        putText(fields, "description", unit.getDescription());
        fields.put("sort", unit.getSort() == null ? 0 : unit.getSort());
        List<String> path = ctx.unitPath(unit.getId());
        fields.put("path", new JSONArray(path));
        fields.put("depth", Math.max(0, path.size() - 1));
        fields.put("memberCount", ctx.membershipsByOrg.getOrDefault(unit.getId(), List.of()).size());
        fields.put("positionCount", ctx.positionsByOrg.getOrDefault(unit.getId(), List.of()).size());
        int grantCount = (ctx.hasGrant(new GrantRecipient(SysOrgRoleGrant.ORGANIZATION, unit.getId())) ? 1 : 0)
                + (ctx.hasGrant(new GrantRecipient(SysOrgRoleGrant.SUBTREE, unit.getId())) ? 1 : 0);
        fields.put("grantCount", grantCount);
        // 组织树仅展示名称，避免长编码挤占节点文字；详情页头由 fields.code（subtitleField="code"）展示编码。
        return record(unit.getId(), UNIT_TYPE, unit.getName(), null, fields, null, null, null);
    }

    private JSONObject toMembershipRecord(DomainOrgContext ctx, SysOrgMembership membership) {
        SysOrgUnit unit = ctx.unitsById.get(membership.getOrgId());
        SysUser user = ctx.usersById.get(membership.getUserId());
        String key = membershipKey(membership.getOrgId(), membership.getUserId());
        boolean locked = Objects.equals(1, membership.getLocked());
        List<SysOrgPosition> positions = ctx.positionsHeldInOrg(membership.getOrgId(), membership.getUserId());

        JSONObject fields = new JSONObject();
        fields.put("orgId", membership.getOrgId());
        if (unit != null) fields.put("org", ref(UNIT_TYPE, unit.getId(), unit.getName()));
        fields.put("userId", membership.getUserId());
        if (user != null) {
            fields.put("user", ref(USER_TYPE, user.getId(), formatUserLabel(user)));
            putText(fields, "loginCode", user.getLoginCode());
            putText(fields, "userName", user.getUserName());
        }
        fields.put("locked", locked);
        JSONArray posRefs = new JSONArray();
        List<String> posTags = new ArrayList<>();
        for (SysOrgPosition pos : positions) {
            posRefs.add(ref(POSITION_TYPE, pos.getId(), pos.getName()));
            posTags.add(pos.getName());
        }
        fields.put("positions", posRefs);
        fields.put("positionCount", positions.size());

        Map<String, String> tones = new LinkedHashMap<>();
        tones.put("locked", locked ? "warning" : "default");
        tones.put("user", locked ? "warning" : "default");
        Map<String, List<String>> tags = posTags.isEmpty() ? null : Map.of("positions", posTags);
        String label = user != null ? formatUserLabel(user) : membership.getUserId();
        String subtitle = unit != null ? unit.getName() : membership.getOrgId();
        return record(key, MEMBERSHIP_TYPE, label, subtitle, fields, null, tones, tags);
    }

    private JSONObject toPositionRecord(DomainOrgContext ctx, SysOrgPosition position, GovernancePanelCopy copy) {
        SysOrgUnit unit = ctx.unitsById.get(position.getOrgId());
        List<String> assigneeIds = ctx.assigneesByPosition.getOrDefault(position.getId(), List.of());
        GrantRecipient recipient = new GrantRecipient(SysOrgRoleGrant.POSITION, position.getId());
        List<SysRole> roles = ctx.grantRoles(recipient);
        List<SysOrgGrantScope> scopes = ctx.grantScopes(recipient);

        JSONObject fields = new JSONObject();
        fields.put("orgId", position.getOrgId());
        if (unit != null) fields.put("org", ref(UNIT_TYPE, unit.getId(), unit.getName()));
        putText(fields, "description", position.getDescription());

        JSONArray assigneeRefs = new JSONArray();
        List<String> assigneeTags = new ArrayList<>();
        for (String userId : assigneeIds) {
            SysUser user = ctx.usersById.get(userId);
            if (user == null) continue;
            String label = formatUserLabel(user);
            assigneeRefs.add(ref(USER_TYPE, user.getId(), label));
            assigneeTags.add(label);
        }
        fields.put("assignees", assigneeRefs);
        fields.put("assigneeCount", assigneeRefs.size());

        String grantId = recipient.id();
        fields.put("grant", ref(GRANT_TYPE, grantId, formatGrantRecipientLabel(ctx, recipient, copy)));
        JSONArray roleRefs = new JSONArray();
        List<String> roleTags = new ArrayList<>();
        for (SysRole role : roles) {
            roleRefs.add(ref(ROLE_TYPE, role.getId(), role.getRoleName()));
            roleTags.add(role.getRoleName());
        }
        fields.put("roles", roleRefs);
        fields.put("roleCount", roles.size());
        List<String> scopeLabels = describeScopeLabels(ctx, scopes, copy);
        fields.put("scopes", jsonField(describeScopeItems(ctx, scopes, copy)));
        fields.put("scopeCount", scopes.size());

        Map<String, List<String>> tags = new LinkedHashMap<>();
        if (!assigneeTags.isEmpty()) tags.put("assignees", assigneeTags);
        if (!roleTags.isEmpty()) tags.put("roles", roleTags);
        if (!scopeLabels.isEmpty()) tags.put("scopes", scopeLabels);

        return record(
                position.getId(),
                POSITION_TYPE,
                position.getName(),
                unit != null ? ctx.unitPathText(unit.getId()) : null,
                fields,
                null,
                null,
                tags.isEmpty() ? null : tags);
    }

    private JSONObject toGrantRecord(DomainOrgContext ctx, GrantRecipient recipient, GovernancePanelCopy copy) {
        List<SysRole> roles = ctx.grantRoles(recipient);
        List<SysOrgGrantScope> scopes = ctx.grantScopes(recipient);
        String key = recipient.id();
        String label = formatGrantRecipientLabel(ctx, recipient, copy);

        JSONObject fields = new JSONObject();
        fields.put("grantType", recipient.grantType());
        fields.put("sourceId", recipient.sourceId());
        fields.put("configured", !roles.isEmpty() || !scopes.isEmpty());
        if (SysOrgRoleGrant.POSITION.equals(recipient.grantType())) {
            SysOrgPosition pos = ctx.positionsById.get(recipient.sourceId());
            if (pos != null) fields.put("recipient", ref(POSITION_TYPE, pos.getId(), pos.getName()));
        } else {
            SysOrgUnit unit = ctx.unitsById.get(recipient.sourceId());
            if (unit != null) fields.put("recipient", ref(UNIT_TYPE, unit.getId(), unit.getName()));
        }

        JSONArray roleRefs = new JSONArray();
        List<String> roleTags = new ArrayList<>();
        for (SysRole role : roles) {
            roleRefs.add(ref(ROLE_TYPE, role.getId(), role.getRoleName()));
            roleTags.add(role.getRoleName());
        }
        fields.put("roles", roleRefs);
        fields.put("roleCount", roles.size());
        List<String> scopeLabels = describeScopeLabels(ctx, scopes, copy);
        fields.put("scopes", jsonField(describeScopeItems(ctx, scopes, copy)));
        fields.put("scopeCount", scopes.size());

        Map<String, List<String>> tags = new LinkedHashMap<>();
        if (!roleTags.isEmpty()) tags.put("roles", roleTags);
        if (!scopeLabels.isEmpty()) tags.put("scopes", scopeLabels);

        return record(key, GRANT_TYPE, label, recipient.grantType(), fields, null, null, tags.isEmpty() ? null : tags);
    }

    private List<Map<String, Object>> describeScopeItems(
            DomainOrgContext ctx, List<SysOrgGrantScope> scopes, GovernancePanelCopy copy) {
        List<Map<String, Object>> items = new ArrayList<>();
        for (SysOrgGrantScope scope : scopes) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("scopeType", scope.getScopeType());
            if (scope.getTargetId() != null) item.put("targetId", scope.getTargetId());
            if (scope.getUserId() != null) item.put("userId", scope.getUserId());
            item.put("label", describeScopeLabel(ctx, scope, copy));
            if (SysOrgGrantScope.MEMBER.equals(scope.getScopeType())) {
                String key = membershipKey(scope.getTargetId(), scope.getUserId());
                item.put("stale", !ctx.activeMembershipKeys.contains(key));
            }
            items.add(item);
        }
        return items;
    }

    private List<String> describeScopeLabels(
            DomainOrgContext ctx, List<SysOrgGrantScope> scopes, GovernancePanelCopy copy) {
        return scopes.stream().map(scope -> describeScopeLabel(ctx, scope, copy)).toList();
    }

    private String describeScopeLabel(DomainOrgContext ctx, SysOrgGrantScope scope, GovernancePanelCopy copy) {
        String type = scope.getScopeType();
        if (RELATIVE_SCOPE_TYPES.contains(type)) {
            return copy.get("org.grant.relative." + type);
        }
        if (SysOrgRoleGrant.SUBTREE.equals(type)) {
            return ctx.unitPathText(scope.getTargetId()) + " (+)";
        }
        if (SysOrgRoleGrant.ORGANIZATION.equals(type)) {
            return ctx.unitPathText(scope.getTargetId());
        }
        if (SysOrgRoleGrant.POSITION.equals(type)) {
            return ctx.positionPathText(scope.getTargetId());
        }
        if (SysOrgGrantScope.MEMBER.equals(type)) {
            String key = membershipKey(scope.getTargetId(), scope.getUserId());
            return ctx.staleMemberLabel(key);
        }
        return String.valueOf(type);
    }

    private String formatGrantRecipientLabel(
            DomainOrgContext ctx, GrantRecipient recipient, GovernancePanelCopy copy) {
        if (SysOrgRoleGrant.POSITION.equals(recipient.grantType())) {
            SysOrgPosition pos = ctx.positionsById.get(recipient.sourceId());
            String name = pos != null ? pos.getName() : recipient.sourceId();
            return copy.format("org.grant.recipient.position", Map.of("name", name));
        }
        SysOrgUnit unit = ctx.unitsById.get(recipient.sourceId());
        String name = unit != null ? unit.getName() : recipient.sourceId();
        String key = SysOrgRoleGrant.SUBTREE.equals(recipient.grantType())
                ? "org.grant.recipient.subtree"
                : "org.grant.recipient.organization";
        return copy.format(key, Map.of("name", name));
    }

    // -------------------------------------------------------------------------
    // Default form values & helpers
    // -------------------------------------------------------------------------

    private JSONObject defaultUnitValues(DomainOrgContext ctx, String requestedParentId) {
        String parentId;
        if (requestedParentId != null && ctx.unitsById.containsKey(requestedParentId)) {
            parentId = requestedParentId;
        } else if (ctx.unitsById.isEmpty()) {
            parentId = SystemUtils.ROOT_PARENT_ID;
        } else {
            parentId = ctx.orderedUnits().getFirst().getId();
        }
        return JSONObject.of("parentId", parentId, "name", "", "description", "", "sort", 0);
    }

    private JSONObject unitFormValues(SysOrgUnit unit) {
        return JSONObject.of(
                "parentId", normalizeParentId(unit.getParentId()),
                "name", unit.getName() == null ? "" : unit.getName(),
                "code", unit.getCode() == null ? "" : unit.getCode(),
                "description", unit.getDescription() == null ? "" : unit.getDescription(),
                "sort", unit.getSort() == null ? 0 : unit.getSort());
    }

    private JSONObject defaultPositionValues(String orgId) {
        return JSONObject.of("orgId", orgId, "name", "", "description", "", "assigneeIds", new JSONArray());
    }

    private JSONObject positionFormValues(DomainOrgContext ctx, SysOrgPosition position) {
        JSONArray assignees = new JSONArray();
        assignees.addAll(ctx.assigneesByPosition.getOrDefault(position.getId(), List.of()));
        return JSONObject.of(
                "orgId", position.getOrgId(),
                "name", position.getName() == null ? "" : position.getName(),
                "description", position.getDescription() == null ? "" : position.getDescription(),
                "assigneeIds", assignees);
    }

    private JSONObject grantFormValues(DomainOrgContext ctx, GrantRecipient recipient) {
        JSONArray roleIds = new JSONArray();
        for (SysRole role : ctx.grantRoles(recipient)) roleIds.add(role.getId());

        JSONArray relativeTypes = new JSONArray();
        JSONArray subtreeIds = new JSONArray();
        JSONArray organizationIds = new JSONArray();
        JSONArray positionIds = new JSONArray();
        JSONArray memberKeys = new JSONArray();

        for (SysOrgGrantScope scope : ctx.grantScopes(recipient)) {
            String type = scope.getScopeType();
            if (RELATIVE_SCOPE_TYPES.contains(type)) relativeTypes.add(type);
            else if (SysOrgRoleGrant.SUBTREE.equals(type)) subtreeIds.add(scope.getTargetId());
            else if (SysOrgRoleGrant.ORGANIZATION.equals(type)) organizationIds.add(scope.getTargetId());
            else if (SysOrgRoleGrant.POSITION.equals(type)) positionIds.add(scope.getTargetId());
            else if (SysOrgGrantScope.MEMBER.equals(type)) {
                memberKeys.add(membershipKey(scope.getTargetId(), scope.getUserId()));
            }
        }
        return JSONObject.of(
                "roleIds", roleIds,
                "relativeTypes", relativeTypes,
                "subtreeIds", subtreeIds,
                "organizationIds", organizationIds,
                "positionIds", positionIds,
                "memberKeys", memberKeys);
    }

    private UnitDeleteBlock positionDeleteBlock(DomainOrgContext ctx, String positionId, GovernancePanelCopy copy) {
        if (!ctx.assigneesByPosition.getOrDefault(positionId, List.of()).isEmpty()) {
            return new UnitDeleteBlock("ORG_POSITION_HAS_ASSIGNEES", copy.get("org.position.unavailable.hasAssignees"));
        }
        GrantRecipient self = new GrantRecipient(SysOrgRoleGrant.POSITION, positionId);
        boolean referencedByOther = ctx.snapshot.grantScopes().stream()
                .anyMatch(scope -> Objects.equals(positionId, scope.getTargetId())
                        && !self.equals(new GrantRecipient(scope.getGrantType(), scope.getSourceId())));
        if (referencedByOther) {
            return new UnitDeleteBlock("ORG_POSITION_REFERENCED_BY_SCOPE", copy.get("org.position.unavailable.referencedByScope"));
        }
        return null;
    }

    // -------------------------------------------------------------------------
    // Parsing & lookup helpers
    // -------------------------------------------------------------------------

    private SysOrgUnit requireUnit(DomainOrgContext ctx, String orgId, GovernancePanelCopy copy) {
        SysOrgUnit unit = nonBlank(orgId) == null ? null : ctx.unitsById.get(orgId);
        if (unit == null) {
            throw new GovernancePanelRefusal("ORG_UNIT_NOT_FOUND", copy.get("org.unit.error.notFound"));
        }
        return unit;
    }

    private SysOrgPosition requirePosition(DomainOrgContext ctx, String positionId, GovernancePanelCopy copy) {
        SysOrgPosition pos = nonBlank(positionId) == null ? null : ctx.positionsById.get(positionId);
        if (pos == null) {
            throw new GovernancePanelRefusal("ORG_POSITION_NOT_FOUND", copy.get("org.position.error.notFound"));
        }
        return pos;
    }

    private SysOrgMembership requireMembership(DomainOrgContext ctx, String orgId, String userId, GovernancePanelCopy copy) {
        requireUnit(ctx, orgId, copy);
        for (SysOrgMembership m : ctx.membershipsByOrg.getOrDefault(orgId, List.of())) {
            if (Objects.equals(m.getUserId(), userId)) return m;
        }
        throw new GovernancePanelRefusal("ORG_MEMBERSHIP_NOT_FOUND", copy.get("org.membership.error.notFound"));
    }

    private MembershipKey parseMembershipKey(String key, GovernancePanelCopy copy) {
        if (key == null) {
            throw new GovernancePanelRefusal("ORG_MEMBERSHIP_INVALID_KEY", copy.get("org.membership.error.invalidKey"));
        }
        int sep = key.indexOf(':');
        if (sep <= 0 || sep >= key.length() - 1 || key.indexOf(':', sep + 1) >= 0) {
            throw new GovernancePanelRefusal("ORG_MEMBERSHIP_INVALID_KEY", copy.get("org.membership.error.invalidKey"));
        }
        return new MembershipKey(key.substring(0, sep), key.substring(sep + 1));
    }

    private GrantRecipient parseAndRequireGrantRecipient(DomainOrgContext ctx, String key, GovernancePanelCopy copy) {
        if (key == null) {
            throw new GovernancePanelRefusal("ORG_GRANT_INVALID_KEY", copy.get("org.grant.error.invalidKey"));
        }
        int sep = key.indexOf(':');
        if (sep <= 0 || sep >= key.length() - 1 || key.indexOf(':', sep + 1) >= 0) {
            throw new GovernancePanelRefusal("ORG_GRANT_INVALID_KEY", copy.get("org.grant.error.invalidKey"));
        }
        String type = key.substring(0, sep);
        String sourceId = key.substring(sep + 1);
        if (!VALID_GRANT_TYPES.contains(type)) {
            throw new GovernancePanelRefusal("ORG_GRANT_INVALID_KEY", copy.get("org.grant.error.invalidKey"));
        }
        if (SysOrgRoleGrant.POSITION.equals(type)) {
            if (!ctx.positionsById.containsKey(sourceId)) {
                throw new GovernancePanelRefusal("ORG_GRANT_RECIPIENT_NOT_FOUND", copy.get("org.grant.error.recipientNotFound"));
            }
        } else if (!ctx.unitsById.containsKey(sourceId)) {
            throw new GovernancePanelRefusal("ORG_GRANT_RECIPIENT_NOT_FOUND", copy.get("org.grant.error.recipientNotFound"));
        }
        return new GrantRecipient(type, sourceId);
    }

    private DomainOrgContext loadContext(String domainId) {
        OrganizationSnapshot snapshot = organizationSvc.getSnapshot(domainId);
        Set<String> domainUserIds = domainMembershipDao.queryList(CSysDomainMembership.builder().domainIdEqual(domainId).build())
                .stream().map(SysDomainMembership::getUserId).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, SysUser> usersById = new LinkedHashMap<>();
        if (!domainUserIds.isEmpty()) {
            userDao.getByIds(domainUserIds).stream()
                    .filter(u -> Objects.equals(1, u.getActive()) && Objects.equals(1, u.getEnable()))
                    .sorted(Comparator.comparing(SysUser::getLoginCode, Comparator.nullsLast(String::compareToIgnoreCase)))
                    .forEach(u -> usersById.put(u.getId(), u));
        }
        Map<String, SysRole> rolesById = new LinkedHashMap<>();
        roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
                .sorted(Comparator.comparing(SysRole::getRoleName, Comparator.nullsLast(String::compareToIgnoreCase)))
                .forEach(r -> rolesById.put(r.getId(), r));
        return new DomainOrgContext(snapshot, usersById, rolesById);
    }

    private static String normalizeParentId(String parentId) {
        return nonBlank(parentId) == null ? SystemUtils.ROOT_PARENT_ID : nonBlank(parentId);
    }

    private static String membershipKey(String orgId, String userId) {
        return orgId + ":" + userId;
    }

    private static String formatUserLabel(SysUser user) {
        String name = nonBlank(user.getUserName());
        String login = nonBlank(user.getLoginCode());
        if (name != null && login != null && !name.equals(login)) {
            return name + " (" + login + ")";
        }
        return name != null ? name : (login != null ? login : user.getId());
    }

    private static boolean matchesUser(SysUser user, String needle) {
        return (user.getUserName() != null && user.getUserName().toLowerCase(Locale.ROOT).contains(needle))
                || (user.getLoginCode() != null && user.getLoginCode().toLowerCase(Locale.ROOT).contains(needle));
    }

    private record MembershipKey(String orgId, String userId) {}

    private record UnitDeleteBlock(String code, String reason) {}

    private static final class DomainOrgContext {
        final OrganizationSnapshot snapshot;
        final Map<String, SysOrgUnit> unitsById = new LinkedHashMap<>();
        final Map<String, List<SysOrgUnit>> childrenByParent = new HashMap<>();
        final Map<String, List<SysOrgMembership>> membershipsByOrg = new HashMap<>();
        final Set<String> activeMembershipKeys = new HashSet<>();
        final Map<String, SysOrgPosition> positionsById = new LinkedHashMap<>();
        final Map<String, List<SysOrgPosition>> positionsByOrg = new HashMap<>();
        final Map<String, List<String>> assigneesByPosition = new HashMap<>();
        final Map<GrantRecipient, List<SysOrgRoleGrant>> roleGrantsByRecipient = new HashMap<>();
        final Map<GrantRecipient, List<SysOrgGrantScope>> scopesByRecipient = new HashMap<>();
        final Map<String, SysUser> usersById;
        final Map<String, SysRole> rolesById;

        DomainOrgContext(OrganizationSnapshot snapshot, Map<String, SysUser> usersById, Map<String, SysRole> rolesById) {
            this.snapshot = snapshot;
            this.usersById = usersById;
            this.rolesById = rolesById;
            for (SysOrgUnit unit : snapshot.units()) {
                unitsById.put(unit.getId(), unit);
                childrenByParent.computeIfAbsent(normalizeParentId(unit.getParentId()), k -> new ArrayList<>()).add(unit);
            }
            Comparator<SysOrgUnit> unitOrder = Comparator
                    .comparing(SysOrgUnit::getSort, Comparator.nullsLast(Integer::compareTo))
                    .thenComparing(SysOrgUnit::getName, Comparator.nullsLast(String::compareToIgnoreCase));
            childrenByParent.values().forEach(list -> list.sort(unitOrder));

            for (SysOrgMembership m : snapshot.memberships()) {
                membershipsByOrg.computeIfAbsent(m.getOrgId(), k -> new ArrayList<>()).add(m);
                if (usersById.containsKey(m.getUserId()) && unitsById.containsKey(m.getOrgId())) {
                    activeMembershipKeys.add(membershipKey(m.getOrgId(), m.getUserId()));
                }
            }
            for (SysOrgPosition pos : snapshot.positions()) {
                positionsById.put(pos.getId(), pos);
                positionsByOrg.computeIfAbsent(pos.getOrgId(), k -> new ArrayList<>()).add(pos);
            }
            for (SysOrgPositionAssignment a : snapshot.assignments()) {
                assigneesByPosition.computeIfAbsent(a.getPositionId(), k -> new ArrayList<>()).add(a.getUserId());
            }
            for (SysOrgRoleGrant rg : snapshot.roleGrants()) {
                roleGrantsByRecipient
                        .computeIfAbsent(new GrantRecipient(rg.getGrantType(), rg.getSourceId()), k -> new ArrayList<>())
                        .add(rg);
            }
            for (SysOrgGrantScope sc : snapshot.grantScopes()) {
                scopesByRecipient
                        .computeIfAbsent(new GrantRecipient(sc.getGrantType(), sc.getSourceId()), k -> new ArrayList<>())
                        .add(sc);
            }
        }

        List<SysOrgUnit> orderedUnits() {
            List<SysOrgUnit> ordered = new ArrayList<>();
            Set<String> visited = new HashSet<>();
            Deque<SysOrgUnit> stack = new ArrayDeque<>();
            List<SysOrgUnit> roots = new ArrayList<>(childrenByParent.getOrDefault(SystemUtils.ROOT_PARENT_ID, List.of()));
            for (int i = roots.size() - 1; i >= 0; i--) stack.push(roots.get(i));
            while (!stack.isEmpty()) {
                SysOrgUnit current = stack.pop();
                if (!visited.add(current.getId())) continue;
                ordered.add(current);
                List<SysOrgUnit> children = childrenByParent.getOrDefault(current.getId(), List.of());
                for (int i = children.size() - 1; i >= 0; i--) stack.push(children.get(i));
            }
            for (SysOrgUnit unit : unitsById.values()) {
                if (visited.add(unit.getId())) ordered.add(unit);
            }
            return ordered;
        }

        List<SysOrgPosition> orderedPositions() {
            List<SysOrgPosition> result = new ArrayList<>();
            for (SysOrgUnit unit : orderedUnits()) {
                List<SysOrgPosition> inOrg = new ArrayList<>(positionsByOrg.getOrDefault(unit.getId(), List.of()));
                inOrg.sort(Comparator.comparing(SysOrgPosition::getName, Comparator.nullsLast(String::compareToIgnoreCase)));
                result.addAll(inOrg);
            }
            return result;
        }

        Collection<SysUser> domainUsers() {
            return usersById.values();
        }

        String userSortKey(String userId) {
            SysUser user = usersById.get(userId);
            if (user == null) return userId == null ? "" : userId;
            return nonBlank(user.getUserName()) != null ? user.getUserName() : String.valueOf(user.getLoginCode());
        }

        List<SysOrgUnit> ancestors(String orgId) {
            List<SysOrgUnit> result = new ArrayList<>();
            Set<String> seen = new HashSet<>();
            SysOrgUnit current = unitsById.get(orgId);
            while (current != null) {
                String parentId = normalizeParentId(current.getParentId());
                if (SystemUtils.ROOT_PARENT_ID.equals(parentId) || !seen.add(parentId)) break;
                SysOrgUnit parent = unitsById.get(parentId);
                if (parent == null) break;
                result.addFirst(parent);
                current = parent;
            }
            return result;
        }

        List<String> unitPath(String orgId) {
            List<String> names = new ArrayList<>();
            for (SysOrgUnit ancestor : ancestors(orgId)) names.add(ancestor.getName());
            SysOrgUnit unit = unitsById.get(orgId);
            if (unit != null) names.add(unit.getName());
            return names;
        }

        String unitPathText(String orgId) {
            List<String> names = unitPath(orgId);
            return names.isEmpty() ? String.valueOf(orgId) : String.join(" / ", names);
        }

        String positionPathText(String positionId) {
            SysOrgPosition pos = positionsById.get(positionId);
            if (pos == null) return String.valueOf(positionId);
            return unitPathText(pos.getOrgId()) + " / " + pos.getName();
        }

        String staleMemberLabel(String memberKey) {
            int sep = memberKey.indexOf(':');
            if (sep <= 0 || sep >= memberKey.length() - 1) return memberKey;
            String orgId = memberKey.substring(0, sep);
            String userId = memberKey.substring(sep + 1);
            String orgPart = unitPathText(orgId);
            SysUser user = usersById.get(userId);
            String userPart = user != null ? formatUserLabel(user) : userId;
            return orgPart + " / " + userPart;
        }

        Set<String> selfAndDescendants(String rootId) {
            Set<String> visited = new HashSet<>();
            Deque<String> stack = new ArrayDeque<>();
            stack.push(rootId);
            while (!stack.isEmpty()) {
                String current = stack.pop();
                if (!visited.add(current)) continue;
                for (SysOrgUnit child : childrenByParent.getOrDefault(current, List.of())) {
                    stack.push(child.getId());
                }
            }
            return visited;
        }

        List<SysOrgPosition> positionsHeldInOrg(String orgId, String userId) {
            List<SysOrgPosition> held = new ArrayList<>();
            for (SysOrgPosition pos : positionsByOrg.getOrDefault(orgId, List.of())) {
                if (assigneesByPosition.getOrDefault(pos.getId(), List.of()).contains(userId)) {
                    held.add(pos);
                }
            }
            held.sort(Comparator.comparing(SysOrgPosition::getName, Comparator.nullsLast(String::compareToIgnoreCase)));
            return held;
        }

        List<SysRole> grantRoles(GrantRecipient recipient) {
            List<SysRole> roles = new ArrayList<>();
            for (SysOrgRoleGrant rg : roleGrantsByRecipient.getOrDefault(recipient, List.of())) {
                SysRole role = rolesById.get(rg.getRoleId());
                if (role != null) roles.add(role);
            }
            roles.sort(Comparator.comparing(SysRole::getRoleName, Comparator.nullsLast(String::compareToIgnoreCase)));
            return roles;
        }

        List<SysOrgGrantScope> grantScopes(GrantRecipient recipient) {
            return scopesByRecipient.getOrDefault(recipient, List.of());
        }

        boolean hasGrant(GrantRecipient recipient) {
            return !roleGrantsByRecipient.getOrDefault(recipient, List.of()).isEmpty()
                    || !scopesByRecipient.getOrDefault(recipient, List.of()).isEmpty();
        }
    }
}
