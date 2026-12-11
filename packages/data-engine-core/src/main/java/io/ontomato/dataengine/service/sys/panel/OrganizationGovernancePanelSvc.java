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

    /** Relative scopes in the order the grant form offers them, nested from the narrowest. */
    private static final List<String> RELATIVE_SCOPE_TYPES = List.of(
            SysOrgGrantScope.SELF_ORGANIZATION,
            SysOrgGrantScope.SELF_SUBTREE,
            SysOrgGrantScope.SELF_DESCENDANTS);

    /** The grant form's value for sharing no relative scope. */
    private static final String RELATIVE_NONE = "none";
    private static final int PREVIEW_NAMES = 10;
    private static final int PREVIEW_BASES = 5;
    private static final int ROW_NAMES = 4;

    private static final Set<String> VALID_GRANT_TYPES = Set.of(
            SysOrgRoleGrant.ORGANIZATION,
            SysOrgRoleGrant.SUBTREE,
            SysOrgRoleGrant.POSITION);

    private static final Set<String> SCOPE_FIELD_POINTERS = Set.of("/relativeScope", "/targets");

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
        List<GrantRecipient> own = new ArrayList<>();
        own.add(new GrantRecipient(SysOrgRoleGrant.SUBTREE, unit.getId()));
        own.add(new GrantRecipient(SysOrgRoleGrant.ORGANIZATION, unit.getId()));
        ctx.positionsByOrg.getOrDefault(orgId, List.of()).stream()
                .sorted(Comparator.comparing(SysOrgPosition::getName, Comparator.nullsLast(String::compareToIgnoreCase)))
                .forEach(position -> own.add(new GrantRecipient(SysOrgRoleGrant.POSITION, position.getId())));
        JSONArray rows = new JSONArray();
        for (GrantRecipient recipient : own) rows.add(grantListRow(ctx, recipient, unit, false, copy));
        for (SysOrgUnit ancestor : ctx.ancestors(orgId)) {
            GrantRecipient recipient = new GrantRecipient(SysOrgRoleGrant.SUBTREE, ancestor.getId());
            if (!ctx.hasGrant(recipient)) continue;
            rows.add(grantListRow(ctx, recipient, ancestor, true, copy));
        }
        return rows;
    }

    /** One row of an organization's grant table: whom the grant is given to and who that is now, and where it is edited. */
    private JSONObject grantListRow(
            DomainOrgContext ctx, GrantRecipient recipient, SysOrgUnit sourceUnit, boolean inherited, GovernancePanelCopy copy) {
        JSONObject rec = toGrantRecord(ctx, recipient, copy);
        JSONObject fields = rec.getJSONObject("fields");
        fields.put("inherited", inherited);
        fields.put("sourceUnit", ref(UNIT_TYPE, sourceUnit.getId(), sourceUnit.getName()));
        JSONObject display = new JSONObject();
        display.put("label", rec.getString("label"));
        display.put("people", rec.getString("subtitle"));
        display.put("inherited", inherited);
        display.put("source", sourceUnit.getName());
        fields.put("recipientDisplay", jsonField(display));
        return rec;
    }

    private static String peopleSummary(DomainOrgContext ctx, Set<String> userIds, GovernancePanelCopy copy) {
        if (userIds.isEmpty()) return copy.get("org.grant.people.none");
        return copy.format("org.grant.people",
                Map.of("count", userIds.size(), "names", ctx.nameList(userIds, ROW_NAMES, copy)));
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
                PanelFormFields.stringSchema(100),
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
                    PanelFormFields.stringSchema(255),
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
                null,
                null,
                false));
        fields.add(field(
                "/description",
                copy.get("org.unit.field.description"),
                textControl(true, 1000, 3),
                PanelFormFields.stringSchema(1000),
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
                "name", PanelFormFields.stringSchema(100),
                "parentId", PanelFormFields.schema("string"),
                "description", PanelFormFields.stringSchema(1000),
                "sort", PanelFormFields.schema("integer"));
        if (!creating) {
            bodyProperties.put("code", PanelFormFields.stringSchema(255));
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
        String name = nonBlank(values.getString("name"));
        if (name == null) {
            errors.add(fieldError("/name", "required", copy.get("org.unit.error.nameRequired")));
        } else if (name.length() > 100) {
            errors.add(fieldError("/name", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 100))));
        }
        if (existing != null && values.containsKey("code")) {
            String code = nonBlank(values.getString("code"));
            if (code == null) {
                errors.add(fieldError("/code", "required", copy.get("org.unit.error.codeBlank")));
            } else if (code.length() > 255) {
                errors.add(fieldError("/code", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 255))));
            }
        }
        String description = values.getString("description");
        if (description != null && description.trim().length() > 1000) {
            errors.add(fieldError("/description", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 1000))));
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
                null,
                null,
                false));
        fields.add(field(
                "/name",
                copy.get("org.position.field.name"),
                textControl(false, 100),
                PanelFormFields.stringSchema(100),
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
                PanelFormFields.stringSchema(1000),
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
                null,
                null,
                false));

        JSONObject bodySchema = JSONObject.of(
                "type", "object",
                "properties", JSONObject.of(
                        "orgId", PanelFormFields.schema("string"),
                        "name", PanelFormFields.stringSchema(100),
                        "description", PanelFormFields.stringSchema(1000),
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
        String name = nonBlank(values.getString("name"));
        if (name == null) {
            errors.add(fieldError("/name", "required", copy.get("org.position.error.nameRequired")));
        } else if (name.length() > 100) {
            errors.add(fieldError("/name", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 100))));
        }
        String description = values.getString("description");
        if (description != null && description.trim().length() > 1000) {
            errors.add(fieldError("/description", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 1000))));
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

        String base = relativeBase(ctx, recipient);
        JSONArray relativeOptions = new JSONArray();
        relativeOptions.add(option(RELATIVE_NONE, copy.get("org.grant.relative.none")));
        for (String type : RELATIVE_SCOPE_TYPES) {
            relativeOptions.add(option(type, relativeOptionLabel(ctx, type, base, copy)));
        }

        JSONArray sections = JSONArray.of(
                section("roles", copy.get("org.grant.section.roles.title"), copy.get("org.grant.section.roles.hint")),
                section("scopes", copy.get("org.grant.section.scopes.title"), copy.get("org.grant.section.scopes.hint")));

        JSONObject targetControl = selectControl(targetOptions(ctx, values, copy), true);
        targetControl.put("filterable", true);
        targetControl.put("placeholder", copy.get("org.grant.field.targets.placeholder"));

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
                null,
                "roles",
                false));
        fields.add(field(
                "/relativeScope",
                copy.get("org.grant.field.relativeScope"),
                selectControl(relativeOptions, false).fluentPut("presentation", "radio"),
                PanelFormFields.schema("string"),
                false,
                false,
                null,
                relativeHelp(ctx, recipient, copy),
                null,
                RELATIVE_NONE,
                "scopes",
                true));
        fields.add(field(
                "/targets",
                copy.get("org.grant.field.targets"),
                targetControl,
                PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                false,
                false,
                null,
                grantPreview(ctx, recipient, values, copy),
                null,
                null,
                "scopes",
                true));

        JSONObject bodySchema = JSONObject.of(
                "type", "object",
                "properties", JSONObject.of(
                        "roleIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                        "relativeScope", PanelFormFields.schema("string"),
                        "targets", PanelFormFields.arraySchema(PanelFormFields.schema("string"))));
        return describe(
                fields, sections, values, errors,
                "/panel/governance/org-grants/save",
                bodySchema);
    }

    /** The choices of the fixed part of a shared data scope: every organization with or without its descendants, every position and every current member. */
    private JSONArray targetOptions(DomainOrgContext ctx, JSONObject values, GovernancePanelCopy copy) {
        JSONArray options = new JSONArray();
        List<SysOrgUnit> units = ctx.orderedUnits();
        for (SysOrgUnit unit : units) {
            options.add(option(SysOrgRoleGrant.SUBTREE + ":" + unit.getId(),
                    copy.format("org.grant.target.subtree", Map.of("name", ctx.unitPathText(unit.getId())))));
        }
        for (SysOrgUnit unit : units) {
            options.add(option(SysOrgRoleGrant.ORGANIZATION + ":" + unit.getId(),
                    copy.format("org.grant.target.organization", Map.of("name", ctx.unitPathText(unit.getId())))));
        }
        for (SysOrgPosition position : ctx.orderedPositions()) {
            options.add(option(SysOrgRoleGrant.POSITION + ":" + position.getId(),
                    copy.format("org.grant.target.position", Map.of("name", ctx.positionPathText(position.getId())))));
        }
        Set<String> activeTargets = new HashSet<>();
        for (SysOrgUnit unit : units) {
            for (String userId : ctx.directMembers(unit.getId())) {
                String key = membershipKey(unit.getId(), userId);
                activeTargets.add(SysOrgGrantScope.MEMBER + ":" + key);
                options.add(option(SysOrgGrantScope.MEMBER + ":" + key,
                        copy.format("org.grant.target.member", Map.of("name", ctx.staleMemberLabel(key)))));
            }
        }
        for (String selected : stringList(values.get("targets"))) {
            GrantScope scope = parseTarget(selected);
            if (scope == null || !SysOrgGrantScope.MEMBER.equals(scope.scopeType()) || activeTargets.contains(selected)) continue;
            String key = membershipKey(scope.targetId(), scope.userId());
            options.add(option(selected,
                    copy.format("org.grant.target.member", Map.of("name", ctx.staleMemberLabel(key))),
                    null,
                    copy.get("org.grant.member.staleReason")));
        }
        return options;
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
            String relative = relativeValue(values);
            if (!RELATIVE_NONE.equals(relative) && !RELATIVE_SCOPE_TYPES.contains(relative)) {
                errors.add(fieldError("/relativeScope", "invalid_option", copy.get("org.grant.error.invalidScope")));
            }
            for (String target : stringList(values.get("targets"))) {
                GrantScope scope = parseTarget(target);
                if (scope != null && SysOrgGrantScope.MEMBER.equals(scope.scopeType())
                        && ctx.unitsById.containsKey(scope.targetId())
                        && !ctx.activeMembershipKeys.contains(membershipKey(scope.targetId(), scope.userId()))) {
                    errors.add(fieldError("/targets", "target_unavailable", copy.get("org.grant.error.staleMember")));
                    break;
                }
                if (scope == null || !targetExists(ctx, scope)) {
                    errors.add(fieldError("/targets", "invalid_option", copy.get("org.grant.error.invalidScope")));
                    break;
                }
            }
        }
        return errors;
    }

    private static boolean targetExists(DomainOrgContext ctx, GrantScope scope) {
        if (SysOrgRoleGrant.POSITION.equals(scope.scopeType())) return ctx.positionsById.containsKey(scope.targetId());
        if (SysOrgGrantScope.MEMBER.equals(scope.scopeType())) {
            return ctx.activeMembershipKeys.contains(membershipKey(scope.targetId(), scope.userId()));
        }
        return ctx.unitsById.containsKey(scope.targetId());
    }

    private Set<GrantScope> buildGrantScopes(JSONObject values) {
        Set<GrantScope> scopes = new LinkedHashSet<>();
        String relative = relativeValue(values);
        if (!RELATIVE_NONE.equals(relative)) scopes.add(new GrantScope(relative, null, null));
        for (String target : stringList(values.get("targets"))) scopes.add(parseTarget(target));
        return scopes;
    }

    private static String relativeValue(JSONObject values) {
        String relative = nonBlank(values.getString("relativeScope"));
        return relative == null ? RELATIVE_NONE : relative;
    }

    /**
     * One fixed target of a shared data scope, written {@code subtree:<org>}, {@code organization:<org>},
     * {@code position:<position>} or {@code member:<org>:<user>}; null when the value is none of these.
     */
    private static GrantScope parseTarget(String value) {
        int sep = value.indexOf(':');
        if (sep <= 0 || sep == value.length() - 1) return null;
        String type = value.substring(0, sep);
        String rest = value.substring(sep + 1);
        if (SysOrgGrantScope.MEMBER.equals(type)) {
            MembershipKey key = splitMembershipKey(rest);
            return key == null ? null : new GrantScope(SysOrgGrantScope.MEMBER, key.orgId(), key.userId());
        }
        boolean fixed = SysOrgRoleGrant.SUBTREE.equals(type) || SysOrgRoleGrant.ORGANIZATION.equals(type)
                || SysOrgRoleGrant.POSITION.equals(type);
        return fixed && rest.indexOf(':') < 0 ? new GrantScope(type, rest, null) : null;
    }

    private static String targetValue(SysOrgGrantScope scope) {
        return SysOrgGrantScope.MEMBER.equals(scope.getScopeType())
                ? SysOrgGrantScope.MEMBER + ":" + membershipKey(scope.getTargetId(), scope.getUserId())
                : scope.getScopeType() + ":" + scope.getTargetId();
    }

    /**
     * The organization a relative scope of this recipient is counted from: an organization's direct members and a
     * position's holders all sit in one organization; the members of a subtree each count from their own, so null.
     */
    private static String relativeBase(DomainOrgContext ctx, GrantRecipient recipient) {
        if (SysOrgRoleGrant.SUBTREE.equals(recipient.grantType())) return null;
        if (SysOrgRoleGrant.POSITION.equals(recipient.grantType())) {
            return ctx.positionsById.get(recipient.sourceId()).getOrgId();
        }
        return recipient.sourceId();
    }

    private static String relativeLabel(DomainOrgContext ctx, String type, String base, GovernancePanelCopy copy) {
        return base == null
                ? copy.get("org.grant.relative." + type)
                : copy.format("org.grant.relative." + type + ".at", Map.of("name", ctx.unitsById.get(base).getName()));
    }

    private static String relativeOptionLabel(DomainOrgContext ctx, String type, String base, GovernancePanelCopy copy) {
        String label = relativeLabel(ctx, type, base, copy);
        if (base == null) return label;
        if (SysOrgGrantScope.SELF_DESCENDANTS.equals(type) && ctx.childrenByParent.getOrDefault(base, List.of()).isEmpty()) {
            return copy.format("org.grant.relative.noDescendants", Map.of("label", label));
        }
        return copy.format("org.grant.labelCount",
                Map.of("label", label, "count", ctx.membersOf(relativeOrganizations(ctx, type, base)).size()));
    }

    private static String relativeHelp(DomainOrgContext ctx, GrantRecipient recipient, GovernancePanelCopy copy) {
        String base = relativeBase(ctx, recipient);
        if (base == null) return copy.get("org.grant.field.relativeScope.help.each");
        String key = SysOrgRoleGrant.POSITION.equals(recipient.grantType())
                ? "org.grant.field.relativeScope.help.position"
                : "org.grant.field.relativeScope.help.organization";
        return copy.format(key, Map.of("name", ctx.unitsById.get(base).getName()));
    }

    private static Set<String> relativeOrganizations(DomainOrgContext ctx, String type, String base) {
        if (SysOrgGrantScope.SELF_ORGANIZATION.equals(type)) return Set.of(base);
        Set<String> subtree = ctx.selfAndDescendants(base);
        if (SysOrgGrantScope.SELF_DESCENDANTS.equals(type)) subtree.remove(base);
        return subtree;
    }

    /** Whose data the recipient sees besides its own roles' once the form's values are saved, written for the reader. */
    private static String grantPreview(
            DomainOrgContext ctx, GrantRecipient recipient, JSONObject values, GovernancePanelCopy copy) {
        String relative = relativeValue(values);
        Set<String> fixed = new HashSet<>();
        for (String target : stringList(values.get("targets"))) {
            GrantScope scope = parseTarget(target);
            if (scope != null && targetExists(ctx, scope)) fixed.addAll(ctx.coveredBy(scope));
        }
        boolean relativeShared = RELATIVE_SCOPE_TYPES.contains(relative);
        String base = relativeBase(ctx, recipient);
        if (base != null || !relativeShared) {
            Set<String> covered = new HashSet<>(fixed);
            if (relativeShared) covered.addAll(ctx.membersOf(relativeOrganizations(ctx, relative, base)));
            if (covered.isEmpty()) return copy.get("org.grant.preview.none");
            return copy.format("org.grant.preview.count",
                    Map.of("count", covered.size(), "names", ctx.nameList(covered, PREVIEW_NAMES, copy)));
        }
        List<String> items = new ArrayList<>();
        int bases = 0;
        for (SysOrgUnit unit : ctx.orderedUnits()) {
            if (!ctx.selfAndDescendants(recipient.sourceId()).contains(unit.getId())
                    || ctx.directMembers(unit.getId()).isEmpty()) continue;
            if (++bases > PREVIEW_BASES) break;
            Set<String> covered = new HashSet<>(fixed);
            covered.addAll(ctx.membersOf(relativeOrganizations(ctx, relative, unit.getId())));
            items.add(copy.format("org.grant.preview.eachItem",
                    Map.of("name", unit.getName(), "count", covered.size())));
        }
        if (items.isEmpty()) return copy.get("org.grant.preview.none");
        String joined = String.join(copy.get("org.grant.preview.separator"), items);
        if (bases > PREVIEW_BASES) joined = copy.format("org.grant.names.more", Map.of("names", joined));
        return copy.format("org.grant.preview.each", Map.of("items", joined));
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
            String roleName = DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy);
            roleRefs.add(ref(ROLE_TYPE, role.getId(), roleName));
            roleTags.add(roleName);
        }
        fields.put("roles", roleRefs);
        fields.put("roleCount", roles.size());
        List<String> scopeLabels = describeScopeLabels(ctx, recipient, scopes, copy);
        fields.put("scopes", jsonField(describeScopeItems(ctx, recipient, scopes, copy)));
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
            String roleName = DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy);
            roleRefs.add(ref(ROLE_TYPE, role.getId(), roleName));
            roleTags.add(roleName);
        }
        fields.put("roles", roleRefs);
        fields.put("roleCount", roles.size());
        List<String> scopeLabels = describeScopeLabels(ctx, recipient, scopes, copy);
        fields.put("scopes", jsonField(describeScopeItems(ctx, recipient, scopes, copy)));
        fields.put("scopeCount", scopes.size());

        Map<String, List<String>> tags = new LinkedHashMap<>();
        if (!roleTags.isEmpty()) tags.put("roles", roleTags);
        if (!scopeLabels.isEmpty()) tags.put("scopes", scopeLabels);

        String people = peopleSummary(ctx, ctx.recipientPeople(recipient), copy);
        return record(key, GRANT_TYPE, label, people, fields, null, null, tags.isEmpty() ? null : tags);
    }

    private List<Map<String, Object>> describeScopeItems(
            DomainOrgContext ctx, GrantRecipient recipient, List<SysOrgGrantScope> scopes, GovernancePanelCopy copy) {
        List<Map<String, Object>> items = new ArrayList<>();
        for (SysOrgGrantScope scope : relativeFirst(scopes)) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("scopeType", scope.getScopeType());
            if (scope.getTargetId() != null) item.put("targetId", scope.getTargetId());
            if (scope.getUserId() != null) item.put("userId", scope.getUserId());
            item.put("label", describeScopeLabel(ctx, recipient, scope, copy));
            if (SysOrgGrantScope.MEMBER.equals(scope.getScopeType())) {
                String key = membershipKey(scope.getTargetId(), scope.getUserId());
                item.put("stale", !ctx.activeMembershipKeys.contains(key));
            }
            items.add(item);
        }
        return items;
    }

    private List<String> describeScopeLabels(
            DomainOrgContext ctx, GrantRecipient recipient, List<SysOrgGrantScope> scopes, GovernancePanelCopy copy) {
        return relativeFirst(scopes).stream().map(scope -> describeScopeLabel(ctx, recipient, scope, copy)).toList();
    }

    private static List<SysOrgGrantScope> relativeFirst(List<SysOrgGrantScope> scopes) {
        return scopes.stream()
                .sorted(Comparator.comparing(scope -> !RELATIVE_SCOPE_TYPES.contains(scope.getScopeType())))
                .toList();
    }

    private String describeScopeLabel(
            DomainOrgContext ctx, GrantRecipient recipient, SysOrgGrantScope scope, GovernancePanelCopy copy) {
        String type = scope.getScopeType();
        if (RELATIVE_SCOPE_TYPES.contains(type)) return relativeLabel(ctx, type, relativeBase(ctx, recipient), copy);
        if (SysOrgGrantScope.MEMBER.equals(type)) {
            String key = membershipKey(scope.getTargetId(), scope.getUserId());
            return copy.format("org.grant.target.member", Map.of("name", ctx.staleMemberLabel(key)));
        }
        String name = SysOrgRoleGrant.POSITION.equals(type)
                ? ctx.positionPathText(scope.getTargetId())
                : ctx.unitPathText(scope.getTargetId());
        return copy.format("org.grant.target." + type, Map.of("name", name));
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

    /**
     * The grant as its form edits it. Relative scopes nest, so the stored ones fold into the one that covers the same
     * people: the subtree, or own organization plus its descendants, is the subtree.
     */
    private JSONObject grantFormValues(DomainOrgContext ctx, GrantRecipient recipient) {
        JSONArray roleIds = new JSONArray();
        for (SysRole role : ctx.grantRoles(recipient)) roleIds.add(role.getId());

        Set<String> relative = new HashSet<>();
        JSONArray targets = new JSONArray();
        for (SysOrgGrantScope scope : ctx.grantScopes(recipient)) {
            if (RELATIVE_SCOPE_TYPES.contains(scope.getScopeType())) relative.add(scope.getScopeType());
            else targets.add(targetValue(scope));
        }
        String folded = relative.contains(SysOrgGrantScope.SELF_SUBTREE)
                || relative.containsAll(Set.of(SysOrgGrantScope.SELF_ORGANIZATION, SysOrgGrantScope.SELF_DESCENDANTS))
                ? SysOrgGrantScope.SELF_SUBTREE
                : relative.stream().findFirst().orElse(RELATIVE_NONE);
        return JSONObject.of("roleIds", roleIds, "relativeScope", folded, "targets", targets);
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
        MembershipKey parsed = key == null ? null : splitMembershipKey(key);
        if (parsed == null) {
            throw new GovernancePanelRefusal("ORG_MEMBERSHIP_INVALID_KEY", copy.get("org.membership.error.invalidKey"));
        }
        return parsed;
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

    private static MembershipKey splitMembershipKey(String key) {
        int sep = key.indexOf(':');
        if (sep <= 0 || sep >= key.length() - 1 || key.indexOf(':', sep + 1) >= 0) return null;
        return new MembershipKey(key.substring(0, sep), key.substring(sep + 1));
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

        /** Active direct members of an organization, in display order. */
        List<String> directMembers(String orgId) {
            return membershipsByOrg.getOrDefault(orgId, List.of()).stream()
                    .map(SysOrgMembership::getUserId)
                    .filter(usersById::containsKey)
                    .distinct()
                    .sorted(Comparator.comparing(this::userSortKey, String::compareToIgnoreCase))
                    .toList();
        }

        Set<String> membersOf(Collection<String> orgIds) {
            Set<String> users = new HashSet<>();
            for (String orgId : orgIds) users.addAll(directMembers(orgId));
            return users;
        }

        /** The people a fixed scope target names now: an organization's members, a position's holders or one member. */
        Set<String> coveredBy(GrantScope scope) {
            String type = scope.scopeType();
            if (SysOrgRoleGrant.SUBTREE.equals(type)) return membersOf(selfAndDescendants(scope.targetId()));
            if (SysOrgRoleGrant.ORGANIZATION.equals(type)) return membersOf(Set.of(scope.targetId()));
            if (SysOrgRoleGrant.POSITION.equals(type)) return holders(scope.targetId());
            return Set.of(scope.userId());
        }

        /** The people a grant is given to now. */
        Set<String> recipientPeople(GrantRecipient recipient) {
            if (SysOrgRoleGrant.POSITION.equals(recipient.grantType())) return holders(recipient.sourceId());
            if (SysOrgRoleGrant.SUBTREE.equals(recipient.grantType())) return membersOf(selfAndDescendants(recipient.sourceId()));
            return membersOf(Set.of(recipient.sourceId()));
        }

        private Set<String> holders(String positionId) {
            Set<String> users = new HashSet<>(assigneesByPosition.getOrDefault(positionId, List.of()));
            users.retainAll(usersById.keySet());
            return users;
        }

        /** Names of the given people in organization order, the first {@code limit} of them and a note of the rest. */
        String nameList(Set<String> userIds, int limit, GovernancePanelCopy copy) {
            Set<String> ordered = new LinkedHashSet<>();
            for (SysOrgUnit unit : orderedUnits()) {
                for (String userId : directMembers(unit.getId())) if (userIds.contains(userId)) ordered.add(userId);
            }
            ordered.addAll(userIds);
            List<String> names = ordered.stream().limit(limit).map(this::userSortKey).toList();
            String joined = String.join(copy.get("org.grant.names.separator"), names);
            return ordered.size() > limit ? copy.format("org.grant.names.more", Map.of("names", joined)) : joined;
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
