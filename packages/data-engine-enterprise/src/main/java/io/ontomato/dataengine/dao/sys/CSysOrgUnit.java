package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.Builder;
import lombok.Data;

@Data
@Builder
public class CSysOrgUnit implements Condition {

    private String domainIdEqual;

    private String parentIdEqual;
}
