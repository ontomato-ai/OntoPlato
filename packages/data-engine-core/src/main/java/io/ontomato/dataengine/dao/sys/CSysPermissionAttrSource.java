package io.ontomato.dataengine.dao.sys;

import java.util.Collection;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.Builder;
import lombok.Data;

@Data
@Builder
public class CSysPermissionAttrSource implements Condition {

    private String domainIdEqual;

    private String attrNameEqual;

    private Collection<String> attrNames;
}
