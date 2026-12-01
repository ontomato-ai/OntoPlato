package io.ontomato.dataengine.dao.sys;

import java.util.Date;
import io.ontomato.dataengine.core.bean.Entity;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.Builder;
import lombok.NoArgsConstructor;
import lombok.AllArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_domain_membership", description = "Global user's domain access eligibility and credentials for this domain")
public class SysDomainMembership implements Entity {
    private String id;
    private String userId;
    private String domainId;
    /** Set only during domain creation, not modified by role or member forms. */
    private Integer isAdmin;
    /** The external Key (agents, MCP, skills) issued independently for each user in each domain; admins manage it. */
    private String apiKeyHash;
    /**
     * The internal Key the workbench server keeps for runs without an online login, such as scheduled tasks. Only the
     * member obtains it, with a login of this domain; admins never see or manage it. It authenticates like the external
     * Key and dies with the membership.
     */
    private String internalApiKeyHash;
    private Date createTime;
    private Date modifyTime;
}
