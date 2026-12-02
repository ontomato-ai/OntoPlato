package io.ontomato.dataengine.dao.sys;

import java.util.Collection;
import java.util.Date;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CSysRole implements Condition {

    private String id;

    private Collection<String> ids;

    private String idEqual;

    private String roleName;

    private Collection<String> roleNames;

    private String roleNameEqual;

    private Integer roleType;

    private Collection<Integer> roleTypes;

    private Integer startRoleType;

    private Integer endRoleType;

    private String roleDesc;

    private Collection<String> roleDescs;

    private String roleDescEqual;

    private Date createTime;

    private Collection<Date> createTimes;

    private Date startCreateTime;

    private Date endCreateTime;

    private Date modifyTime;

    private Collection<Date> modifyTimes;

    private Date startModifyTime;

    private Date endModifyTime;
    
    private String domainId;

    private Collection<String> domainIds;

    private String domainIdEqual;


}
