package io.ontomato.dataengine.service.sys.bean;

import io.ontomato.dataengine.dao.sys.SysUser;

public final class UserDetailFactory {
    private UserDetailFactory() {}

    public static UserDetail from(SysUser user) {
        UserDetail detail = new UserDetail();
        detail.setId(user.getId());
        detail.setLoginCode(user.getLoginCode());
        detail.setUserName(user.getUserName());
        detail.setEnable(user.getEnable() == 1);
        return detail;
    }
}
