package io.ontomato.dataengine.dao.sys;

import java.util.Collection;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.Builder;
import lombok.Data;

@Data
@Builder
public class CSysOrgGrantScope implements Condition {

    private String domainIdEqual;

    private String grantTypeEqual;

    private Collection<String> sourceIds;

    private String sourceIdEqual;

    private String targetIdEqual;

    private Collection<String> userIds;
}
