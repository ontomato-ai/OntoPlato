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
public class CSysRolePostRlt implements Condition {

    private String id;

    private Collection<String> ids;

    private String idEqual;

    private String roleId;

    private Collection<String> roleIds;

    private String roleIdEqual;

    private String postId;

    private Collection<String> postIds;

    private String postIdEqual;

    private Integer postType;

    private Collection<Integer> postTypes;

    private Integer startPostType;

    private Integer endPostType;

    private Date createTime;

    private Collection<Date> createTimes;

    private Date startCreateTime;

    private Date endCreateTime;

    private Date modifyTime;

    private Collection<Date> modifyTimes;

    private Date startModifyTime;

    private Date endModifyTime;


}
