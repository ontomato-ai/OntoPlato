package io.ontomato.dataengine.dao.sys;

import java.util.Collection;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.Builder;
import lombok.Data;

@Data
@Builder
public class CSysOrgPositionAssignment implements Condition {

    private String domainIdEqual;

    private Collection<String> positionIds;

    private String positionIdEqual;

    private Collection<String> userIds;

    private String userIdEqual;
}
