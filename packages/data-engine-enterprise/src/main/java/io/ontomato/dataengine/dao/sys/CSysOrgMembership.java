package io.ontomato.dataengine.dao.sys;

import java.util.Collection;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.Builder;
import lombok.Data;

@Data
@Builder
public class CSysOrgMembership implements Condition {

    private String domainIdEqual;

    private Collection<String> userIds;

    private String userIdEqual;

    private Collection<String> orgIds;

    private String orgIdEqual;
}
