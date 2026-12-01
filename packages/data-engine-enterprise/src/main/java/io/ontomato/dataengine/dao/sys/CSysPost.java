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
public class CSysPost implements Condition {

    private String id;

    private Collection<String> ids;

    private String idEqual;

    private String postName;

    private Collection<String> postNames;

    private String postNameEqual;

    private Integer postType;

    private Collection<Integer> postTypes;

    private Integer startPostType;

    private Integer endPostType;

    private String postDesc;

    private Collection<String> postDescs;

    private String postDescEqual;

    private String parentId;

    private Collection<String> parentIds;

    private String parentIdEqual;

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
