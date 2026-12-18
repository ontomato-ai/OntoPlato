package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;

import org.springframework.context.annotation.Lazy;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.bean.SysPostInfo;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.extern.slf4j.Slf4j;
import io.ontomato.dataengine.util.SaTokenSession;

@Slf4j
@Service
public class PostSvcImpl implements PostSvc {

    final SysPostDao postDao;
    final PostPermissionSvc permissionSvc;
    final SysRolePostRltDao rolePostDao;
    final DomainMemberPolicy domainMemberPolicy;

    public PostSvcImpl(
            SysPostDao postDao,
            @Lazy PostPermissionSvc permissionSvc,
            SysRolePostRltDao rolePostDao,
            DomainMemberPolicy domainMemberPolicy) {
        this.postDao = postDao;
        this.permissionSvc = permissionSvc;
        this.rolePostDao = rolePostDao;
        this.domainMemberPolicy = domainMemberPolicy;
    }

    @Override
    public SysPostInfo getPostById(String id, String domainId) {
        if (SystemUtils.isEmpty(id)) {
            return null;
        }
        SysPost post = postDao.getById(id);
        if (post == null || !post.getDomainId().equals(domainId)) {
            return null;
        }

        return fill(List.of(post)).get(0);
    }

    @Override
    public Page<SysPostInfo> getPostPage(Integer pageNum, Integer pageSize, String postName, String domainId) {
        List<SysPost> all = postDao.queryList(CSysPost.builder().domainIdEqual(domainId).build());
        Set<String> reservedPolicyIds = domainMemberPolicy.reservedPolicyIds(domainId);
        GovernancePanelCopy copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
        List<SysPost> matched = all.stream()
                .filter(post -> DomainMemberPolicy.matchesDisplayName(
                        reservedPolicyIds.contains(post.getId()), post.getPostName(), postName, copy))
                .sorted(Comparator.comparing(
                        post -> DomainMemberPolicy.displayName(reservedPolicyIds.contains(post.getId()), post.getPostName(), copy),
                        Comparator.nullsLast(String::compareToIgnoreCase)))
                .toList();
        int safePage = pageNum == null || pageNum < 1 ? 1 : pageNum;
        int safeSize = pageSize == null || pageSize < 1 ? 20 : pageSize;
        int from = Math.min((safePage - 1) * safeSize, matched.size());
        int to = Math.min(from + safeSize, matched.size());
        return new Page<>(safePage, safeSize, matched.size(), fill(matched.subList(from, to)));
    }

    @Override
    @org.springframework.transaction.annotation.Transactional
    public String saveOrUpdate(SysPost post) {
        return saveOrUpdate(post, null);
    }

    @Override
    @org.springframework.transaction.annotation.Transactional
    public String saveOrUpdate(SysPost post, String lang) {
        return persistPolicy(post, lang, false);
    }

    @Override
    public String createPresetPolicy(SysPost post) {
        return persistPolicy(post, null, true);
    }

    private String persistPolicy(SysPost post, String lang, boolean preset) {
        try {
            SystemUtils.assertParamNotEmpty(post, "SysPost");
            validatePolicyName(post);
            post.setPostName(post.getPostName().trim());

            String parentId = post.getParentId();
            if (parentId == null) {
                parentId = SystemUtils.ROOT_PARENT_ID;
                post.setParentId(parentId);
            }
            if (SystemUtils.isEmpty(post.getPostType())) {
                post.setPostType(PolicyTypes.MANAGEMENT);
            }
            if (!SystemUtils.ROOT_PARENT_ID.equals(parentId)) {
                SysPost parent = findDomainPost(post.getDomainId(), parentId);
                if (parent == null) throw GovernanceRefusals.policyParentNotFound();
                requireAcyclicParentChain(post, key -> key.equals(parent.getId()) ? parent
                        : findDomainPost(post.getDomainId(), key), new HashSet<>(), true);
            }
            boolean clearDataRules = false;
            if (!preset && !SystemUtils.isEmpty(post.getId())) {
                SysPost oldPost = postDao.getById(post.getId());
                if (oldPost != null && !oldPost.getDomainId().equals(post.getDomainId())) {
                    oldPost = null;
                }
                if (oldPost == null) throw GovernanceRefusals.policyNotFound();
                domainMemberPolicy.requirePolicyTypeOnEdit(oldPost, post.getPostType());
                domainMemberPolicy.requirePolicyNameOnEdit(oldPost, post.getPostName());
                if (post.getFullData() == null || !Objects.equals(PolicyTypes.BUSINESS_DATA, post.getPostType())) {
                    post.setFullData(oldPost.getFullData());
                }
                clearDataRules = PolicyTypes.isFullData(oldPost.getPostType(), oldPost.getFullData())
                        || PolicyTypes.isFullData(post.getPostType(), post.getFullData());
            }
            if (post.getFullData() == null || !preset && SystemUtils.isEmpty(post.getId())
                    && !Objects.equals(PolicyTypes.BUSINESS_DATA, post.getPostType())) {
                post.setFullData(0);
            }

            requireKnownPolicyType(post);
            if (Objects.equals(PolicyTypes.BUSINESS_DATA, post.getPostType())) {
                SystemUtils.assertTrue(post.getFullData() == 0 || PolicyTypes.isFullData(post.getPostType(), post.getFullData()),
                        "Full data must be 0 or 1.");
            }
            if (preset) {
                String baseName = post.getPostName();
                String candidate = baseName;
                for (int suffix = 2; hasNameConflict(post.getDomainId(), post.getPostType(), candidate, null, true); suffix++) {
                    candidate = baseName + " " + suffix;
                }
                post.setPostName(candidate);
                return postDao.insert(post);
            }

            if (hasNameConflict(post.getDomainId(), post.getPostType(), post.getPostName(), post.getId(), false)) {
                GovernancePanelCopy copy = lang != null && !lang.isBlank()
                        ? GovernancePanelCopy.of(lang)
                        : GovernanceRefusals.currentCopy();
                throw new OwnerFieldRefusal(
                        POLICY_NAME_EXISTS,
                        "/postName",
                        "already_exists",
                        copy.get("policy.error.nameExists"));
            }

            String id = postDao.saveOrUpdate(post);
            if (clearDataRules) permissionSvc.deleteDataPermissionByPost(id, post.getDomainId());
            return id;
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private boolean hasNameConflict(
            String domainId, Integer postType, String postName, String selfId, boolean alwaysInsert) {
        CSysPost cdt = CSysPost.builder()
                .domainIdEqual(domainId)
                .postType(postType)
                .postNameEqual(postName)
                .build();
        return postDao.queryList(cdt).stream()
                .anyMatch(p -> alwaysInsert || !Objects.equals(p.getId(), selfId));
    }

    @Override
    public void restorePolicies(String domainId, List<SysPost> policies, Map<String, String> packageIds) {
        Map<String, SysPost> byId = new HashMap<>();
        Map<TypedPolicyName, List<SysPost>> byTypedName = new LinkedHashMap<>();
        StoredConfigurationRows.forEach(policies, post -> {
            SystemUtils.assertTrue(domainId.equals(post.getDomainId()), "Invalid domain_id for policy " + post.getId());
            SystemUtils.assertParamNotEmpty(post.getId(), "id");
            validatePolicyName(post);
            requireKnownPolicyType(post);
            SystemUtils.assertTrue(byId.putIfAbsent(post.getId(), post) == null, "Duplicate policy id " + post.getId());
            byTypedName.computeIfAbsent(new TypedPolicyName(post.getPostType(), post.getPostName().trim()),
                    ignored -> new ArrayList<>()).add(post);
        });
        StoredConfigurationRows.forEach(policies, post -> {
            List<SysPost> duplicates = byTypedName.get(new TypedPolicyName(post.getPostType(), post.getPostName().trim()));
            if (duplicates != null && duplicates.size() > 1 && !duplicates.getFirst().getId().equals(post.getId())) {
                requireUniqueName(post, duplicates, packageIds);
            }
        });
        Set<String> checked = new HashSet<>();
        StoredConfigurationRows.forEach(policies, post -> {
            String parent = parentId(post);
            SystemUtils.assertTrue(SystemUtils.ROOT_PARENT_ID.equals(parent) || byId.containsKey(parent),
                    "Invalid parent_id " + parent + " for policy " + post.getId() + ". Change parent_id to a policy in the snapshot.");
            requireAcyclicParentChain(post, byId::get, checked, false);
        });
        StoredConfigurationRows.forEach(policies, post -> {
            SysPost current = postDao.getById(post.getId());
            SystemUtils.assertTrue(current == null || domainId.equals(current.getDomainId()),
                    "Policy id belongs to another domain: " + post.getId());
            if (current == null) postDao.insertStoredRow(post);
            else postDao.updateStoredRow(post);
        });
    }

    private record TypedPolicyName(Integer postType, String name) {}

    private static String parentId(SysPost post) {
        return SystemUtils.isEmpty(post.getParentId()) ? SystemUtils.ROOT_PARENT_ID : post.getParentId();
    }

    private static void validatePolicyName(SysPost post) {
        String name = post.getPostName();
        SystemUtils.assertParamNotEmpty(name == null ? null : name.trim(), "PostName");
    }

    private SysPost findDomainPost(String domainId, String id) {
        SysPost post = postDao.getById(id);
        return post != null && domainId.equals(post.getDomainId()) ? post : null;
    }

    private void requireKnownPolicyType(SysPost post) {
        SystemUtils.assertTrue(isKnownPolicyType(post.getPostType()), "Invalid post_type for policy " + post.getId()
                + ": " + post.getPostType() + ". Change post_type to a supported policy type.");
    }

    private static void requireAcyclicParentChain(SysPost post, Function<String, SysPost> find, Set<String> checked, boolean localized) {
        Set<String> path = new HashSet<>();
        for (SysPost node = post; node != null && !checked.contains(node.getId()); node = find.apply(parentId(node))) {
            if (!path.add(node.getId())) {
                if (localized) throw GovernanceRefusals.policyParentCycle();
                SystemUtils.assertTrue(false, "Policy " + post.getId() + " has a cycle at " + node.getId()
                        + " in its parent chain. Change parent_id to break the cycle.");
            }
            if (SystemUtils.ROOT_PARENT_ID.equals(parentId(node))) break;
        }
        checked.addAll(path);
    }

    private static void requireUniqueName(SysPost post, List<SysPost> duplicates, Map<String, String> packageIds) {
        String ids = duplicates.stream().map(duplicate -> packageIds.get(duplicate.getId())).collect(Collectors.joining(", "));
        SystemUtils.assertTrue(false, "Duplicate policy name '" + post.getPostName().trim() + "' for policy type "
                + post.getPostType() + " (" + policyTypeName(post.getPostType()) + ") across package policies [" + ids
                + "]. Rename all but one of them in the source domain and export the package again.");
    }

    private static String policyTypeName(int type) {
        return switch (type) {
            case PolicyTypes.MANAGEMENT -> "management";
            case PolicyTypes.BUSINESS_DATA -> "business data";
            default -> "entry-and-object";
        };
    }

    private List<SysPostInfo> fill(List<SysPost> posts) {
        List<SysPostInfo> r = new ArrayList<>();
        for (SysPost sysPost : posts) {
            SysPostInfo info = SystemUtils.copy(sysPost, SysPostInfo.class);
            r.add(info);
        }
        return r;
    }

    @Override
    public void deleteById(String id, String domainId) {
        try {
            if (SystemUtils.isEmpty(id) || SystemUtils.ROOT_PARENT_ID.equals(id)) {
                return;
            }
            SysPost oldPost = postDao.getById(id);
            if (oldPost != null && !oldPost.getDomainId().equals(domainId)) {
                oldPost = null;
            }
            if (oldPost == null) throw GovernanceRefusals.policyNotFound();
            if (domainMemberPolicy.isReservedPolicy(domainId, id)) {
                throw GovernanceRefusals.policyDomainMemberDeleteProtected();
            }

            CSysPost cdt = new CSysPost();
            cdt.setParentIdEqual(id);
            cdt.setDomainIdEqual(domainId);
            List<SysPost> queryList = postDao.queryList(1, 1, cdt);
            if (!queryList.isEmpty()) throw GovernanceRefusals.policyHasChildren();

            permissionSvc.deleteDataPermissionByPost(id, domainId);
            rolePostDao.deleteByCdt(CSysRolePostRlt.builder().postIdEqual(id).build());
            postDao.deleteById(id);
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

}
