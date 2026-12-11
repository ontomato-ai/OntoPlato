package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;

import io.ontomato.dataengine.service.authorization.ManagementEndpoint;


import com.alibaba.fastjson2.JSONObject;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.controller.bean.IdVo;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.bean.PageCdt;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.bean.SysPostInfo;
import io.ontomato.dataengine.util.SystemUtils;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;

@Tag(name = "Position management")
@RestController
@RequestMapping("/post")
@RequiredArgsConstructor
public class PostController {
    /** Position ID and permission item IDs */
    final PostSvc postSvc;

    /**
     * Paged query of positions
     */
    @Operation(summary = "Query position information by ID")
    @ManagementEndpoint(AuthorizationPolicies.READ)
    @PostMapping("/getPostById")
    public R<SysPostInfo> getPostById(HttpServletRequest request, HttpServletResponse response, @RequestBody IdVo cdt) {
    	User user = SystemUtils.getCurUser();
        SysPostInfo post = postSvc.getPostById(cdt.getId(), user.getDomainId());
        return R.ok(post);
    }

    /**
     * Paged query of positions
     */
    @Operation(summary = "Paged query of position information")
    @ManagementEndpoint(AuthorizationPolicies.READ)
    @PostMapping("/getPostInfoPage")
    public R<Page<SysPostInfo>> getPostInfoPage(HttpServletRequest request, HttpServletResponse response,
            @RequestBody PageCdt<String> cdt) {
    	User user = SystemUtils.getCurUser();
        Page<SysPostInfo> rs = postSvc.getPostPage(cdt.getPageNum(), cdt.getPageSize(), cdt.getCdt(), user.getDomainId());
        return R.ok(rs);
    }

    @Operation(summary = "Save or update position information")
    @ManagementEndpoint(AuthorizationPolicies.CHANGE)
    @PostMapping("/saveOrUpdate")
    public R<String> saveOrUpdate(HttpServletRequest request, HttpServletResponse response, @RequestBody SysPost post) {
    	User user = SystemUtils.getCurUser();
    	post.setDomainId(user.getDomainId());
        String id = postSvc.saveOrUpdate(post, request.getHeader(ControllerConst.LANG_HEADER_KEY));
        return R.ok(id);
    }

    @Operation(summary = "Delete position information by ID")
    @ManagementEndpoint(AuthorizationPolicies.CHANGE)
    @PostMapping("/deleteById")
    public R<Boolean> deleteById(HttpServletRequest request, HttpServletResponse response, @RequestBody IdVo postId) {
    	User user = SystemUtils.getCurUser();
        postSvc.deleteById(postId.getId(), user.getDomainId());
        return R.ok(true);
    }

    @ExceptionHandler(OwnerRefusal.class)
    public JSONObject handleOwnerRefusal(OwnerRefusal refusal) {
        JSONObject ret = new JSONObject();
        refusal.writeTo(ret);
        return ret;
    }
}
