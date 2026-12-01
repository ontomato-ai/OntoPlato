package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.OntologyNeighborFacts;
import io.ontomato.dataengine.service.OrganizationDirectory;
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
public class MemberOrganizationDirectory implements OrganizationDirectory {
    private final OrganizationSvc organization;

    public MemberOrganizationDirectory(OrganizationSvc organization) {
        this.organization = organization;
    }

    @Override
    public Counts countInDomain(String domainId) {
        return organization.countGraphRecords(domainId);
    }

    @Override
    public List<UnitInstance> unitInstances(String domainId) {
        return organization.unitInstances(domainId);
    }

    @Override
    public List<PositionInstance> positionInstances(String domainId) {
        return organization.positionInstances(domainId);
    }

    @Override
    public List<GrantInstance> grantInstances(String domainId) {
        return organization.namedGrantRecipients(domainId).stream().map(NamedGrantRecipient::instance).toList();
    }

    @Override
    public List<GrantInstance> grantCenter(String domainId, String id) {
        return organization.namedGrantRecipient(domainId, id).stream().map(NamedGrantRecipient::instance).toList();
    }

    @Override
    public GrantNeighbors grantRecipientLinks(String domainId, String centerId, boolean outgoing, boolean position) {
        return organization.grantRecipientLinks(domainId, centerId, outgoing, position);
    }

    @Override
    public GrantNeighbors grantRoleLinks(String domainId, String centerId, boolean outgoing) {
        return organization.grantRoleLinks(domainId, centerId, outgoing);
    }

    @Override
    public Set<String> linkedGrantRoleIds(String domainId, String grantId) {
        return organization.linkedGrantRoleIds(domainId, grantId);
    }

    @Override
    public List<UnitInstance> unitCenter(String domainId, String id) {
        return organization.unitCenter(domainId, id);
    }

    @Override
    public List<PositionInstance> positionCenter(String domainId, String id) {
        return organization.positionCenter(domainId, id);
    }

    @Override
    public OntologyNeighborFacts unitChildLinks(String domainId, String centerId, boolean outgoing, boolean incoming) {
        return organization.unitChildLinks(domainId, centerId, outgoing, incoming);
    }

    @Override
    public OntologyNeighborFacts unitPositionLinks(String domainId, String centerId, boolean outgoing) {
        return organization.unitPositionLinks(domainId, centerId, outgoing);
    }

    @Override
    public OntologyNeighborFacts memberLinks(String domainId, MemberRelation relation, String centerId, boolean outgoing) {
        return organization.memberLinks(domainId, relation, centerId, outgoing);
    }

    @Override
    public Set<String> linkedMemberIds(String domainId, MemberRelation relation, String targetId) {
        return organization.linkedMemberIds(domainId, relation, targetId);
    }

    @Override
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
