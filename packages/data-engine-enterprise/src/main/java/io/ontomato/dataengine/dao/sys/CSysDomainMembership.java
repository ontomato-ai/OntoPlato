package io.ontomato.dataengine.dao.sys;

import java.util.Collection;
import io.ontomato.dataengine.core.bean.Condition;
import lombok.Builder;
import lombok.Data;

@Data
@Builder
public class CSysDomainMembership implements Condition {
    private String domainIdEqual;
    private String userIdEqual;
    private Collection<String> userIds;
    private String apiKeyHashEqual;
    private String internalApiKeyHashEqual;
    private Integer isAdmin;
}
