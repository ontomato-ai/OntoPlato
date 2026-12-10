package io.ontomato.dataengine.service.sys.impl;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collection;
import java.util.EnumMap;
import java.util.Locale;
import io.ontomato.dataengine.service.OntologyNeighborFacts;
import io.ontomato.dataengine.service.OntologyNeighborFacts.Link;
import io.ontomato.dataengine.service.OntologyNeighborFacts.Name;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.GrantNeighbors;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory.MemberRelation;
import io.ontomato.dataengine.service.OrganizationScope;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Supplier;
import java.util.stream.Collectors;

import org.springframework.jdbc.core.ConnectionCallback;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Service;
import org.springframework.util.function.SingletonSupplier;
import org.springframework.transaction.support.TransactionTemplate;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.CSysOrgMembership;
import io.ontomato.dataengine.dao.sys.CSysOrgPosition;
import io.ontomato.dataengine.dao.sys.CSysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.CSysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.CSysOrgUnit;
import io.ontomato.dataengine.dao.sys.CSysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.CSysUserPermissionAttr;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignmentDao;
import io.ontomato.dataengine.dao.sys.SysOrgPositionDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrantDao;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysOrgUnitDao;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScopeDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttrDao;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.bean.OrganizationRoleGrantView;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.RequiredArgsConstructor;
import io.ontomato.dataengine.util.SaTokenSession;

import static io.ontomato.dataengine.dao.sys.SysOrgRoleGrant.ORGANIZATION;
import static io.ontomato.dataengine.dao.sys.SysOrgRoleGrant.POSITION;
import static io.ontomato.dataengine.dao.sys.SysOrgRoleGrant.SUBTREE;

@Service
@RequiredArgsConstructor
public class OrganizationSvcImpl implements OrganizationSvc {

    private static final Set<String> RECIPIENT_TYPES = Set.of(ORGANIZATION, SUBTREE, POSITION);
    private static final List<String> ORG_GRANT_TYPES = List.of(ORGANIZATION, SUBTREE);
    private static final List<String> ORG_TARGET_SCOPE_TYPES = List.of(ORGANIZATION, SUBTREE, SysOrgGrantScope.MEMBER);
    private static final Set<DomainDataTable> ORG_WRITE_TABLES = Set.of(
            DomainDataTable.SYS_ORG_UNIT,
            DomainDataTable.SYS_ORG_MEMBERSHIP,
            DomainDataTable.SYS_ORG_POSITION,
            DomainDataTable.SYS_ORG_POSITION_ASSIGNMENT,
            DomainDataTable.SYS_ORG_ROLE_GRANT,
            DomainDataTable.SYS_ORG_GRANT_SCOPE);
    private static final String LOCK_ORG_TABLES_ROW_EXCLUSIVE = "LOCK TABLE "
            + DomainDataTable.CONFIG_PACKAGE_TABLES.stream()
                    .filter(ORG_WRITE_TABLES::contains)
                    .map(DomainDataTable::sql)
                    .collect(Collectors.joining(", "))
            + " IN ROW EXCLUSIVE MODE";
    private static final String GRAPH_GRANT_RECIPIENTS = """
            SELECT grant_type, source_id FROM sys_org_role_grant WHERE domain_id = ? %1$s
            UNION
            SELECT grant_type, source_id FROM sys_org_grant_scope WHERE domain_id = ? %1$s
            """;
    private static final String GRANT_RECIPIENT_KEY = "AND grant_type = ? AND source_id = ?";
    private static final String ROLE_GRANT_RECIPIENTS = """
            SELECT DISTINCT grant_type, source_id FROM sys_org_role_grant
            WHERE domain_id = ? AND TRIM(role_id) = ? AND grant_type IN ('organization', 'subtree', 'position')
              AND TRIM(source_id) <> ''
            """;
    private static final String UNIT_INSTANCES = "SELECT id, name, code FROM sys_org_unit WHERE domain_id = ?";
    private static final String POSITION_PARENT_NAME = "COALESCE(NULLIF(TRIM(u.name), ''), u.id)";
    private static final String POSITION_IN_DOMAIN = """
            FROM sys_org_position p
            LEFT JOIN sys_org_unit u ON u.domain_id = p.domain_id AND u.id = TRIM(p.org_id)
            WHERE p.domain_id = ? AND TRIM(p.org_id) <> ''
            """;
    private static final String POSITION_INSTANCES = "SELECT p.id, p.name, " + POSITION_PARENT_NAME + " AS org_name\n"
            + POSITION_IN_DOMAIN;
    private static final RowMapper<MemberOrganizationDirectory.UnitInstance> UNIT_INSTANCE = (row, index) ->
            new MemberOrganizationDirectory.UnitInstance(row.getString("id"), row.getString("name"), row.getString("code"));
    private static final RowMapper<MemberOrganizationDirectory.PositionInstance> POSITION_INSTANCE = (row, index) ->
            new MemberOrganizationDirectory.PositionInstance(row.getString("id"), row.getString("name"), row.getString("org_name"));
    private static final Set<String> TARGET_SCOPE_TYPES = Set.of(ORGANIZATION, SUBTREE, POSITION, SysOrgGrantScope.MEMBER);
    private static final Set<String> RELATIVE_SCOPE_TYPES = Set.of(SysOrgGrantScope.SELF_DESCENDANTS,
            SysOrgGrantScope.SELF_SUBTREE, SysOrgGrantScope.SELF_ORGANIZATION);

    private final SysOrgUnitDao unitDao;
    private final SysOrgMembershipDao membershipDao;
    private final SysOrgPositionDao positionDao;
    private final SysOrgPositionAssignmentDao assignmentDao;
    private final SysOrgRoleGrantDao roleGrantDao;
    private final SysUserPermissionAttrDao permissionAttrDao;
    private final SysOrgGrantScopeDao scopeDao;
    private final SysUserDao userDao;
    private final SysRoleDao roleDao;
    private final DomainMembershipSvc domainMemberships;
    private final TransactionTemplate transactions;
    private final JdbcTemplate jdbcTemplate;
    private volatile Boolean postgres;

    @Override
    public OrganizationSnapshot getSnapshot(String domainId) {
        requireDomain(domainId);
        return new OrganizationSnapshot(
                unitDao.queryList(CSysOrgUnit.builder().domainIdEqual(domainId).build(), "sort asc, name asc"),
                membershipDao.queryList(CSysOrgMembership.builder().domainIdEqual(domainId).build()),
                positionDao.queryList(CSysOrgPosition.builder().domainIdEqual(domainId).build(), "name asc"),
                assignmentDao.queryList(CSysOrgPositionAssignment.builder().domainIdEqual(domainId).build()),
                roleGrantDao.queryList(CSysOrgRoleGrant.builder().domainIdEqual(domainId).build()),
                scopeDao.queryList(CSysOrgGrantScope.builder().domainIdEqual(domainId).build()));
    }

    @Override
    public MemberOrganizationDirectory.Counts countGraphRecords(String domainId) {
        requireDomain(domainId);
        return jdbcTemplate.queryForObject("""
                SELECT (SELECT COUNT(*) FROM sys_org_unit WHERE domain_id = ?) AS units,
                       (SELECT COUNT(*) FROM sys_org_position WHERE domain_id = ?) AS positions,
                       (SELECT COUNT(*) FROM (%s) recipients) AS grants
                """.formatted(GRAPH_GRANT_RECIPIENTS.formatted("")), (row, index) -> new MemberOrganizationDirectory.Counts(
                    row.getLong("units"), row.getLong("positions"), row.getLong("grants")),
                domainId, domainId, domainId, domainId);
    }

    @Override
    public List<MemberOrganizationDirectory.UnitInstance> unitInstances(String domainId) {
        return jdbcTemplate.query(UNIT_INSTANCES, UNIT_INSTANCE, domainId);
    }

    @Override
    public List<MemberOrganizationDirectory.PositionInstance> positionInstances(String domainId) {
        return jdbcTemplate.query(POSITION_INSTANCES, POSITION_INSTANCE, domainId);
    }

    @Override
    public List<MemberOrganizationDirectory.UnitInstance> unitCenter(String domainId, String id) {
        return jdbcTemplate.query(UNIT_INSTANCES + " AND id = ?", UNIT_INSTANCE, domainId, id);
    }

    @Override
    public List<MemberOrganizationDirectory.PositionInstance> positionCenter(String domainId, String id) {
        return jdbcTemplate.query(POSITION_INSTANCES + " AND p.id = ?", POSITION_INSTANCE, domainId, id);
    }

    @Override
    public OntologyNeighborFacts unitChildLinks(String domainId, String centerId, boolean outgoing, boolean incoming) {
        return jdbcTemplate.query("""
                SELECT parent.id AS from_id, parent.id AS readable_from_id, parent.name AS from_name, parent.code AS from_detail,
                       child.id AS to_id, child.id AS readable_to_id, child.name AS to_name, child.code AS to_detail
                FROM sys_org_unit child
                JOIN sys_org_unit parent ON parent.domain_id = child.domain_id AND parent.id = TRIM(child.parent_id)
                WHERE child.domain_id = ? AND parent.id <> ? AND parent.id <> child.id
                  AND ((? AND parent.id = ?) OR (? AND child.id = ?))
                ORDER BY child.sort ASC, child.name ASC
                """, rows -> { return organizationLinks(rows); },
                domainId, SystemUtils.ROOT_PARENT_ID, outgoing, centerId, incoming, centerId);
    }

    @Override
    public OntologyNeighborFacts unitPositionLinks(String domainId, String centerId, boolean outgoing) {
        var sql = """
                SELECT TRIM(p.org_id) AS from_id, u.id AS readable_from_id, u.name AS from_name, u.code AS from_detail,
                       p.id AS to_id, p.id AS readable_to_id, p.name AS to_name, %s AS to_detail
                """.formatted(POSITION_PARENT_NAME) + POSITION_IN_DOMAIN
                + (outgoing ? " AND u.id = ?" : " AND p.id = ?") + " ORDER BY p.name ASC";
        return jdbcTemplate.query(sql, rows -> { return organizationLinks(rows); }, domainId, centerId);
    }

    @Override
    public OntologyNeighborFacts memberLinks(String domainId, MemberRelation relation, String centerId, boolean outgoing) {
        var endpoints = switch (relation) {
            case UNIT_MEMBERSHIP -> """
                    u.id AS readable_to_id, u.name AS to_name, u.code AS to_detail
                    FROM (%s) r
                    LEFT JOIN sys_org_unit u ON u.domain_id = ? AND u.id = r.target_id
                    """.formatted(scopedMemberLinks(relation, outgoing));
            case POSITION_ASSIGNMENT -> """
                    p.id AS readable_to_id, p.name AS to_name, %s AS to_detail
                    FROM (%s) r
                    LEFT JOIN sys_org_position p ON p.domain_id = ? AND p.id = r.target_id AND TRIM(p.org_id) <> ''
                    LEFT JOIN sys_org_unit u ON u.domain_id = p.domain_id AND u.id = TRIM(p.org_id)
                    """.formatted(POSITION_PARENT_NAME, scopedMemberLinks(relation, outgoing));
        };
        return jdbcTemplate.query("""
                SELECT r.member_id AS from_id, r.target_id AS to_id,
                       NULL AS readable_from_id, NULL AS from_name, NULL AS from_detail,
                """ + endpoints, rows -> { return organizationLinks(rows); }, domainId, centerId, domainId);
    }

    @Override
    public Set<String> linkedMemberIds(String domainId, MemberRelation relation, String targetId) {
        var sql = "SELECT DISTINCT member_id FROM (" + scopedMemberLinks(relation, false) + ") r";
        return Set.copyOf(jdbcTemplate.queryForList(sql, String.class, domainId, targetId));
    }

    private static String scopedMemberLinks(MemberRelation relation, boolean outgoing) {
        var table = relation == MemberRelation.UNIT_MEMBERSHIP ? "sys_org_membership" : "sys_org_position_assignment";
        var target = relation == MemberRelation.UNIT_MEMBERSHIP ? "org_id" : "position_id";
        return """
                SELECT TRIM(user_id) AS member_id, TRIM(%1$s) AS target_id FROM %2$s
                WHERE domain_id = ? AND TRIM(%3$s) = ? AND TRIM(user_id) <> '' AND TRIM(%1$s) <> ''
                """.formatted(target, table, outgoing ? "user_id" : target);
    }

    private static OntologyNeighborFacts organizationLinks(ResultSet rows) throws SQLException {
        var links = new ArrayList<Link>();
        var fromNames = new LinkedHashMap<String, Name>();
        var toNames = new LinkedHashMap<String, Name>();
        while (rows.next()) {
            var link = new Link(rows.getString("from_id"), rows.getString("to_id"));
            links.add(link);
            String fromId = rows.getString("readable_from_id");
            if (fromId != null) fromNames.put(fromId, new Name(fromId, rows.getString("from_name"), null, rows.getString("from_detail")));
            String toId = rows.getString("readable_to_id");
            if (toId != null) toNames.put(toId, new Name(toId, rows.getString("to_name"), null, rows.getString("to_detail")));
        }
        return new OntologyNeighborFacts(links, List.copyOf(fromNames.values()), List.copyOf(toNames.values()));
    }

    @Override
    public List<NamedGrantRecipient> namedGrantRecipients(String domainId) {
        return namedGrantRecipients(domainId, GRAPH_GRANT_RECIPIENTS.formatted(""), domainId, domainId);
    }

    @Override
    public List<NamedGrantRecipient> namedGrantRecipient(String domainId, String grantId) {
        var key = graphGrantRecipient(grantId);
        if (key == null) return List.of();
        return namedGrantRecipients(domainId, GRAPH_GRANT_RECIPIENTS.formatted(GRANT_RECIPIENT_KEY),
                domainId, key.grantType(), key.sourceId(), domainId, key.grantType(), key.sourceId());
    }

    @Override
    public GrantNeighbors grantRecipientLinks(String domainId, String centerId, boolean outgoing, boolean position) {
        if (!outgoing) {
            var target = position ? "AND source_id = ? AND grant_type = 'position'"
                    : "AND source_id = ? AND grant_type IN ('organization', 'subtree')";
            var recipients = namedGrantRecipients(domainId, GRAPH_GRANT_RECIPIENTS.formatted(target),
                    domainId, centerId, domainId, centerId);
            return recipientNeighbors(recipients, centerId);
        }
        var recipient = graphGrantRecipient(centerId);
        if (recipient == null || position != POSITION.equals(recipient.grantType()))
            return new GrantNeighbors(List.of(), List.of(), List.of());
        var targetId = recipient.sourceId();
        boolean exists = jdbcTemplate.queryForObject(
                "SELECT EXISTS (" + GRAPH_GRANT_RECIPIENTS.formatted(GRANT_RECIPIENT_KEY) + ")", Boolean.class,
                domainId, recipient.grantType(), targetId, domainId, recipient.grantType(), targetId);
        if (!exists) return new GrantNeighbors(List.of(), List.of(), List.of());
        var names = position ? positionCenter(domainId, targetId).stream()
                .map(row -> new Name(row.id(), row.name(), null, row.orgName())).toList()
                : unitCenter(domainId, targetId).stream().map(row -> new Name(row.id(), row.name(), null, row.code())).toList();
        return new GrantNeighbors(List.of(new Link(recipient.id(), targetId)), List.of(), names);
    }

    @Override
    public GrantNeighbors grantRoleLinks(String domainId, String centerId, boolean outgoing) {
        if (!outgoing) return recipientNeighbors(namedGrantRecipients(domainId, ROLE_GRANT_RECIPIENTS, domainId, centerId), centerId);
        var links = linkedGrantRoleIds(domainId, centerId).stream().map(roleId -> new Link(centerId, roleId)).toList();
        return new GrantNeighbors(links, List.of(), List.of());
    }

    @Override
    public Set<String> linkedGrantRoleIds(String domainId, String grantId) {
        var key = graphGrantRecipient(grantId);
        if (key == null) return Set.of();
        return new LinkedHashSet<>(jdbcTemplate.queryForList("""
                SELECT TRIM(role_id) FROM sys_org_role_grant
                WHERE domain_id = ? AND grant_type = ? AND source_id = ? AND TRIM(role_id) <> ''
                """, String.class, domainId, key.grantType(), key.sourceId()));
    }

    private static GrantNeighbors recipientNeighbors(List<NamedGrantRecipient> recipients, String targetId) {
        return new GrantNeighbors(recipients.stream().map(row -> new Link(row.recipient().id(), targetId)).toList(),
                recipients.stream().map(NamedGrantRecipient::instance).toList(), List.of());
    }

    private static GrantRecipient graphGrantRecipient(String id) {
        int separator = id.indexOf(':');
        if (separator <= 0 || separator == id.length() - 1) return null;
        String type = id.substring(0, separator);
        return RECIPIENT_TYPES.contains(type) ? new GrantRecipient(type, id.substring(separator + 1)) : null;
    }

    private List<NamedGrantRecipient> namedGrantRecipients(String domainId, String source, Object... sourceParameters) {
        var parameters = new ArrayList<>(List.of(sourceParameters));
        parameters.add(domainId);
        parameters.add(domainId);
        return jdbcTemplate.query("""
                SELECT r.grant_type, r.source_id, CASE WHEN TRIM(r.grant_type) = 'position' THEN p.name ELSE u.name END AS source_name
                FROM (%s) r
                LEFT JOIN sys_org_position p ON p.domain_id = ? AND p.id = TRIM(r.source_id)
                    AND TRIM(r.grant_type) = 'position' AND TRIM(p.org_id) <> ''
                LEFT JOIN sys_org_unit u ON u.domain_id = ? AND u.id = TRIM(r.source_id) AND TRIM(r.grant_type) <> 'position'
                """.formatted(source), (row, index) -> new NamedGrantRecipient(
                        new GrantRecipient(row.getString("grant_type"), row.getString("source_id")), row.getString("source_name")),
                parameters.toArray());
    }

    @Override
    public String saveOrgUnit(SysOrgUnit unit, String domainId) {
        return write(() -> {
            requireDomain(domainId);
            SystemUtils.assertParamNotEmpty(unit, "organization");
            if (SystemUtils.isEmpty(unit.getId())) {
                unit.setCode(SysOrgUnit.newCode());
            } else if (unit.getCode() != null) {
                unit.setCode(unit.getCode().trim());
            }
            unit.setDomainId(domainId);
            unit.setParentId(SystemUtils.isEmpty(unit.getParentId()) ? SystemUtils.ROOT_PARENT_ID : unit.getParentId());
            unit.setSort(unit.getSort() == null ? 0 : unit.getSort());

            lockTree(domainId);
            boolean creating = SystemUtils.isEmpty(unit.getId());
            if (!creating) requireOrg(unit.getId(), domainId);
            validateUnit(unit, unit.getCode() != null);
            unit.setName(unit.getName().trim());
            String unitId = unitDao.saveOrUpdate(unit);
            if (creating && SystemUtils.ROOT_PARENT_ID.equals(unit.getParentId())) {
                scopeDao.insert(SysOrgGrantScope.preset(domainId, unitId));
            }
            return unitId;
        });
    }

    @Override
    public String insertDomainConfigUnit(SysOrgUnit row) {
        validateUnit(row, true);
        return unitDao.insertStoredRow(row);
    }

    private void validateUnit(SysOrgUnit unit, boolean savesCode) {
        SystemUtils.assertParamNotEmpty(unit.getName(), "organization.name");
        SystemUtils.assertParamNotEmpty(unit.getParentId(), "organization.parent_id");
        SystemUtils.assertTrue(!SystemUtils.ROOT_PARENT_ID.equals(unit.getId()), "Organization id is the root parent marker");
        String code = unit.getCode();
        if (savesCode) SystemUtils.assertParamNotEmpty(code, "organization.code");
        List<SysOrgUnit> units = units(unit.getDomainId());
        for (SysOrgUnit existing : units) {
            if (Objects.equals(existing.getId(), unit.getId())) continue;
            SystemUtils.assertTrue(!savesCode || !code.equals(existing.getCode()), "Organization code is already in use: " + code);
            SystemUtils.assertTrue(!SystemUtils.ROOT_PARENT_ID.equals(unit.getParentId())
                    || !SystemUtils.ROOT_PARENT_ID.equals(existing.getParentId()),
                    "Each domain can maintain only one organization tree!");
        }
        if (SystemUtils.ROOT_PARENT_ID.equals(unit.getParentId())) return;
        Map<String, SysOrgUnit> byId = units.stream().collect(Collectors.toMap(SysOrgUnit::getId, value -> value));
        Set<String> visited = new HashSet<>();
        String current = unit.getParentId();
        while (!SystemUtils.ROOT_PARENT_ID.equals(current)) {
            SystemUtils.assertTrue(visited.add(current) && !Objects.equals(current, unit.getId()),
                    "Organization parent_id creates a circular relationship: " + current);
            SysOrgUnit parent = byId.get(current);
            SystemUtils.assertNotEmpty(parent, "Parent organization not found in the domain: " + current);
            current = parent.getParentId();
        }
    }

    @Override
    public void lockDomainForDirectorySync(String domainId) {
        lockOrgTablesForWrite();
        lockTree(domainId);
        jdbcTemplate.queryForList("SELECT id FROM sys_org_unit WHERE domain_id = ? ORDER BY id FOR UPDATE",
                String.class, domainId);
        jdbcTemplate.queryForList("SELECT id FROM sys_org_position WHERE domain_id = ? ORDER BY id FOR UPDATE",
                String.class, domainId);
        jdbcTemplate.queryForList("SELECT id FROM sys_domain_membership WHERE domain_id = ? ORDER BY user_id FOR UPDATE",
                String.class, domainId);
    }

    @Override
    public OrgUnitDeleteImpact inspectDeleteOrgUnit(String orgId, String domainId) {
        requireDomain(domainId);
        SubtreeDeleteScope scope = resolveSubtreeDeleteScope(orgId, domainId);
        Set<String> orgIds = scope.orgIds();
        Set<String> positionIds = positionDao.queryList(positionsIn(domainId, orgIds)).stream()
                .map(SysOrgPosition::getId).collect(Collectors.toCollection(LinkedHashSet::new));
        int memberCount = (int) membershipDao.queryList(membershipsIn(domainId, orgIds)).stream()
                .map(SysOrgMembership::getUserId).distinct().count();

        Set<GrantRecipient> ownedGrants = new LinkedHashSet<>();
        roleGrantDao.queryList(orgRoleGrants(domainId, orgIds))
                .forEach(g -> ownedGrants.add(new GrantRecipient(g.getGrantType(), g.getSourceId())));
        scopeDao.queryList(orgGrantScopes(domainId, orgIds))
                .forEach(s -> ownedGrants.add(new GrantRecipient(s.getGrantType(), s.getSourceId())));
        if (!positionIds.isEmpty()) {
            roleGrantDao.queryList(positionRoleGrants(domainId, positionIds))
                    .forEach(g -> ownedGrants.add(new GrantRecipient(g.getGrantType(), g.getSourceId())));
            scopeDao.queryList(positionGrantScopes(domainId, positionIds))
                    .forEach(s -> ownedGrants.add(new GrantRecipient(s.getGrantType(), s.getSourceId())));
        }

        int externalScopeCount = (int) scopeDao.queryList(orgTargetScopes(domainId, orgIds)).stream()
                .filter(s -> !ownedGrants.contains(new GrantRecipient(s.getGrantType(), s.getSourceId())))
                .count();
        if (!positionIds.isEmpty()) {
            externalScopeCount += (int) scopeDao.queryList(positionTargetScopes(domainId, positionIds)).stream()
                    .filter(s -> !ownedGrants.contains(new GrantRecipient(s.getGrantType(), s.getSourceId())))
                    .count();
        }

        return new OrgUnitDeleteImpact(
                orgId,
                scope.root().getName(),
                orgIds.size() - 1,
                memberCount,
                positionIds.size(),
                ownedGrants.size(),
                externalScopeCount);
    }

    @Override
    public void deleteOrgUnit(String orgId, String domainId) {
        write(() -> {
            lockTree(domainId);
            SubtreeDeleteScope scope = resolveSubtreeDeleteScope(orgId, domainId);
            Set<String> orgIds = scope.orgIds();
            lockRows("sys_org_unit", orgIds);
            Set<String> positionIds = positionDao.queryList(positionsIn(domainId, orgIds)).stream()
                    .map(SysOrgPosition::getId).collect(Collectors.toCollection(LinkedHashSet::new));
            if (!positionIds.isEmpty()) {
                lockRows("sys_org_position", positionIds);
            }
            Set<String> memberUserIds = membershipDao.queryList(membershipsIn(domainId, orgIds)).stream()
                    .map(SysOrgMembership::getUserId).collect(Collectors.toCollection(LinkedHashSet::new));
            if (!memberUserIds.isEmpty()) {
                lockMembers(memberUserIds, domainId);
            }

            scopeDao.deleteByCdt(orgGrantScopes(domainId, orgIds));
            scopeDao.deleteByCdt(orgTargetScopes(domainId, orgIds));
            roleGrantDao.deleteByCdt(orgRoleGrants(domainId, orgIds));
            if (!positionIds.isEmpty()) {
                scopeDao.deleteByCdt(positionGrantScopes(domainId, positionIds));
                scopeDao.deleteByCdt(positionTargetScopes(domainId, positionIds));
                roleGrantDao.deleteByCdt(positionRoleGrants(domainId, positionIds));
            }
            // Remove memberships (locked or not) before position assignments, matching removeMembership's order.
            membershipDao.deleteByCdt(membershipsIn(domainId, orgIds));
            if (!positionIds.isEmpty()) {
                assignmentDao.deleteByCdt(CSysOrgPositionAssignment.builder()
                        .domainIdEqual(domainId).positionIds(positionIds).build());
                positionDao.deleteByCdt(positionsIn(domainId, orgIds));
            }
            for (String unitId : scope.postOrderOrgIds()) {
                unitDao.deleteById(unitId);
            }
        });
    }

    private CSysOrgPosition positionsIn(String domainId, Set<String> orgIds) {
        return CSysOrgPosition.builder().domainIdEqual(domainId).orgIds(orgIds).build();
    }

    private CSysOrgMembership membershipsIn(String domainId, Set<String> orgIds) {
        return CSysOrgMembership.builder().domainIdEqual(domainId).orgIds(orgIds).build();
    }

    private CSysOrgRoleGrant orgRoleGrants(String domainId, Set<String> orgIds) {
        return CSysOrgRoleGrant.builder().domainIdEqual(domainId).grantTypes(ORG_GRANT_TYPES).sourceIds(orgIds).build();
    }

    private CSysOrgGrantScope orgGrantScopes(String domainId, Set<String> orgIds) {
        return CSysOrgGrantScope.builder().domainIdEqual(domainId).grantTypes(ORG_GRANT_TYPES).sourceIds(orgIds).build();
    }

    private CSysOrgRoleGrant positionRoleGrants(String domainId, Set<String> positionIds) {
        return CSysOrgRoleGrant.builder().domainIdEqual(domainId).grantTypeEqual(POSITION).sourceIds(positionIds).build();
    }

    private CSysOrgGrantScope positionGrantScopes(String domainId, Set<String> positionIds) {
        return CSysOrgGrantScope.builder().domainIdEqual(domainId).grantTypeEqual(POSITION).sourceIds(positionIds).build();
    }

    private CSysOrgGrantScope orgTargetScopes(String domainId, Set<String> orgIds) {
        return CSysOrgGrantScope.builder().domainIdEqual(domainId).scopeTypes(ORG_TARGET_SCOPE_TYPES).targetIds(orgIds).build();
    }

    private CSysOrgGrantScope positionTargetScopes(String domainId, Set<String> positionIds) {
        return CSysOrgGrantScope.builder().domainIdEqual(domainId).scopeTypeEqual(POSITION).targetIds(positionIds).build();
    }

    private record SubtreeDeleteScope(SysOrgUnit root, List<String> postOrderOrgIds, Set<String> orgIds) {}

    private SubtreeDeleteScope resolveSubtreeDeleteScope(String orgId, String domainId) {
        SystemUtils.assertParamNotEmpty(orgId, "orgId");
        OrgGraph graph = graph(domainId);
        SysOrgUnit root = graph.byId().get(orgId);
        SystemUtils.assertNotEmpty(root, "Organization not found in the domain: " + orgId);
        List<String> postOrder = new ArrayList<>();
        collectSubtreePostOrder(orgId, graph, postOrder);
        return new SubtreeDeleteScope(root, List.copyOf(postOrder), Set.copyOf(postOrder));
    }

    private void collectSubtreePostOrder(String current, OrgGraph graph, List<String> postOrder) {
        for (String childId : graph.childIds().getOrDefault(current, List.of())) {
            collectSubtreePostOrder(childId, graph, postOrder);
        }
        postOrder.add(current);
    }

    @Override
    public void saveMembership(String userId, String orgId, String domainId) {
        write(() -> {
            requireDomain(domainId);
            SystemUtils.assertParamNotEmpty(orgId, "orgId");
            lockRows("sys_org_unit", Set.of(orgId));
            lockMembers(Set.of(userId), domainId);
            requireUsers(Set.of(userId), domainId);
            requireOrg(orgId, domainId);
            // Joining again keeps the one membership, its lock and its assignments.
            if (!hasMembership(userId, orgId, domainId)) {
                membershipDao.insert(SysOrgMembership.builder().domainId(domainId).userId(userId).orgId(orgId)
                        .locked(0).build());
            }
        });
    }

    @Override
    public String insertDomainConfigMembership(SysOrgMembership row) {
        String domainId = row.getDomainId();
        requireDomainMember(row.getUserId(), domainId);
        requireOrg(row.getOrgId(), domainId);
        SystemUtils.assertTrue(Objects.equals(0, row.getLocked()) || locked(row),
                "Organization membership locked must be 0 or 1");
        SystemUtils.assertTrue(!hasMembership(row.getUserId(), row.getOrgId(), domainId),
                "Duplicate organization membership for user_id " + row.getUserId() + " and org_id " + row.getOrgId());
        return membershipDao.insertStoredRow(row);
    }

    private boolean hasMembership(String userId, String orgId, String domainId) {
        return !membershipDao.queryList(1, 1, CSysOrgMembership.builder()
                .domainIdEqual(domainId).userIdEqual(userId).orgIdEqual(orgId).build()).isEmpty();
    }

    @Override
    public void removeMembership(String userId, String orgId, String domainId) {
        write(() -> {
            SysOrgMembership membership = requireMembership(userId, orgId, domainId);
            SystemUtils.assertTrue(!locked(membership), "The membership is locked; unlock it before removing it!");
            end(membership);
        });
    }

    @Override
    public void setMembershipLocked(String userId, String orgId, boolean locked, String domainId) {
        write(() -> {
            SysOrgMembership membership = requireMembership(userId, orgId, domainId);
            membershipDao.updateSelective(membership.getId(), SysOrgMembership.builder().locked(locked ? 1 : 0).build());
        });
    }

    /** The user's membership of the organization, read under the user's lock. */
    private SysOrgMembership requireMembership(String userId, String orgId, String domainId) {
        lockMembers(Set.of(userId), domainId);
        requireUser(userId, domainId);
        requireOrg(orgId, domainId);
        SysOrgMembership membership = membershipDao.queryList(CSysOrgMembership.builder()
                .domainIdEqual(domainId).userIdEqual(userId).orgIdEqual(orgId).build()).stream().findFirst().orElse(null);
        SystemUtils.assertNotEmpty(membership, "The user is not a member of this organization!");
        return membership;
    }

    @Override
    public String savePosition(PositionDraft draft, String domainId) {
        return write(() -> {
            requireDomain(domainId);
            SystemUtils.assertParamNotEmpty(draft, "position");
            SystemUtils.assertTrue(draft.assigneeIds() != null,
                    "Saving a position requires assigneeIds; send an empty list to clear them!");
            SystemUtils.assertParamNotEmpty(draft.orgId(), "orgId");
            lockRows("sys_org_unit", Set.of(draft.orgId()));
            SysOrgPosition position = SysOrgPosition.builder().id(draft.id()).domainId(domainId)
                    .orgId(draft.orgId()).name(draft.name()).description(draft.description()).build();
            validatePosition(position);
            if (!SystemUtils.isEmpty(draft.id())) {
                lockRows("sys_org_position", Set.of(draft.id()));
                SysOrgPosition stored = requirePosition(draft.id(), domainId);
                SystemUtils.assertTrue(Objects.equals(stored.getOrgId(), draft.orgId()),
                        "An organization position cannot be moved to another organization!");
            }
            Set<String> assigneeIds = cleanIds(draft.assigneeIds());
            // Holding the assignees' locks until commit keeps a concurrent removal from the organization
            // from slipping between this membership check and the write.
            lockMembers(assigneeIds, domainId);
            requireUsers(assigneeIds, domainId);
            requireMembers(assigneeIds, draft.orgId(), domainId);

            position.setName(position.getName().trim());
            String positionId = positionDao.saveOrUpdate(position);

            assignmentDao.deleteByCdt(CSysOrgPositionAssignment.builder()
                    .domainIdEqual(domainId).positionIdEqual(positionId).build());
            if (!assigneeIds.isEmpty()) {
                assignmentDao.insertBatch(assigneeIds.stream().map(userId -> SysOrgPositionAssignment.builder()
                        .domainId(domainId).positionId(positionId).userId(userId).build()).toList());
            }
            return positionId;
        });
    }

    @Override
    public String insertDomainConfigPosition(SysOrgPosition row) {
        validatePosition(row);
        return positionDao.insertStoredRow(row);
    }

    private void validatePosition(SysOrgPosition position) {
        SystemUtils.assertParamNotEmpty(position.getName(), "position.name");
        requireOrg(position.getOrgId(), position.getDomainId());
    }

    @Override
    public String insertDomainConfigAssignment(SysOrgPositionAssignment row) {
        String domainId = row.getDomainId();
        SysOrgPosition position = requirePosition(row.getPositionId(), domainId);
        requireDomainMember(row.getUserId(), domainId);
        requireMembers(Set.of(row.getUserId()), position.getOrgId(), domainId);
        SystemUtils.assertIsEmpty(assignmentDao.queryList(1, 1, CSysOrgPositionAssignment.builder()
                .domainIdEqual(domainId).positionIdEqual(row.getPositionId()).userIdEqual(row.getUserId()).build()),
                "Duplicate position assignment for user_id " + row.getUserId() + " and position_id " + row.getPositionId());
        return assignmentDao.insertStoredRow(row);
    }

    @Override
    public int replaceMemberships(List<UserMemberships> memberships, String domainId) {
        return write(() -> {
            requireDomain(domainId);
            SystemUtils.assertTrue(memberships != null && !memberships.isEmpty(), "No memberships to replace!");
            Set<String> userIds = new LinkedHashSet<>();
            Set<String> orgIds = new LinkedHashSet<>();
            for (int i = 0; i < memberships.size(); i++) {
                UserMemberships item = memberships.get(i);
                SystemUtils.assertTrue(item != null, "Memberships at index " + i + " must not be null!");
                SystemUtils.assertTrue(present(item.userId()), "userId must not be empty at index " + i + "!");
                SystemUtils.assertTrue(userIds.add(item.userId()),
                        "Duplicate userId in memberships: " + item.userId() + " at index " + i + "!");
                SystemUtils.assertTrue(item.orgIds() != null,
                        "orgIds is required at index " + i + "; send an empty list to clear it!");
                SystemUtils.assertTrue(item.orgIds().stream().allMatch(OrganizationSvcImpl::present),
                        "orgIds must not contain empty ids at index " + i + "!");
                orgIds.addAll(item.orgIds());
            }
            lockRows("sys_org_unit", orgIds);
            lockMembers(userIds, domainId);
            requireUsers(userIds, domainId);
            requireOrgs(orgIds, domainId);

            Map<String, List<SysOrgMembership>> stored = membershipDao.queryList(CSysOrgMembership.builder()
                    .domainIdEqual(domainId).userIds(userIds).build()).stream()
                    .collect(Collectors.groupingBy(SysOrgMembership::getUserId));
            // Everything is checked before the first write, so a refusal changes nothing.
            List<SysOrgMembership> ended = new ArrayList<>();
            List<SysOrgMembership> added = new ArrayList<>();
            int changed = 0;
            for (UserMemberships item : memberships) {
                Set<String> missing = new LinkedHashSet<>(item.orgIds());
                int before = ended.size() + added.size();
                for (SysOrgMembership row : stored.getOrDefault(item.userId(), List.of())) {
                    if (missing.remove(row.getOrgId())) continue;
                    SystemUtils.assertTrue(!locked(row), "The membership of user " + item.userId() + " in organization "
                            + row.getOrgId() + " is locked; keep it in the list or unlock it first!");
                    ended.add(row);
                }
                missing.forEach(orgId -> added.add(SysOrgMembership.builder().domainId(domainId)
                        .userId(item.userId()).orgId(orgId).locked(0).build()));
                if (ended.size() + added.size() > before) changed++;
            }
            ended.forEach(this::end);
            if (!added.isEmpty()) membershipDao.insertBatch(added);
            return changed;
        });
    }

    @Override
    public void deletePosition(String positionId, String domainId) {
        write(() -> {
            lockRows("sys_org_position", Set.of(positionId));
            requirePosition(positionId, domainId);
            SystemUtils.assertIsEmpty(assignmentDao.queryList(1, 1,
                    CSysOrgPositionAssignment.builder().domainIdEqual(domainId).positionIdEqual(positionId).build()),
                    "The position has assignees and cannot be deleted!");
            // The position's own grant goes with it, even when it shares the position itself; a scope of another
            // grant naming the position still refuses.
            GrantRecipient holders = new GrantRecipient(POSITION, positionId);
            SystemUtils.assertTrue(scopeDao.queryList(CSysOrgGrantScope.builder().domainIdEqual(domainId)
                    .targetIdEqual(positionId).build()).stream()
                    .allMatch(scope -> holders.equals(new GrantRecipient(scope.getGrantType(), scope.getSourceId()))),
                    "The position is shared by an organization grant and cannot be deleted; remove it from that grant first!");
            removeGrant(holders, domainId);
            positionDao.deleteById(positionId);
        });
    }

    @Override
    public void saveGrant(GrantDraft draft, String domainId) {
        write(() -> {
            requireDomain(domainId);
            SystemUtils.assertParamNotEmpty(draft, "grant");
            SystemUtils.assertTrue(draft.recipient() != null && draft.roleIds() != null && draft.scopes() != null,
                    "Saving an organization grant requires recipient, roleIds and scopes; send empty lists to clear them!");
            GrantRecipient recipient = draft.recipient();
            GrantRecipient original = draft.original();
            requireRecipientShape(recipient);
            if (original != null) requireRecipientShape(original);
            Set<String> roleIds = cleanIds(draft.roleIds());
            Set<GrantScope> scopes = new LinkedHashSet<>(draft.scopes());
            SystemUtils.assertTrue(!roleIds.isEmpty() || !scopes.isEmpty(),
                    "Choose at least one role or shared data scope; delete the grant to remove it!");

            // Locks in a fixed order (organizations, positions, members) serialize writes of the original and the
            // new recipient's grant, and keep a referenced fact from being deleted, or a member from leaving the
            // organization, before this grant commits.
            Set<String> orgIds = new LinkedHashSet<>();
            Set<String> positionIds = new LinkedHashSet<>();
            Set<String> memberIds = new LinkedHashSet<>();
            (POSITION.equals(recipient.grantType()) ? positionIds : orgIds).add(recipient.sourceId());
            if (original != null) (POSITION.equals(original.grantType()) ? positionIds : orgIds).add(original.sourceId());
            for (GrantScope scope : scopes) {
                requireScopeShape(scope);
                if (RELATIVE_SCOPE_TYPES.contains(scope.scopeType())) continue;
                (POSITION.equals(scope.scopeType()) ? positionIds : orgIds).add(scope.targetId());
                if (SysOrgGrantScope.MEMBER.equals(scope.scopeType())) memberIds.add(scope.userId());
            }
            lockRows("sys_org_unit", orgIds);
            lockRows("sys_org_position", positionIds);
            lockMembers(memberIds, domainId);

            requireOrgs(orgIds, domainId);
            requirePositions(positionIds, domainId);
            requireGrantRoles(roleIds, domainId);
            if (original == null || !original.equals(recipient)) {
                SystemUtils.assertTrue(!hasGrant(recipient.sourceId(), recipient.grantType(), domainId),
                        "This recipient already has an organization grant; edit that grant instead!");
            }
            if (original != null) {
                SystemUtils.assertTrue(hasGrant(original.sourceId(), original.grantType(), domainId),
                        "The organization grant was changed or removed meanwhile; reload and try again!");
            }
            // A member scope the original grant already has may stay after the member left the organization; it
            // counts again only after rejoining. A newly added member scope must name a current member.
            Set<GrantScope> kept = original == null ? Set.of() : storedScopes(original, domainId);
            for (GrantScope scope : scopes) {
                if (!SysOrgGrantScope.MEMBER.equals(scope.scopeType())) continue;
                requireDomainMember(scope.userId(), domainId);
                if (!kept.contains(scope)) {
                    requireActiveUsers(Set.of(scope.userId()));
                    requireMembers(Set.of(scope.userId()), scope.targetId(), domainId);
                }
            }
            if (original != null) removeGrant(original, domainId);
            if (!roleIds.isEmpty()) {
                roleGrantDao.insertBatch(roleIds.stream().map(roleId -> SysOrgRoleGrant.builder().domainId(domainId)
                        .grantType(recipient.grantType()).sourceId(recipient.sourceId()).roleId(roleId).build()).toList());
            }
            if (!scopes.isEmpty()) {
                scopeDao.insertBatch(scopes.stream().map(scope -> SysOrgGrantScope.builder().domainId(domainId)
                        .grantType(recipient.grantType()).sourceId(recipient.sourceId())
                        .scopeType(scope.scopeType()).targetId(scope.targetId()).userId(scope.userId()).build()).toList());
            }
        });
    }

    @Override
    public String insertDomainConfigRoleGrant(SysOrgRoleGrant row) {
        String domainId = row.getDomainId();
        GrantRecipient recipient = recipient(row);
        requireRecipientShape(recipient);
        requireGrantTarget(recipient.grantType(), recipient.sourceId(), domainId);
        SystemUtils.assertParamNotEmpty(row.getRoleId(), "role_id");
        requireGrantRoles(Set.of(row.getRoleId()), domainId);
        SystemUtils.assertIsEmpty(roleGrantDao.queryList(1, 1, CSysOrgRoleGrant.builder().domainIdEqual(domainId)
                .grantTypeEqual(recipient.grantType()).sourceIdEqual(recipient.sourceId()).roleIdEqual(row.getRoleId()).build()),
                "Duplicate organization role grant for " + recipient.id() + " and role_id " + row.getRoleId());
        return roleGrantDao.insertStoredRow(row);
    }

    @Override
    public String insertDomainConfigGrantScope(SysOrgGrantScope row) {
        String domainId = row.getDomainId();
        GrantRecipient recipient = new GrantRecipient(row.getGrantType(), row.getSourceId());
        requireRecipientShape(recipient);
        requireGrantTarget(recipient.grantType(), recipient.sourceId(), domainId);
        GrantScope scope = grantScope(row);
        requireScopeShape(scope);
        if (!RELATIVE_SCOPE_TYPES.contains(scope.scopeType())) {
            requireGrantTarget(scope.scopeType(), scope.targetId(), domainId);
            if (SysOrgGrantScope.MEMBER.equals(scope.scopeType())) requireDomainMember(scope.userId(), domainId);
        }
        SystemUtils.assertTrue(!storedScopes(recipient, domainId).contains(scope),
                "Duplicate shared data scope for " + recipient.id() + ": " + scope);
        return scopeDao.insertStoredRow(row);
    }

    private void requireGrantRoles(Set<String> roleIds, String domainId) {
        validRoles(roleIds, domainId).forEach(DomainMemberPolicy::requireAssignable);
    }

    private void requireGrantTarget(String type, String id, String domainId) {
        if (POSITION.equals(type)) requirePositions(Set.of(id), domainId);
        else requireOrgs(Set.of(id), domainId);
    }

    private void requireScopeShape(GrantScope scope) {
        String type = scope == null ? null : scope.scopeType();
        boolean relative = type != null && RELATIVE_SCOPE_TYPES.contains(type);
        SystemUtils.assertTrue(type != null && (relative ? scope.targetId() == null && scope.userId() == null
                : TARGET_SCOPE_TYPES.contains(type) && !SystemUtils.isEmpty(scope.targetId())
                        && SysOrgGrantScope.MEMBER.equals(type) != SystemUtils.isEmpty(scope.userId())),
                "Invalid shared data scope (scope_type, target_id, user_id): " + scope);
    }

    private Set<GrantScope> storedScopes(GrantRecipient recipient, String domainId) {
        return scopeDao.queryList(CSysOrgGrantScope.builder().domainIdEqual(domainId)
                .grantTypeEqual(recipient.grantType()).sourceIdEqual(recipient.sourceId()).build()).stream()
                .map(OrganizationSvcImpl::grantScope).collect(Collectors.toSet());
    }

    private static GrantScope grantScope(SysOrgGrantScope row) {
        return new GrantScope(row.getScopeType(), row.getTargetId(), row.getUserId());
    }

    @Override
    public void deleteGrant(GrantRecipient recipient, String domainId) {
        write(() -> {
            requireDomain(domainId);
            requireRecipientShape(recipient);
            lockRows(POSITION.equals(recipient.grantType()) ? "sys_org_position" : "sys_org_unit", Set.of(recipient.sourceId()));
            SystemUtils.assertTrue(hasGrant(recipient.sourceId(), recipient.grantType(), domainId),
                    "The organization grant was changed or removed meanwhile; reload and try again!");
            removeGrant(recipient, domainId);
        });
    }

    @Override
    public OrganizationNames names(Collection<String> orgIds, Collection<String> positionIds, String domainId) {
        Map<String, List<String>> paths = new LinkedHashMap<>();
        Map<String, List<String>> positionPaths = new LinkedHashMap<>();
        List<SysOrgPosition> positions = positionDao.getByIds(cleanIds(positionIds)).stream()
                .filter(position -> Objects.equals(domainId, position.getDomainId())).toList();
        Set<String> selectedOrgIds = cleanIds(orgIds);
        if (!selectedOrgIds.isEmpty() || !positions.isEmpty()) {
            OrgGraph graph = graph(domainId);
            for (String orgId : selectedOrgIds) paths.put(orgId, path(orgId, graph));
            for (SysOrgPosition position : positions) {
                List<String> path = new ArrayList<>(path(position.getOrgId(), graph));
                path.add(position.getName());
                positionPaths.put(position.getId(), List.copyOf(path));
            }
        }
        return new OrganizationNames(paths, positionPaths);
    }

    @Override
    public Map<String, Set<String>> roleUsersFromOrganizationGrants(String domainId, Set<String> roleIds) {
        if (SystemUtils.isEmpty(domainId) || roleIds == null || roleIds.isEmpty()) return Map.of();
        List<SysOrgRoleGrant> matchingGrants = roleGrantDao.queryList(
                CSysOrgRoleGrant.builder().domainIdEqual(domainId).build()).stream()
                .filter(grant -> roleIds.contains(grant.getRoleId()))
                .toList();
        if (matchingGrants.isEmpty()) return Map.of();
        OrgGraph orgGraph = graph(domainId);
        List<SysOrgMembership> memberships = membershipDao.queryList(
                CSysOrgMembership.builder().domainIdEqual(domainId).build());
        Map<String, Set<String>> usersByOrg = new HashMap<>();
        for (SysOrgMembership membership : memberships) {
            addAll(usersByOrg, membership.getOrgId(), List.of(membership.getUserId()));
        }
        Set<String> allMembers = memberships.stream().map(SysOrgMembership::getUserId).collect(Collectors.toSet());
        Set<String> activeUsers = currentUsers(allMembers, domainId);
        Map<String, Set<String>> positionHolders = null;
        Map<String, SysOrgPosition> positionsById = null;
        Map<String, Set<String>> result = new LinkedHashMap<>();
        for (SysOrgRoleGrant grant : matchingGrants) {
            Set<String> covered = new LinkedHashSet<>();
            if (ORGANIZATION.equals(grant.getGrantType())) {
                for (String uid : usersByOrg.getOrDefault(grant.getSourceId(), Set.of())) {
                    if (activeUsers.contains(uid)) covered.add(uid);
                }
            } else if (SUBTREE.equals(grant.getGrantType())) {
                for (String orgId : descendants(Set.of(grant.getSourceId()), orgGraph)) {
                    for (String uid : usersByOrg.getOrDefault(orgId, Set.of())) {
                        if (activeUsers.contains(uid)) covered.add(uid);
                    }
                }
            } else if (POSITION.equals(grant.getGrantType())) {
                if (positionsById == null) {
                    positionsById = positionDao.queryList(CSysOrgPosition.builder().domainIdEqual(domainId).build())
                            .stream().collect(Collectors.toMap(SysOrgPosition::getId, p -> p));
                    positionHolders = holders(positionsById.keySet(), domainId);
                }
                SysOrgPosition pos = positionsById.get(grant.getSourceId());
                if (pos != null) {
                    Set<String> orgMembers = usersByOrg.getOrDefault(pos.getOrgId(), Set.of());
                    for (String uid : positionHolders.getOrDefault(pos.getId(), Set.of())) {
                        if (orgMembers.contains(uid) && activeUsers.contains(uid)) covered.add(uid);
                    }
                }
            }
            if (!covered.isEmpty()) addAll(result, grant.getRoleId(), covered);
        }
        return result;
    }

    @Override
    public UserOrganizationAuthorization getUserAuthorization(String userId, String domainId) {
        if (SystemUtils.isEmpty(userId) || SystemUtils.isEmpty(domainId)) {
            return new UserOrganizationAuthorization(List.of(), List::of, Set.of(), Map.of());
        }
        Map<String, Set<String>> contexts = new LinkedHashMap<>();
        membershipDao.queryList(CSysOrgMembership.builder().domainIdEqual(domainId).userIdEqual(userId).build())
                .forEach(membership -> contexts.put(membership.getOrgId(), Set.of(userId)));
        if (contexts.isEmpty()) return new UserOrganizationAuthorization(List.of(), List::of, Set.of(), Map.of());

        Map<GrantRecipient, Reach> reached = recipientsReaching(contexts, graph(domainId), domainId);
        var grantedRoles = roleGrants(reached.keySet(), domainId);
        Map<String, Set<String>> grantRoots = new LinkedHashMap<>();
        for (var grant : grantedRoles)
            addAll(grantRoots, grant.getRoleId(), reached.get(recipient(grant)).usersByContext().keySet());
        grantRoots.replaceAll((role, roots) -> Set.copyOf(roots));
        List<OrganizationRoleGrantView> grants = grantedRoles.stream()
                .map(grant -> new OrganizationRoleGrantView(grant.getId(), grant.getGrantType(), grant.getSourceId(),
                        reached.get(recipient(grant)).orgId(), grant.getRoleId()))
                .toList();
        return new UserOrganizationAuthorization(grants,
                SingletonSupplier.of(() -> readSharingScopes(reached, domainId)),
                Set.copyOf(contexts.keySet()), Map.copyOf(grantRoots));
    }

    private List<OrganizationShareView> readSharingScopes(Map<GrantRecipient, Reach> reached, String domainId) {
        List<SysOrgGrantScope> scopes = scopeDao.queryList(CSysOrgGrantScope.builder().domainIdEqual(domainId)
                .sourceIds(sourceIds(reached.keySet())).build()).stream()
                .filter(scope -> reached.containsKey(new GrantRecipient(scope.getGrantType(), scope.getSourceId())))
                .toList();
        // A member scope counts only while that membership lasts.
        Set<String> memberScopeUsers = scopes.stream().map(SysOrgGrantScope::getUserId).filter(Objects::nonNull)
                .collect(Collectors.toSet());
        Set<String> currentMemberships = memberScopeUsers.isEmpty() ? Set.of()
                : membershipDao.queryList(CSysOrgMembership.builder().domainIdEqual(domainId).userIds(memberScopeUsers)
                        .build()).stream().map(membership -> membership.getOrgId() + ":" + membership.getUserId())
                        .collect(Collectors.toSet());
        // A relative scope is taken at each organization through which the grant reaches the user.
        return scopes.stream()
                .filter(scope -> !SysOrgGrantScope.MEMBER.equals(scope.getScopeType())
                        || currentMemberships.contains(scope.getTargetId() + ":" + scope.getUserId()))
                .flatMap(scope -> {
                    Reach reach = reached.get(new GrantRecipient(scope.getGrantType(), scope.getSourceId()));
                    Collection<String> targetIds = RELATIVE_SCOPE_TYPES.contains(scope.getScopeType())
                            ? reach.usersByContext().keySet() : Collections.singletonList(scope.getTargetId());
                    return targetIds.stream().map(targetId -> new OrganizationShareView(scope.getGrantType(),
                            scope.getSourceId(), reach.orgId(), scope.getScopeType(), targetId, scope.getUserId()));
                })
                .toList();
    }

    @Override
    public List<SharedScopeCoverage> getSharedGrantCoverages(List<OrganizationShareView> shares, String domainId) {
        if (shares.isEmpty()) return List.of();
        OrgGraph graph = graph(domainId);
        List<Map<String, Set<String>>> scopeContexts = sharedContexts(shares, graph, domainId);
        Map<String, Set<String>> contexts = new LinkedHashMap<>();
        scopeContexts.forEach(scope -> scope.forEach((orgId, userIds) -> addAll(contexts, orgId, userIds)));
        Map<GrantRecipient, Reach> reached = recipientsReaching(contexts, graph, domainId);
        // Only current people count: a disabled account, or one no longer in the domain, keeps its organization
        // relations but contributes nothing until it is usable again. A role left without contributors yields no
        // coverage, so it never becomes an unparameterized grant of its rule.
        Set<String> current = currentUsers(contexts.values().stream().flatMap(Set::stream)
                .collect(Collectors.toSet()), domainId);
        List<SysOrgRoleGrant> grants = roleGrants(reached.keySet(), domainId);
        List<SharedScopeCoverage> coverages = new ArrayList<>();
        for (int i = 0; i < shares.size(); i++) {
            Map<String, Set<String>> scope = scopeContexts.get(i);
            Map<String, Set<String>> contributorsByRole = new LinkedHashMap<>();
            for (SysOrgRoleGrant grant : grants) {
                Set<String> contributors = new LinkedHashSet<>();
                reached.get(recipient(grant)).usersByContext().forEach((orgId, userIds) -> userIds.stream()
                        .filter(userId -> current.contains(userId) && scope.getOrDefault(orgId, Set.of()).contains(userId))
                        .forEach(contributors::add));
                if (!contributors.isEmpty()) addAll(contributorsByRole, grant.getRoleId(), contributors);
            }
            int covered = (int) scope.values().stream().flatMap(Set::stream).distinct().filter(current::contains).count();
            coverages.add(new SharedScopeCoverage(shares.get(i), List.copyOf(scope.keySet()), covered, contributorsByRole));
        }
        return coverages;
    }

    /**
     * The people of each shared scope, in order, by the organization in whose context they count: organization,
     * subtree and relative scopes take the current members of each of their organizations (a relative scope's
     * targetId being the base it is taken at), a position scope its current holders in the position's
     * organization, and a member scope that member (getUserAuthorization keeps a member scope only while its
     * membership lasts). Every organization of a scope is listed, those without members included.
     */
    private List<Map<String, Set<String>>> sharedContexts(List<OrganizationShareView> shares, OrgGraph graph, String domainId) {
        List<Set<String>> scopeOrgIds = new ArrayList<>();
        Set<String> positionIds = new LinkedHashSet<>();
        for (OrganizationShareView share : shares) {
            if (RELATIVE_SCOPE_TYPES.contains(share.scopeType())) {
                scopeOrgIds.add(relativeIds(Set.of(share.targetId()), OrganizationScope.valueOf(share.scopeType().toUpperCase(Locale.ROOT)), graph));
                continue;
            }
            scopeOrgIds.add(switch (share.scopeType()) {
                case ORGANIZATION -> Set.of(share.targetId());
                case SUBTREE -> descendants(Set.of(share.targetId()), graph);
                case SysOrgGrantScope.MEMBER -> Set.of();
                case POSITION -> {
                    positionIds.add(share.targetId());
                    yield Set.of();
                }
                default -> throw new ServiceException("Unknown shared data scope type: " + share.scopeType());
            });
        }
        Map<String, SysOrgPosition> positions = positionDao.getByIds(positionIds).stream()
                .filter(position -> Objects.equals(domainId, position.getDomainId()))
                .collect(Collectors.toMap(SysOrgPosition::getId, value -> value));
        SystemUtils.assertTrue(positions.size() == positionIds.size(), "A shared data scope references an invalid position!");
        Map<String, Set<String>> holders = holders(positionIds, domainId);
        Set<String> orgIds = scopeOrgIds.stream().flatMap(Set::stream).collect(Collectors.toSet());
        Map<String, Set<String>> members = new HashMap<>();
        if (!orgIds.isEmpty()) {
            membershipDao.queryList(CSysOrgMembership.builder().domainIdEqual(domainId).orgIds(orgIds).build())
                    .forEach(membership -> members.computeIfAbsent(membership.getOrgId(), ignored -> new LinkedHashSet<>())
                            .add(membership.getUserId()));
        }

        List<Map<String, Set<String>>> contexts = new ArrayList<>();
        for (int i = 0; i < shares.size(); i++) {
            OrganizationShareView share = shares.get(i);
            Map<String, Set<String>> scope = new LinkedHashMap<>();
            if (POSITION.equals(share.scopeType())) {
                scope.put(positions.get(share.targetId()).getOrgId(), holders.getOrDefault(share.targetId(), Set.of()));
            } else if (SysOrgGrantScope.MEMBER.equals(share.scopeType())) {
                scope.put(share.targetId(), Set.of(share.userId()));
            } else {
                for (String orgId : scopeOrgIds.get(i)) scope.put(orgId, members.getOrDefault(orgId, Set.of()));
            }
            contexts.add(scope);
        }
        return contexts;
    }

    /**
     * Every grant recipient that reaches the given people in the given organizations, with the people it reaches:
     * the organization itself, each organization of its path from the root as a subtree, and the positions of the
     * organization they hold. This is the one rule deciding who an organization grant is given to.
     */
    private Map<GrantRecipient, Reach> recipientsReaching(Map<String, Set<String>> usersByOrg, OrgGraph graph, String domainId) {
        Map<GrantRecipient, Reach> reached = new LinkedHashMap<>();
        for (Map.Entry<String, Set<String>> context : usersByOrg.entrySet()) {
            reach(reached, ORGANIZATION, context.getKey(), context.getKey(), context.getKey(), context.getValue());
            for (String ancestor : ancestors(List.of(context.getKey()), graph)) {
                reach(reached, SUBTREE, ancestor, ancestor, context.getKey(), context.getValue());
            }
        }
        Map<String, SysOrgPosition> positions = usersByOrg.isEmpty() ? Map.of()
                : positionDao.queryList(CSysOrgPosition.builder().domainIdEqual(domainId).orgIds(usersByOrg.keySet()).build())
                        .stream().collect(Collectors.toMap(SysOrgPosition::getId, value -> value));
        holders(positions.keySet(), domainId).forEach((positionId, userIds) -> {
            SysOrgPosition position = positions.get(positionId);
            Set<String> reachedHolders = new LinkedHashSet<>(userIds);
            reachedHolders.retainAll(usersByOrg.get(position.getOrgId()));
            if (!reachedHolders.isEmpty()) {
                reach(reached, POSITION, positionId, position.getOrgId(), position.getOrgId(), reachedHolders);
            }
        });
        return reached;
    }

    private List<SysOrgRoleGrant> roleGrants(Set<GrantRecipient> recipients, String domainId) {
        if (recipients.isEmpty()) return List.of();
        List<SysOrgRoleGrant> grants = roleGrantDao.queryList(CSysOrgRoleGrant.builder().domainIdEqual(domainId)
                .sourceIds(sourceIds(recipients)).build()).stream()
                .filter(grant -> recipients.contains(recipient(grant)))
                .toList();
        validRoles(grants.stream().map(SysOrgRoleGrant::getRoleId).collect(Collectors.toSet()), domainId);
        return grants;
    }

    private Map<String, Set<String>> holders(Collection<String> positionIds, String domainId) {
        Map<String, Set<String>> holders = new HashMap<>();
        if (positionIds.isEmpty()) return holders;
        assignmentDao.queryList(CSysOrgPositionAssignment.builder().domainIdEqual(domainId).positionIds(positionIds).build())
                .forEach(assignment -> holders.computeIfAbsent(assignment.getPositionId(), ignored -> new LinkedHashSet<>())
                        .add(assignment.getUserId()));
        return holders;
    }

    private static <K> void addAll(Map<K, Set<String>> target, K key, Collection<String> userIds) {
        target.computeIfAbsent(key, ignored -> new LinkedHashSet<>()).addAll(userIds);
    }

    private static void reach(Map<GrantRecipient, Reach> reached, String grantType, String sourceId, String orgId,
            String contextOrgId, Collection<String> userIds) {
        if (userIds.isEmpty()) return;
        addAll(reached.computeIfAbsent(new GrantRecipient(grantType, sourceId),
                ignored -> new Reach(orgId, new LinkedHashMap<>())).usersByContext(), contextOrgId, userIds);
    }

    private static GrantRecipient recipient(SysOrgRoleGrant grant) {
        return new GrantRecipient(grant.getGrantType(), grant.getSourceId());
    }

    private static Set<String> sourceIds(Collection<GrantRecipient> recipients) {
        return recipients.stream().map(GrantRecipient::sourceId).collect(Collectors.toCollection(LinkedHashSet::new));
    }

    private void requireRecipientShape(GrantRecipient recipient) {
        SystemUtils.assertTrue(recipient != null && recipient.grantType() != null
                && RECIPIENT_TYPES.contains(recipient.grantType()) && !SystemUtils.isEmpty(recipient.sourceId()),
                "Invalid organization grant recipient: " + recipient);
    }

    /** Whether the recipient (of any type when grantType is null) has a role grant or a shared scope. */
    private boolean hasGrant(String sourceId, String grantType, String domainId) {
        return !roleGrantDao.queryList(1, 1, CSysOrgRoleGrant.builder().domainIdEqual(domainId)
                        .grantTypeEqual(grantType).sourceIdEqual(sourceId).build()).isEmpty()
                || !scopeDao.queryList(1, 1, CSysOrgGrantScope.builder().domainIdEqual(domainId)
                        .grantTypeEqual(grantType).sourceIdEqual(sourceId).build()).isEmpty();
    }

    private void removeGrant(GrantRecipient recipient, String domainId) {
        roleGrantDao.deleteByCdt(CSysOrgRoleGrant.builder().domainIdEqual(domainId)
                .grantTypeEqual(recipient.grantType()).sourceIdEqual(recipient.sourceId()).build());
        scopeDao.deleteByCdt(CSysOrgGrantScope.builder().domainIdEqual(domainId)
                .grantTypeEqual(recipient.grantType()).sourceIdEqual(recipient.sourceId()).build());
    }

    @Override
    public void deleteUserRelations(Set<String> userIds, String domainId) {
        try {
            Set<String> selected = cleanIds(userIds);
            if (selected.isEmpty()) return;
            membershipDao.deleteByCdt(CSysOrgMembership.builder().domainIdEqual(domainId).userIds(selected).build());
            assignmentDao.deleteByCdt(CSysOrgPositionAssignment.builder().domainIdEqual(domainId).userIds(selected).build());
            permissionAttrDao.deleteByCdt(CSysUserPermissionAttr.builder().domainIdEqual(domainId).userIds(selected).build());
            scopeDao.deleteByCdt(CSysOrgGrantScope.builder().domainIdEqual(domainId).userIds(selected).build());
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    /**
     * Runs one organization write in a single database transaction, then rotates the authorization
     * generation after the commit (or the rollback), so no recalculation can cache the pre-commit state.
     */
    private <T> T write(Supplier<T> work) {
        try {
            return transactions.execute(status -> {
                lockOrgTablesForWrite();
                return work.get();
            });
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private void write(Runnable work) {
        write(() -> {
            work.run();
            return null;
        });
    }

    /**
     * Takes ROW EXCLUSIVE on the organization tables in {@link DomainDataTable#CONFIG_PACKAGE_TABLES} order before
     * any SELECT ... FOR UPDATE, so a concurrent {@link DomainConfigImportService} (which takes SHARE ROW EXCLUSIVE
     * in the same table order) waits at sys_org_unit instead of taking SHARE ROW EXCLUSIVE while this transaction
     * holds ROW SHARE + row locks and later requests ROW EXCLUSIVE.
     */
    private void lockOrgTablesForWrite() {
        Boolean cached = postgres;
        if (cached == null) {
            cached = Boolean.TRUE.equals(jdbcTemplate.execute((ConnectionCallback<Boolean>) conn ->
                    "PostgreSQL".equalsIgnoreCase(conn.getMetaData().getDatabaseProductName())));
            postgres = cached;
        }
        if (cached) {
            jdbcTemplate.execute(LOCK_ORG_TABLES_ROW_EXCLUSIVE);
        }
    }

    private void lockMembers(Collection<String> userIds, String domainId) {
        DomainMembershipSvc.lockMembers(jdbcTemplate, userIds, domainId);
    }

    /**
     * Serializes changes of the domain's organization tree (creating, moving and deleting units) on the domain row,
     * so that each checks the one-root and no-cycle rules against the tree the previous change committed. Taken
     * before any unit, position or user lock.
     */
    private void lockTree(String domainId) {
        SystemUtils.assertTrue(!jdbcTemplate.queryForList("SELECT id FROM sys_domain WHERE id = ? FOR UPDATE",
                String.class, domainId).isEmpty(), "Domain not found: " + domainId);
    }

    /**
     * Serializes writes that check or delete the given organization units or positions; taken before any user lock
     * and before the rows are read, in id order.
     */
    private void lockRows(String table, Collection<String> ids) {
        List<String> ordered = ids.stream().distinct().sorted().toList();
        if (ordered.isEmpty()) return;
        jdbcTemplate.queryForList("SELECT id FROM " + table + " WHERE id IN ("
                + String.join(",", Collections.nCopies(ordered.size(), "?")) + ") ORDER BY id FOR UPDATE",
                String.class, ordered.toArray());
    }

    /** Ends one membership, read under the user's lock, together with the user's assignments to the organization's positions. */
    private void end(SysOrgMembership membership) {
        membershipDao.deleteById(membership.getId());
        Set<String> positionIds = positionDao.queryList(CSysOrgPosition.builder()
                .domainIdEqual(membership.getDomainId()).orgIdEqual(membership.getOrgId()).build()).stream()
                .map(SysOrgPosition::getId).collect(Collectors.toSet());
        if (!positionIds.isEmpty()) {
            assignmentDao.deleteByCdt(CSysOrgPositionAssignment.builder().domainIdEqual(membership.getDomainId())
                    .userIdEqual(membership.getUserId()).positionIds(positionIds).build());
        }
    }

    private static boolean locked(SysOrgMembership membership) {
        return Objects.equals(1, membership.getLocked());
    }

    private static boolean present(String id) {
        return id != null && !id.isBlank();
    }

    private void requireMembers(Collection<String> userIds, String orgId, String domainId) {
        if (userIds.isEmpty()) return;
        Set<String> members = membershipDao.queryList(CSysOrgMembership.builder()
                .domainIdEqual(domainId).orgIdEqual(orgId).userIds(userIds).build()).stream()
                .map(SysOrgMembership::getUserId).collect(Collectors.toSet());
        SystemUtils.assertTrue(members.containsAll(userIds),
                "Users " + userIds.stream().filter(userId -> !members.contains(userId)).toList()
                        + " do not belong to organization " + orgId);
    }

    private List<SysRole> validRoles(Collection<String> roleIds, String domainId) {
        Set<String> selected = cleanIds(roleIds);
        if (selected.isEmpty()) return List.of();
        List<SysRole> valid = roleDao.getByIds(selected).stream()
                .filter(role -> Objects.equals(domainId, role.getDomainId())).toList();
        SystemUtils.assertTrue(valid.size() == selected.size(), "Role not found in the domain among role IDs " + selected);
        return valid;
    }

    /** The given users whose account is usable and who still belong to the domain. */
    private Set<String> currentUsers(Collection<String> userIds, String domainId) {
        return userDao.getByIds(cleanIds(userIds)).stream()
                .filter(user -> DomainMembershipSvc.active(user) && domainMemberships.get(user.getId(), domainId) != null)
                .map(SysUser::getId).collect(Collectors.toSet());
    }

    private void requireUsers(Collection<String> userIds, String domainId) {
        userIds.forEach(userId -> requireDomainMember(userId, domainId));
        requireActiveUsers(userIds);
    }

    private void requireDomainMember(String userId, String domainId) {
        SystemUtils.assertTrue(domainMemberships.get(userId, domainId) != null,
                "user_id does not belong to the domain: " + userId);
    }

    private void requireActiveUsers(Collection<String> userIds) {
        if (userIds.isEmpty()) return;
        long active = userDao.getByIds(userIds).stream().filter(DomainMembershipSvc::active).count();
        SystemUtils.assertTrue(active == userIds.size(), "User account not found or disabled among user IDs " + userIds);
    }

    private void requireOrgs(Collection<String> orgIds, String domainId) {
        Set<String> selected = cleanIds(orgIds);
        if (selected.isEmpty()) return;
        Set<String> valid = unitDao.getByIds(selected).stream()
                .filter(org -> Objects.equals(domainId, org.getDomainId()))
                .map(SysOrgUnit::getId).collect(Collectors.toSet());
        SystemUtils.assertTrue(valid.size() == selected.size(),
                "Organizations not found in the domain: " + selected.stream().filter(id -> !valid.contains(id)).toList());
    }

    private void requirePositions(Collection<String> positionIds, String domainId) {
        Set<String> selected = cleanIds(positionIds);
        if (selected.isEmpty()) return;
        long valid = positionDao.getByIds(selected).stream()
                .filter(position -> Objects.equals(domainId, position.getDomainId())).count();
        SystemUtils.assertTrue(valid == selected.size(), "Position not found in the domain among position IDs " + selected);
    }

    private SysUser requireUser(String userId, String domainId) {
        SysUser user = userDao.getById(userId);
        domainMemberships.require(userId, domainId);
        return user;
    }

    private SysOrgUnit requireOrg(String orgId, String domainId) {
        SystemUtils.assertParamNotEmpty(orgId, "orgId");
        SysOrgUnit unit = unitDao.getById(orgId);
        SystemUtils.assertTrue(unit != null && Objects.equals(domainId, unit.getDomainId()),
                "Organization not found in the domain: " + orgId);
        return unit;
    }

    private SysOrgPosition requirePosition(String positionId, String domainId) {
        SystemUtils.assertParamNotEmpty(positionId, "positionId");
        SysOrgPosition position = positionDao.getById(positionId);
        SystemUtils.assertTrue(position != null && Objects.equals(domainId, position.getDomainId()),
                "Organization position not found in the domain: " + positionId);
        return position;
    }

    private void requireDomain(String domainId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
    }

    private List<SysOrgUnit> units(String domainId) {
        return unitDao.queryList(CSysOrgUnit.builder().domainIdEqual(domainId).build());
    }

    private OrgGraph graph(String domainId) {
        List<SysOrgUnit> units = units(domainId);
        Map<String, SysOrgUnit> byId = units.stream().collect(Collectors.toMap(SysOrgUnit::getId, value -> value));
        Map<String, List<String>> childIds = new HashMap<>();
        for (SysOrgUnit unit : units) {
            childIds.computeIfAbsent(unit.getParentId(), ignored -> new ArrayList<>()).add(unit.getId());
            Set<String> path = new HashSet<>();
            String current = unit.getId();
            while (!SystemUtils.ROOT_PARENT_ID.equals(current)) {
                if (!path.add(current)) throw new ServiceException("The organization tree contains a circular relationship!");
                SysOrgUnit currentUnit = byId.get(current);
                if (currentUnit == null) throw new ServiceException("The organization tree references a non-existent node: " + current);
                current = currentUnit.getParentId();
            }
        }
        return new OrgGraph(byId, childIds);
    }

    private Set<String> relativeIds(Collection<String> roots, OrganizationScope scope, OrgGraph graph) {
        return switch (scope) {
            case SELF_ORGANIZATION -> Set.copyOf(roots);
            case SELF_SUBTREE -> descendants(roots, graph);
            case SELF_DESCENDANTS -> {
                Set<String> result = new LinkedHashSet<>();
                for (String root : roots) {
                    var below = descendants(List.of(root), graph);
                    below.remove(root);
                    result.addAll(below);
                }
                yield result;
            }
        };
    }

    private List<String> codes(Collection<String> roots, OrganizationScope scope, OrgGraph graph) {
        return relativeIds(roots, scope, graph).stream().map(graph.byId()::get).map(SysOrgUnit::getCode)
                .sorted().toList();
    }

    @Override
    public List<String> codesFromRoots(Collection<String> roots, OrganizationScope scope, String domainId) {
        return codes(roots, scope, graph(domainId));
    }

    @Override
    public Map<String, Map<OrganizationScope, List<String>>> memberCodes(
            Collection<String> userIds, Set<OrganizationScope> scopes, String domainId) {
        var graph = graph(domainId);
        Map<String, Set<String>> memberships = new LinkedHashMap<>();
        membershipDao.queryList(CSysOrgMembership.builder().domainIdEqual(domainId).userIds(userIds).build())
                .forEach(m -> memberships.computeIfAbsent(m.getUserId(), ignored -> new LinkedHashSet<>()).add(m.getOrgId()));
        Map<String, Map<OrganizationScope, List<String>>> result = new LinkedHashMap<>();
        for (String id : userIds) {
            var roots = memberships.getOrDefault(id, Set.of());
            var values = new EnumMap<OrganizationScope, List<String>>(OrganizationScope.class);
            for (var scope : scopes) values.put(scope, codes(roots, scope, graph));
            result.put(id, values);
        }
        return result;
    }

    @Override
    public MemberFacts memberFacts(String userId, String domainId) {
        var rootIds = membershipDao.queryList(CSysOrgMembership.builder().domainIdEqual(domainId).userIdEqual(userId).build())
                .stream().map(SysOrgMembership::getOrgId).collect(Collectors.toSet());
        if (rootIds.isEmpty()) return new MemberFacts(List.of(), List.of());
        var orgs = unitDao.getByIds(rootIds).stream().filter(o -> domainId.equals(o.getDomainId()))
                .map(o -> new UnitFact(o.getId(), o.getCode(), o.getName())).sorted(java.util.Comparator.comparing(UnitFact::id)).toList();
        var postIds = assignmentDao.queryList(CSysOrgPositionAssignment.builder().domainIdEqual(domainId).userIdEqual(userId).build())
                .stream().map(SysOrgPositionAssignment::getPositionId).collect(Collectors.toSet());
        var positions = positionDao.getByIds(postIds).stream().filter(p -> domainId.equals(p.getDomainId()) && rootIds.contains(p.getOrgId()))
                .map(p -> new PositionFact(p.getId(), p.getName(), p.getOrgId())).sorted(java.util.Comparator.comparing(PositionFact::id)).toList();
        return new MemberFacts(orgs, positions);
    }

    private Set<String> ancestors(Collection<String> orgIds, OrgGraph graph) {
        Set<String> result = new LinkedHashSet<>();
        for (String orgId : orgIds) {
            String current = orgId;
            while (!SystemUtils.ROOT_PARENT_ID.equals(current)) {
                SysOrgUnit unit = graph.byId().get(current);
                if (unit == null) throw new ServiceException("The organization tree references a non-existent node: " + current);
                result.add(current);
                current = unit.getParentId();
            }
        }
        return result;
    }

    private List<String> path(String orgId, OrgGraph graph) {
        List<String> path = new ArrayList<>();
        for (String current : ancestors(List.of(orgId), graph)) path.addFirst(graph.byId().get(current).getName());
        return List.copyOf(path);
    }

    private Set<String> descendants(Collection<String> rootIds, OrgGraph graph) {
        Set<String> result = new LinkedHashSet<>();
        ArrayDeque<String> queue = new ArrayDeque<>(rootIds);
        while (!queue.isEmpty()) {
            String current = queue.removeFirst();
            if (!graph.byId().containsKey(current)) throw new ServiceException("The organization tree references a non-existent node: " + current);
            if (!result.add(current)) continue;
            queue.addAll(graph.childIds().getOrDefault(current, List.of()));
        }
        return result;
    }

    private Set<String> cleanIds(Collection<String> ids) {
        if (ids == null || ids.isEmpty()) return new LinkedHashSet<>();
        return ids.stream().filter(id -> id != null && !id.isBlank())
                .collect(Collectors.toCollection(LinkedHashSet::new));
    }

    private record OrgGraph(Map<String, SysOrgUnit> byId, Map<String, List<String>> childIds) {}

    /**
     * The organization of a grant recipient, and the people it reaches by the organization through which it reaches
     * them: their own membership organization, which for a position is the position's organization.
     */
    private record Reach(String orgId, Map<String, Set<String>> usersByContext) {}
}
