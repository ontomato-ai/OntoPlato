package io.ontomato.dataengine.dao.sys;

import java.util.Collection;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.Builder;
import lombok.Data;

@Data
@Builder
public class CSysOrgRoleGrant implements Condition {

    private String domainIdEqual;

    private String grantTypeEqual;

    private Collection<String> grantTypes;

    private Collection<String> sourceIds;

    private String sourceIdEqual;

    private String roleIdEqual;

    private Collection<String> roleIds;
}
