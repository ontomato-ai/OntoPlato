package io.ontomato.dataengine.service.sys;

import java.util.List;

import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.bean.SysPostInfo;

public interface PostSvc {

    /**
     * Get position details by ID
     * 
     * @param id
     * @return
     */
    SysPostInfo getPostById(String id, String domainId);

    /**
     * Query position information
     * 
     * @param pageNum
     * @param pageSize
     * @param postName
     * @return
     */
    Page<SysPostInfo> getPostPage(Integer pageNum, Integer pageSize, String postName, String domainId);

    /**
     * Save or update a position
     * 
     * @param post
     * @return
     */
    String saveOrUpdate(SysPost post);

    default boolean isKnownPolicyType(Integer type) {
        return type != null && switch (type) {
            case PolicyTypes.MANAGEMENT, PolicyTypes.BUSINESS_DATA, PolicyTypes.OBJECT -> true;
            default -> false;
        };
    }

    /** Restores the complete mapped policy set, ordered parent before child, inside the caller's transaction. */
    void restorePolicies(String domainId, List<SysPost> policies);

    /**
     * 
     * @param id
     */
    void deleteById(String id, String domainId);


}
