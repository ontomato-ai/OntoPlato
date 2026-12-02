package io.ontomato.dataengine.service.sys.bean;

import java.util.List;
import java.util.Map;

import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysUser;

import lombok.Data;
import lombok.EqualsAndHashCode;

@Data
@EqualsAndHashCode(callSuper = false)
public class UserInfo extends SysUser {

    String domainId;
    Integer isAdmin;

    /**
     * 
     */
    List<SysRole> roles;

    /** Permission parameters maintained by the admin: attribute name -> collection of strings. */
    Map<String, List<String>> permissionAttributes;

    /** Whether this member holds an API Key in the listed domain; revocation stores an empty hash. */
    boolean hasApiKey;

}
