package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.OntologyNeighborFacts;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantRecipient;
import io.ontomato.dataengine.service.sys.OrganizationSvc.NamedGrantRecipient;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import org.springframework.stereotype.Component;

@Component
public class MemberOrganizationDirectory {
    public record Unit(String id, String name, String code, String parentId) {}

    public record Position(String id, String name, String orgId) {}

    public record Membership(String userId, String orgId) {}

    public record PositionAssignment(String userId, String positionId) {}

    public record Grant(String id, String grantType, String sourceId, List<String> roleIds) {}

    public record Snapshot(List<Unit> units, List<Position> positions, List<Membership> memberships,
        List<PositionAssignment> positionAssignments, List<Grant> grants) {}

    public record Counts(long units, long positions, long grants) {}

    public record UnitInstance(String id, String name, String code) {}

    public record PositionInstance(String id, String name, String orgName) {}

    public record GrantInstance(String id, String grantType, String sourceId, String sourceName) {}

    public enum MemberRelation { UNIT_MEMBERSHIP, POSITION_ASSIGNMENT }

    public record GrantNeighbors(List<OntologyNeighborFacts.Link> links, List<GrantInstance> grants,
        List<OntologyNeighborFacts.Name> toNames) {}

    private final OrganizationSvc organization;

    public MemberOrganizationDirectory(OrganizationSvc organization) {
        this.organization = organization;
    }

    public Counts countInDomain(String domainId) {
        return organization.countGraphRecords(domainId);
    }

    public List<UnitInstance> unitInstances(String domainId) {
        return organization.unitInstances(domainId);
    }

    public List<PositionInstance> positionInstances(String domainId) {
        return organization.positionInstances(domainId);
    }

    public List<GrantInstance> grantInstances(String domainId) {
        return organization.namedGrantRecipients(domainId).stream().map(NamedGrantRecipient::instance).toList();
    }

    public List<GrantInstance> grantCenter(String domainId, String id) {
        return organization.namedGrantRecipient(domainId, id).stream().map(NamedGrantRecipient::instance).toList();
    }

    public GrantNeighbors grantRecipientLinks(String domainId, String centerId, boolean outgoing, boolean position) {
        return organization.grantRecipientLinks(domainId, centerId, outgoing, position);
    }

    public GrantNeighbors grantRoleLinks(String domainId, String centerId, boolean outgoing) {
        return organization.grantRoleLinks(domainId, centerId, outgoing);
    }

    public Set<String> linkedGrantRoleIds(String domainId, String grantId) {
        return organization.linkedGrantRoleIds(domainId, grantId);
    }

    public List<UnitInstance> unitCenter(String domainId, String id) {
        return organization.unitCenter(domainId, id);
    }

    public List<PositionInstance> positionCenter(String domainId, String id) {
        return organization.positionCenter(domainId, id);
    }

    public OntologyNeighborFacts unitChildLinks(String domainId, String centerId, boolean outgoing, boolean incoming) {
        return organization.unitChildLinks(domainId, centerId, outgoing, incoming);
    }

    public OntologyNeighborFacts unitPositionLinks(String domainId, String centerId, boolean outgoing) {
        return organization.unitPositionLinks(domainId, centerId, outgoing);
    }

    public OntologyNeighborFacts memberLinks(String domainId, MemberRelation relation, String centerId, boolean outgoing) {
        return organization.memberLinks(domainId, relation, centerId, outgoing);
    }

    public Set<String> linkedMemberIds(String domainId, MemberRelation relation, String targetId) {
        return organization.linkedMemberIds(domainId, relation, targetId);
    }

    public Snapshot snapshot(String domainId) {
        var snapshot = organization.getSnapshot(domainId);
        var units = snapshot.units().stream().map(unit -> {
            String parentId = unit.getParentId();
            return new Unit(unit.getId(), unit.getName(), unit.getCode(),
                parentId == null || parentId.isBlank() ? SystemUtils.ROOT_PARENT_ID : parentId.trim());
        }).toList();
        var positions = snapshot.positions().stream().map(p -> new Position(p.getId(), p.getName(), p.getOrgId())).toList();
        var memberships = snapshot.memberships().stream().map(m -> new Membership(m.getUserId(), m.getOrgId())).toList();
        var assignments = snapshot.assignments().stream().map(a -> new PositionAssignment(a.getUserId(), a.getPositionId())).toList();
        var grants = new LinkedHashMap<GrantRecipient, LinkedHashSet<String>>();
        for (var role : snapshot.roleGrants()) {
            var recipient = new GrantRecipient(role.getGrantType(), role.getSourceId());
            grants.computeIfAbsent(recipient, key -> new LinkedHashSet<>()).add(role.getRoleId());
        }
        for (var scope : snapshot.grantScopes()) {
            var recipient = new GrantRecipient(scope.getGrantType(), scope.getSourceId());
            grants.computeIfAbsent(recipient, key -> new LinkedHashSet<>());
        }
        return new Snapshot(units, positions, memberships, assignments, grants.entrySet().stream().map(entry -> {
            var recipient = entry.getKey();
            return new Grant(recipient.id(), recipient.grantType(), recipient.sourceId(), List.copyOf(entry.getValue()));
        }).toList());
    }
}
