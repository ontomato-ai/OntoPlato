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
public class CSysDataPermission implements Condition {

    private String id;

    private Collection<String> ids;

    private String idEqual;

    private String postId;

    private Collection<String> postIds;

    private String postIdEqual;

    private Integer dataType;

    private Collection<Integer> dataTypes;

    private Integer startDataType;

    private Integer endDataType;

    private String className;

    private Collection<String> classNames;

    private String classNameEqual;

    private String permission;

    private Collection<String> permissions;

    private String permissionEqual;

    private Date createTime;

    private Collection<Date> createTimes;

    private Date startCreateTime;

    private Date endCreateTime;

    private Date modifyTime;

    private Collection<Date> modifyTimes;

    private Date startModifyTime;

    private Date endModifyTime;


}
