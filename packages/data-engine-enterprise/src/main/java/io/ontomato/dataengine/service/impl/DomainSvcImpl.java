package io.ontomato.dataengine.service.impl;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.CSysDataPermission;
import io.ontomato.dataengine.dao.sys.CSysDomain;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.CSysUser;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.agent.AgentPresetsClient;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import io.ontomato.dataengine.service.PraxisDomainProvisioner;
import io.ontomato.dataengine.service.DomainSvc;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import io.ontomato.dataengine.util.SaTokenSession;

@Slf4j
@Service
@RequiredArgsConstructor
public class DomainSvcImpl implements DomainSvc {

    private final SysDomainDao domainDao;
    private final SysUserDao userDao;
    private final SysRoleDao roleDao;
    private final SysPostDao postDao;
    private final SysRolePostRltDao rolePostRltDao;
    private final SysRoleUserRltDao roleUserRltDao;
    private final SysDataPermissionDao dataPermissionDao;
    private final OrganizationSvc organizationSvc;
    private final io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc memberships;
    private final io.ontomato.dataengine.dao.sys.SysDomainMembershipDao membershipDao;
    
    private final AgentPresetsClient agentPresets;
    private final PresetAgentPolicies presetPolicies;
    private final ApplicationEntryPolicies entryPolicies;
    private final AuthorizationStore authorizationStore;

    @Autowired
    private org.springframework.transaction.support.TransactionTemplate transactions;
    
    @Autowired
    private BusinessConfigService businessConfigService;
    
    @Autowired
    private AdminService adminService;

    @Autowired
    private PraxisDomainProvisioner praxisDomainProvisioner;
    
    @Override
    public SysDomain create(String domainName, String domainDesc, String adminLoginCode, String adminPassword) {
        requireSuperAdmin();
        SystemUtils.assertParamNotEmpty(domainName, "domainName");
        SystemUtils.assertParamNotEmpty(adminLoginCode, "adminLoginCode");
        SystemUtils.assertParamNotEmpty(adminPassword, "adminPassword");
        String plainAdminPassword = UserEncryptUtil.decrypt(adminPassword);
        if (plainAdminPassword == null || plainAdminPassword.isBlank()) {
            throw new ServiceException("Parameter 'adminPassword' cannot be empty");
        }

        // 1. SysDomain
        SysDomain domain = new SysDomain();
        domain.setName(domainName);
        domain.setDescription(domainDesc);
        DomainCreation created;

        // 2. SysUser (admin)
        SysUser adminUser = new SysUser();
        adminUser.setLoginCode(adminLoginCode);
        adminUser.setUserName(adminLoginCode);
        adminUser.setLoginPasswd(UserEncryptUtil.dbPasswdEnc(plainAdminPassword));
        adminUser.setActive(1);
        adminUser.setEnable(1);
        adminUser.setNotes("domain管理员");
        synchronized (userDao) {
            SystemUtils.assertIsEmpty(userDao.queryList(CSysUser.builder()
                    .loginCodeEqual(adminLoginCode).active(1).build()), "Admin account already exists!");
            created = transactions.execute(status -> {
                String id = domainDao.insert(domain);
                DomainMemberPolicy.create(id, roleDao, postDao, rolePostRltDao);
                String memberPolicyId = authorizationStore.domainPolicy(id).policyId();
                authorizationStore.grantObject(new ObjectGrant(memberPolicyId,
                        new ObjectTarget(id, Kind.TRIGGER, ""), Verb.CREATE, null));
                String adminId = userDao.insert(adminUser);
                memberships.add(adminId, id, true);

                SysRole adminRole = new SysRole();
                adminRole.setRoleName("admin");
                adminRole.setRoleType(1);
                adminRole.setRoleDesc("域管理员");
                adminRole.setDomainId(id);
                String adminRoleId = roleDao.insert(adminRole);
                presetPolicies.initialize(id, List.of(OntologyAgentStore.RETRIEVER), false);

                SysPost dataPost = new SysPost();
                dataPost.setPostName("All Data Permissions");
                dataPost.setPostType(PolicyTypes.BUSINESS_DATA);
                dataPost.setFullData(1);
                dataPost.setParentId(SystemUtils.ROOT_PARENT_ID);
                dataPost.setDomainId(id);
                String dataPostId = postDao.insert(dataPost);

                rolePostRltDao.insert(SysRolePostRlt.builder()
                        .roleId(adminRoleId).postId(dataPostId).postType(PolicyTypes.BUSINESS_DATA).build());

                SysRoleUserRlt ruRlt = new SysRoleUserRlt();
                ruRlt.setUserId(adminId);
                ruRlt.setRoleId(adminRoleId);
                roleUserRltDao.insert(ruRlt);
                return new DomainCreation(id, adminRoleId, dataPostId);
            });
        }
        String domainId = created.domainId();
        String adminRoleId = created.adminRoleId();
        String dataPostId = created.dataPostId();

        // The regular frontend role reuses the same full-data policy of this domain; no user account is created.
        SysRole userRole = new SysRole();
        userRole.setRoleName("user");
        userRole.setRoleType(0);
        userRole.setRoleDesc("普通业务用户");
        userRole.setDomainId(domainId);
        String userRoleId = roleDao.insert(userRole);
        rolePostRltDao.insert(SysRolePostRlt.builder()
                .roleId(userRoleId).postId(dataPostId).postType(PolicyTypes.BUSINESS_DATA).build());

        entryPolicies.initializeDomain(domainId, userRoleId, adminRoleId);

        // 9. Create businessConfig
        businessConfigService.initializeBusinessConfig(domainId);
        
        // 10. Create jsonRule
        adminService.initializeOntologyRule(domainId);

        try {
            agentPresets.initialize(domainId);
        } catch (Exception e) {
            // 工作台不可达时由工作台启动阶段的全域补齐（initializeExistingDomainPresetAgents）兜底
            log.warn("failed to initialize preset agents for domain[{}]: {}", domainId, e.getMessage());
        }
        if (praxisDomainProvisioner != null) {
            praxisDomainProvisioner.provisionAsync(domainId, adminLoginCode);
        }

        log.info("domain[{}] created successfully, admin account: {}", domainName, adminLoginCode);
        return domain;
    }

    private record DomainCreation(String domainId, String adminRoleId, String dataPostId) {}

    @Override
    public List<SysDomain> list() {
        requireSuperAdmin();
        return domainDao.queryList(new CSysDomain());
    }

    @Override
    public List<String> listDomainIds() {
        return domainDao.queryList(new CSysDomain()).stream().map(SysDomain::getId).toList();
    }

    public record DomainAdminSummary(String id, String loginCode, String userName) {}

    public record DomainWithAdmins(String id, String name, String description, List<DomainAdminSummary> admins) {}

    /** 超管控制台域列表：各域连同其启用的内置账号（成员 isAdmin=1），域顺序同 list()。 */
    public List<DomainWithAdmins> listWithAdmins() {
        requireSuperAdmin();
        List<SysDomainMembership> adminMemberships = membershipDao.queryList(
                CSysDomainMembership.builder().isAdmin(1).build());
        Map<String, SysUser> activeAdmins = adminMemberships.isEmpty() ? Map.of()
                : userDao.getByIds(adminMemberships.stream().map(SysDomainMembership::getUserId).collect(Collectors.toSet()))
                        .stream().filter(DomainMembershipSvc::active)
                        .collect(Collectors.toMap(SysUser::getId, Function.identity()));
        Map<String, List<DomainAdminSummary>> adminsByDomain = adminMemberships.stream()
                .filter(m -> activeAdmins.containsKey(m.getUserId()))
                .map(m -> Map.entry(m.getDomainId(), activeAdmins.get(m.getUserId())))
                .sorted(Comparator.comparing(e -> e.getValue().getLoginCode()))
                .collect(Collectors.groupingBy(Map.Entry::getKey, Collectors.mapping(
                        e -> new DomainAdminSummary(e.getValue().getId(), e.getValue().getLoginCode(), e.getValue().getUserName()),
                        Collectors.toList())));
        return domainDao.queryList(new CSysDomain()).stream()
                .map(d -> new DomainWithAdmins(d.getId(), d.getName(), d.getDescription(),
                        adminsByDomain.getOrDefault(d.getId(), List.of())))
                .toList();
    }

    @Override
    public SysDomain update(String domainId, String domainName, String domainDesc) {
        try {
            requireSuperAdmin();
            SystemUtils.assertParamNotEmpty(domainId, "domainId");
            SystemUtils.assertParamNotEmpty(domainName, "domainName");

            SysDomain domain = domainDao.getById(domainId);
            SystemUtils.assertNotEmpty(domain, "domain[" + domainId + "] does not exist!");
            domain.setName(domainName);
            domain.setDescription(domainDesc);
            domainDao.update(domainId, domain);
            return domain;
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    @Transactional
    public void delete(String domainId) {
        try {
            requireSuperAdmin();
            SystemUtils.assertParamNotEmpty(domainId, "domainId");

            // 1. Query all roles under this domain
            CSysRole roleCdt = new CSysRole();
            roleCdt.setDomainIdEqual(domainId);
            List<SysRole> roles = roleDao.queryList(roleCdt);
            if (roles.isEmpty()) {
                organizationSvc.deleteDomainData(domainId);
                cleanDomain(domainId);
                return;
            }
            Set<String> roleIds = roles.stream().map(SysRole::getId).collect(Collectors.toSet());

            // Query all postIds associated with these roles
            CSysRolePostRlt rpCdt = new CSysRolePostRlt();
            rpCdt.setRoleIds(new ArrayList<>(roleIds));
            List<SysRolePostRlt> rolePosts = rolePostRltDao.queryList(rpCdt);
            Set<String> postIds = rolePosts.stream().map(SysRolePostRlt::getPostId).collect(Collectors.toSet());

            // 2. Delete permission relations by postId
            if (!postIds.isEmpty()) {
                CSysDataPermission dpCdt = new CSysDataPermission();
                dpCdt.setPostIds(new ArrayList<>(postIds));
                dataPermissionDao.deleteByCdt(dpCdt);
            }

            // 3. Delete post by domainId
            CSysPost postCdt = new CSysPost();
            postCdt.setDomainIdEqual(domainId);
            postDao.deleteByCdt(postCdt);

            // 4. Delete role ↔ post relations
            CSysRolePostRlt rpDel = new CSysRolePostRlt();
            rpDel.setRoleIds(new ArrayList<>(roleIds));
            rolePostRltDao.deleteByCdt(rpDel);

            // Delete role ↔ user relations
            CSysRoleUserRlt ruDel = new CSysRoleUserRlt();
            ruDel.setRoleIds(new ArrayList<>(roleIds));
            roleUserRltDao.deleteByCdt(ruDel);

            // 5. Delete role by domainId
            roleDao.deleteByCdt(roleCdt);


            // 7. Delete domain
            organizationSvc.deleteDomainData(domainId);
            cleanDomain(domainId);

            log.info("domain[{}] deleted", domainId);
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private void cleanDomain(String domainId) {
        membershipDao.deleteByCdt(io.ontomato.dataengine.dao.sys.CSysDomainMembership.builder()
                .domainIdEqual(domainId).build());
        domainDao.deleteById(domainId);
    }

    private void requireSuperAdmin() {
        var user = SystemUtils.getCurUser();
        SystemUtils.assertTrue(user != null && SystemUtils.SUPER_ADMIN.equals(user.getId())
                && user.getDomainId() == null, "Only superAdmin can manage domains!");
    }
}
