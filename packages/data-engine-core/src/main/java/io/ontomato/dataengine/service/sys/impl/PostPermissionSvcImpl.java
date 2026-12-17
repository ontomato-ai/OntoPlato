package io.ontomato.dataengine.service.sys.impl;

import java.util.List;
import java.util.Objects;

import org.springframework.context.annotation.DependsOn;
import org.springframework.stereotype.Service;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import io.ontomato.dataengine.dao.sys.CSysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.RequiredArgsConstructor;

@Service
@DependsOn("jdbcInitDb")
@RequiredArgsConstructor
public class PostPermissionSvcImpl implements PostPermissionSvc {
    final SysPostDao postDao;
    final SysDataPermissionDao dataPermissionDao;
    final ParameterizedRowPermissionSvc parameterizedRowPermissionSvc;

    @Override
    public List<SysDataPermission> getAllDataPermissionByPostId(String postId, String domainId) {
        SysPost policy = requireDataPolicy(postId, domainId);
        if (PolicyTypes.isFullData(policy.getPostType(), policy.getFullData())) {
            return List.of();
        }

        return dataPermissionDao.queryList(CSysDataPermission.builder().postIdEqual(postId).build());
    }

    @Override
    public String saveOrUpdateDataPermission(SysDataPermission dataPermission, String domainId) {
        validateDataPermission(dataPermission, domainId, true);
        List<SysDataPermission> existingList = sameRule(dataPermission);

        SysDataPermission current = existingList.stream()
                .filter(existing -> Objects.equals(existing.getId(), dataPermission.getId()))
                .findFirst()
                .orElse(existingList.isEmpty() ? null : existingList.get(0));
        if (current != null) {
            dataPermission.setId(current.getId());
        } else {
            dataPermission.setId(null);
        }

        String savedId = dataPermissionDao.saveOrUpdate(dataPermission);
        List<String> duplicateIds = existingList.stream()
                .map(SysDataPermission::getId)
                .filter(existingId -> !Objects.equals(existingId, dataPermission.getId()))
                .toList();
        if (!duplicateIds.isEmpty()) {
            dataPermissionDao.deleteByIds(duplicateIds);
        }
        return savedId;
    }

    @Override
    public void deleteDataPermissionByPost(String postId, String domainId) {
        if (SystemUtils.isEmpty(postId)) { return; }
        SysPost post = postDao.getById(postId);
        if (post != null && !post.getDomainId().equals(domainId)) {
        	post = null;
        }
        if (post == null) throw GovernanceRefusals.policyNotFound();

        dataPermissionDao.deleteByCdt(CSysDataPermission.builder().postIdEqual(postId).build());
    }

    @Override
    public void deleteDataPermissionById(String dataPermissionId, String domainId) {
        if (SystemUtils.isEmpty(dataPermissionId)) { return; }
        SysDataPermission dataPermission = dataPermissionDao.getById(dataPermissionId);
        if (dataPermission != null) {
            requireEditableDataPolicy(dataPermission.getPostId(), domainId);
            dataPermissionDao.deleteById(dataPermissionId);
        }
    }

    @Override
    public String restoreDataPermission(SysDataPermission dataPermission, String domainId) {
        SystemUtils.assertParamNotEmpty(dataPermission.getId(), "id");
        validateDataPermission(dataPermission, domainId, false);
        SystemUtils.assertTrue(sameRule(dataPermission).isEmpty(), "Duplicate post_id/class_name/data_type for rule "
                + dataPermission.getId() + ": " + dataPermission.getPostId() + "/" + dataPermission.getClassName()
                + "/" + dataPermission.getDataType());
        SystemUtils.assertTrue(dataPermissionDao.getById(dataPermission.getId()) == null,
                "Data permission id already exists: " + dataPermission.getId());
        return dataPermissionDao.insertStoredRow(dataPermission);
    }

    private void validateDataPermission(SysDataPermission dataPermission, String domainId, boolean rejectFullData) {
        SystemUtils.assertParamNotEmpty(dataPermission, "dataPermission");
        SystemUtils.assertParamNotEmpty(dataPermission.getClassName(), "class_name");
        SystemUtils.assertParamNotEmpty(dataPermission.getDataType(), "data_type");
        SystemUtils.assertParamNotEmpty(dataPermission.getPermission(), "permission");
        SystemUtils.assertParamNotEmpty(dataPermission.getPostId(), "post_id");
        if (rejectFullData) {
            requireEditableDataPolicy(dataPermission.getPostId(), domainId);
        } else {
            requireDataPolicy(dataPermission.getPostId(), domainId);
        }
        if (Objects.equals(1, dataPermission.getDataType())) {
            parameterizedRowPermissionSvc.validate(dataPermission.getClassName(), dataPermission.getPermission(), domainId);
        } else {
            // The reader resolves every stored data_type other than 1 as a field permission.
            FieldPermission.validate(dataPermission.getClassName(), dataPermission.getPermission());
        }
    }

    private List<SysDataPermission> sameRule(SysDataPermission dataPermission) {
        return dataPermissionDao.queryList(CSysDataPermission.builder()
                .postIdEqual(dataPermission.getPostId()).classNameEqual(dataPermission.getClassName())
                .dataType(dataPermission.getDataType()).build());
    }

    private SysPost requireDataPolicy(String policyId, String domainId) {
        SysPost policy = postDao.getById(policyId);
        if (policy == null || !domainId.equals(policy.getDomainId()))
            throw GovernanceRefusals.policyNotFound();
        if (!Objects.equals(PolicyTypes.BUSINESS_DATA, policy.getPostType()))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "post_id requires a business data policy: " + policyId);
        return policy;
    }

    private void requireEditableDataPolicy(String policyId, String domainId) {
        SysPost policy = requireDataPolicy(policyId, domainId);
        if (PolicyTypes.isFullData(policy.getPostType(), policy.getFullData())) {
            throw GovernanceRefusals.policyFullDataReadOnly();
        }
    }

}
