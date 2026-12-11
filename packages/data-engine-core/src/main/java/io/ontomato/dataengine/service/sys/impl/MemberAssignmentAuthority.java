package io.ontomato.dataengine.service.sys.impl;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.springframework.stereotype.Component;

import io.ontomato.dataengine.service.OrganizationScope;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;

/**
 * Decides whether this subject may assign work to that one.
 *
 * <p>Authority is organizational, so it is read from the organization model rather than from capability grants: the
 * assigner's grants give them roots (the units they are responsible for), those roots expand down the tree, and the
 * assignee's own unit must be inside that expansion. A leader of one department therefore cannot assign to another
 * department's member, even when that member holds exactly the role the step needs.</p>
 *
 * <p>Two degenerate cases are answered explicitly rather than by accident. A domain with no units has no organization
 * model, so the constraint does not apply — refusing there would make an unconfigured domain unusable. A domain that
 * does have units refuses an assigner with no organizational grant, because in a configured model "no scope" means
 * "nothing", not "everything".</p>
 */
@Component
public class MemberAssignmentAuthority {
    /** `reason` is written to the refusal so an operator learns which rule stopped the assignment, not just that it did. */
    public record Decision(boolean allowed, String reason) {
        public static final Decision ALLOW = new Decision(true, null);

        public static Decision deny(String reason) {
            return new Decision(false, reason);
        }
    }


    private final OrganizationSvc organizations;

    public MemberAssignmentAuthority(OrganizationSvc organizations) {
        this.organizations = organizations;
    }

    public Decision canAssign(String domainId, String from, String to) {
        if (from == null || from.isBlank() || to == null || to.isBlank())
            return Decision.deny("both the assigner and the assignee are required");
        // Assigning to yourself is not an organizational act; it needs no scope.
        if (from.equals(to)) return Decision.ALLOW;

        var snapshot = organizations.getSnapshot(domainId);
        if (snapshot == null || snapshot.units() == null || snapshot.units().isEmpty())
            return Decision.ALLOW;

        var authorization = organizations.getUserAuthorization(from, domainId);
        var roots = new LinkedHashSet<String>();
        if (authorization != null && authorization.grantRootsByRole() != null)
            authorization.grantRootsByRole().values().forEach(roots::addAll);
        if (roots.isEmpty())
            return Decision.deny(GovernanceRefusals.currentCopy().get("org.assign.error.assignerNoGrant"));

        // The subtree, not the unit alone: a leader assigns within their department and everything under it.
        var covered = new LinkedHashSet<>(
                organizations.codesFromRoots(roots, OrganizationScope.SELF_SUBTREE, domainId));
        var targets = organizations.memberCodes(Set.of(to), Set.of(OrganizationScope.SELF_ORGANIZATION), domainId);
        var codes = targets == null
                ? List.<String>of()
                : targets.getOrDefault(to, Map.of()).getOrDefault(OrganizationScope.SELF_ORGANIZATION, List.of());
        if (codes.isEmpty())
            return Decision.deny(GovernanceRefusals.currentCopy().get("org.assign.error.assigneeNoOrg"));
        for (var code : codes) {
            if (covered.contains(code)) return Decision.ALLOW;
        }
        return Decision.deny(GovernanceRefusals.currentCopy().get("org.assign.error.assigneeOutsideScope"));
    }
}
