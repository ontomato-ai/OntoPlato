package io.ontomato.dataengine.dao.sys;

import java.util.Date;
import io.ontomato.dataengine.service.OrganizationScope;

import io.ontomato.dataengine.core.bean.Entity;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * One item of the organization data an organization grant shares with its recipient: the recipient also sees the
 * rows that the people in this scope obtain from organization role grants. The recipient uses the same
 * grantType/sourceId pair as {@link SysOrgRoleGrant}.
 *
 * <p>A relative scope names no organization: each recipient resolves it at its own base organizations, the
 * organizations through which the grant reaches that person (each covered membership organization for an
 * organization or subtree recipient, the position's organization for a position recipient).
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_org_grant_scope", description = "Organization data shared by an organization grant")
public class SysOrgGrantScope implements Entity {

    /** Scope: one member of an organization, in the context of that organization only. */
    public static final String MEMBER = "member";
    /** Relative scope: the descendants of each base organization, without the base itself. */
    public static final String SELF_DESCENDANTS = OrganizationScope.SELF_DESCENDANTS.key();
    /** Relative scope: each base organization and its descendants. */
    public static final String SELF_SUBTREE = OrganizationScope.SELF_SUBTREE.key();
    /** Relative scope: each base organization, without its descendants. */
    public static final String SELF_ORGANIZATION = OrganizationScope.SELF_ORGANIZATION.key();

    /**
     * The grant every organization tree starts with: the members of the root and its descendants each see the
     * organization-granted rows of the descendants of their own organizations. It is an ordinary grant, without
     * roles, that administrators edit or delete like any other.
     */
    public static SysOrgGrantScope preset(String domainId, String rootId) {
        return SysOrgGrantScope.builder().domainId(domainId).grantType(SysOrgRoleGrant.SUBTREE).sourceId(rootId)
                .scopeType(SELF_DESCENDANTS).build();
    }

    @Schema(description = "ID")
    private String id;

    @Schema(description = "Domain ID")
    private String domainId;

    @Schema(description = "Recipient type: organization, subtree or position")
    private String grantType;

    @Schema(description = "Recipient organization or position ID")
    private String sourceId;

    @Schema(description = "Scope type: organization, subtree, position, member, or the relative self_descendants, "
            + "self_subtree or self_organization")
    private String scopeType;

    @Schema(description = "Scope organization ID, or position ID for a position scope; empty for a relative scope")
    private String targetId;

    @Schema(description = "Member user ID of a member scope")
    private String userId;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Updated at")
    private Date modifyTime;
}
