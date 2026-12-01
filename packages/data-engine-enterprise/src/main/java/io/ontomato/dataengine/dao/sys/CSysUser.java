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
public class CSysUser implements Condition {

    private String id;

    private Collection<String> ids;

    private String idEqual;

    private String loginCode;

    private Collection<String> loginCodes;

    private String loginCodeEqual;

    private String userName;

    private Collection<String> userNames;

    private String userNameEqual;

    private String mobileNumber;

    private Collection<String> mobileNumbers;

    private String mobileNumberEqual;

    private String email;

    private Collection<String> emails;

    private String emailEqual;

    private String loginPasswd;

    private Collection<String> loginPasswds;

    private String loginPasswdEqual;

    private String userOrigin;

    private Collection<String> userOrigins;

    private String userOriginEqual;

    private String imsAdress;

    private Collection<String> imsAdresss;

    private String imsAdressEqual;

    private String notes;

    private Collection<String> notess;

    private String notesEqual;

    private Integer active;

    private Collection<Integer> actives;

    private Integer startActive;

    private Integer endActive;

    private Integer enable;

    private Collection<Integer> enables;

    private Integer startEnable;

    private Integer endEnable;

    private Date createTime;

    private Collection<Date> createTimes;

    private Date startCreateTime;

    private Date endCreateTime;

    private Date modifyTime;

    private Collection<Date> modifyTimes;

    private Date startModifyTime;

    private Date endModifyTime;

}
