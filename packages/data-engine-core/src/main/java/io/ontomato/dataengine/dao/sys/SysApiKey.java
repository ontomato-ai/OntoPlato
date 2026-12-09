package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * One external API Key of a member in one domain. A member holds any number of them and manages them personally; a
 * domain admin can only revoke all of a member's keys or issue new ones in bulk. Only the hash is stored, so the
 * plaintext exists solely in the response that created it.
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_api_key", description = "A member's external API Keys in a domain")
public class SysApiKey implements Entity {
    private String id;
    private String userId;
    private String domainId;
    private String name;
    private String keyHash;
    private Date createTime;
    private Date lastUsedTime;
}
