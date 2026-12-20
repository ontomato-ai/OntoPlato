package io.ontomato.dataengine.service.identityplugin;

import java.time.Clock;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Deque;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.stream.Collectors;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.lang.Nullable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.sys.CSysUser;
import io.ontomato.dataengine.dao.sys.IdentityPluginSyncRunDao;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.AbsencePolicy;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.DepartureMatchBy;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.DomainDirectorySnapshot;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.GlobalDeparture;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.ManagedScope;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.PluginSkipped;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.SnapshotMember;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot.SnapshotOrganization;
import io.ontomato.dataengine.identity.spi.DirectorySnapshot;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.DirectorySyncReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.DomainSyncReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.SyncRunRecord;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.SyncSkippedItem;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.OrganizationSvc.UserMemberships;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeImport;
import io.ontomato.dataengine.service.sys.bean.UserBatchItem;
import io.ontomato.dataengine.service.sys.bean.UserBatchResult;
import io.ontomato.dataengine.service.sys.bean.UserInfo;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.extern.slf4j.Slf4j;

/**
 * Unified directory reconciliation engine (single reconciliation and locking contract shared by preview and sync).
 *
 * <p>Core invariants:
 * <ul>
 *   <li>Single non-blocking process lock per plugin (concurrent runs return 409 SYNC_ALREADY_RUNNING);</li>
 *   <li>Snapshots are read without mode hints; upstream or validation failures leave local state untouched;</li>
 *   <li>Managed scope is declared solely by {@code managedScope.rootOrgPaths} ({@code [[]]} covers the domain tree);</li>
 *   <li>Locked memberships (locked=1) are preserved while their organization exists; unlocked memberships inside the
 *       managed scope follow the snapshot; manual memberships outside the managed scope are untouched;</li>
 *   <li>Managed organizations under existing scope anchors that disappear from the snapshot are cascade-deleted
 *       bottom-up together with their memberships (including locked ones), positions, grants, and external scope
 *       references; existing scope anchors (including the domain root) are never deleted;</li>
 *   <li>Absence domain revocation ({@code REVOKE_DOMAIN}) requires platform {@code allowDomainMembershipRevoke=true}
 *       and runs before absent-organization deletion using pre-deletion memberships; an absent member whose only
 *       managed membership is locked keeps domain admission in that run while the vanished organization is deleted;</li>
 *   <li>Missing domain root organizations fail the domain rollback; direct domain roles are preserved; target
 *       organizations lacking covering role grants are reported in {@code orgsWithoutRoleGrants}.</li>
 * </ul>
 */
@Slf4j
@Service
public class DirectorySyncEngine {

    public static final String MODE_PREVIEW = "PREVIEW";
    public static final String MODE_SYNC = "SYNC";
    public static final String AUDIT_BUSINESS = "DIRECTORY_SYNC";
    public static final String WARNING_DOMAIN_REVOKE_DISABLED = "DOMAIN_REVOKE_DISABLED";
    public static final String WARNING_GLOBAL_DELETE_DISABLED = "GLOBAL_DELETE_DISABLED";

    private static final ObjectMapper JSON = new ObjectMapper();

    private final IdentityPluginRegistry registry;
    private final ExternalIdentityResolver externalIdentityResolver;
    private final SysUserDao userDao;
    private final UserSvc userSvc;
    private final OrganizationSvc organizationSvc;
    private final PlatformEvents platformEvents;
    private final TransactionTemplate transactions;
    private final AuditLogDao auditLogDao;
    private final IdentityPluginSyncRunDao syncRunDao;
    private final Clock clock;

    private final ConcurrentHashMap<String, AtomicBoolean> runningLocks = new ConcurrentHashMap<>();

    @Autowired
    public DirectorySyncEngine(
            IdentityPluginRegistry registry,
            ExternalIdentityResolver externalIdentityResolver,
            SysUserDao userDao,
            UserSvc userSvc,
            OrganizationSvc organizationSvc,
            PlatformEvents platformEvents,
            PlatformTransactionManager transactionManager,
            @Nullable AuditLogDao auditLogDao,
            @Nullable IdentityPluginSyncRunDao syncRunDao) {
        this(registry, externalIdentityResolver, userDao, userSvc, organizationSvc, platformEvents,
                new TransactionTemplate(transactionManager), auditLogDao, syncRunDao, Clock.systemUTC());
    }

    public DirectorySyncEngine(
            IdentityPluginRegistry registry,
            ExternalIdentityResolver externalIdentityResolver,
            SysUserDao userDao,
            UserSvc userSvc,
            OrganizationSvc organizationSvc,
            PlatformEvents platformEvents,
            TransactionTemplate transactions,
            @Nullable AuditLogDao auditLogDao,
            @Nullable IdentityPluginSyncRunDao syncRunDao,
            Clock clock) {
        this.registry = registry;
        this.externalIdentityResolver = externalIdentityResolver;
        this.userDao = userDao;
        this.userSvc = userSvc;
        this.organizationSvc = organizationSvc;
        this.platformEvents = platformEvents;
        this.transactions = transactions;
        this.auditLogDao = auditLogDao;
        this.syncRunDao = syncRunDao;
        this.clock = clock == null ? Clock.systemUTC() : clock;
    }

    public DirectorySyncReport preview(String pluginId, String triggerSource, String triggeredBy) {
        return execute(pluginId, false, triggerSource, triggeredBy);
    }

    public DirectorySyncReport sync(String pluginId, String triggerSource, String triggeredBy) {
        return execute(pluginId, true, triggerSource, triggeredBy);
    }

    private DirectorySyncReport execute(String pluginId, boolean applyChanges, String triggerSource, String triggeredBy) {
        IdentityPluginConfig plugin = registry.find(pluginId)
                .orElseThrow(() -> new IdentityPluginException(404, "PLUGIN_NOT_FOUND",
                        "Identity plugin not found: " + pluginId));
        if (!plugin.allows(Capability.DIRECTORY)) {
            throw new IdentityPluginException(403, "CAPABILITY_DISABLED",
                    "Identity plugin [" + pluginId + "] is not authorized for directory sync");
        }
        Set<String> targetDomainIds = plugin.directoryPolicy().targetDomainIds();
        if (targetDomainIds.isEmpty()) {
            throw new IdentityPluginException(422, "PLUGIN_MISCONFIGURED",
                    "Identity plugin [" + pluginId + "] has no directoryPolicy.targetDomainIds configured");
        }

        AtomicBoolean lock = runningLocks.computeIfAbsent(pluginId, ignored -> new AtomicBoolean(false));
        if (!lock.compareAndSet(false, true)) {
            throw new IdentityPluginException(409, "SYNC_ALREADY_RUNNING",
                    "A directory sync or preview is already running for plugin [" + pluginId + "]");
        }

        String runId = "run-" + UUID.randomUUID();
        String mode = applyChanges ? MODE_SYNC : MODE_PREVIEW;
        Instant startedAt = clock.instant();
        try {
            DirectorySnapshot snapshot;
            try {
                snapshot = DirectorySnapshotValidator.validate(registry.readDirectory(pluginId, targetDomainIds), targetDomainIds);
            } catch (IdentityPluginException e) {
                Instant finishedAt = clock.instant();
                DirectorySyncReport failed = new DirectorySyncReport(
                        runId, pluginId, mode, "FAILED", null,
                        startedAt.toString(), finishedAt.toString(),
                        List.of(), 0, List.of(), List.of(), e.errorCode(), e.operatorReason());
                persistRun(failed, triggerSource, triggeredBy, startedAt, finishedAt);
                throw e;
            }

            List<String> topWarnings = new ArrayList<>();
            List<SyncSkippedItem> topSkipped = new ArrayList<>();
            for (PluginSkipped ps : snapshot.skipped()) {
                topSkipped.add(new SyncSkippedItem(ps.who(), null, ps.reason()));
            }

            // Pre-snapshot target domain users before domain mutations so globalDepartures preview & sync match identically.
            Map<String, UserInfo> targetUsersBeforeSync = new LinkedHashMap<>();
            if (!snapshot.globalDepartures().isEmpty() && plugin.directoryPolicy().allowGlobalAccountDelete()) {
                for (String domainId : targetDomainIds) {
                    for (UserInfo info : loadDomainUsers(domainId)) {
                        targetUsersBeforeSync.putIfAbsent(info.getId(), info);
                    }
                }
            }

            List<DomainSyncReport> domainReports = new ArrayList<>();
            boolean anyDomainFailed = false;
            for (DomainDirectorySnapshot domainSnapshot : snapshot.domains()) {
                DomainSyncReport report = reconcileDomain(plugin, domainSnapshot, applyChanges, triggeredBy);
                domainReports.add(report);
                if ("FAILED".equals(report.status())) {
                    anyDomainFailed = true;
                }
            }

            int globalAccountsDeleted = processGlobalDepartures(
                    plugin, snapshot.globalDepartures(), targetUsersBeforeSync, applyChanges, topWarnings, topSkipped);

            if (applyChanges) {
                SaTokenSession.invalidateAuthorizationCache();
            }

            String status = anyDomainFailed ? "PARTIAL" : "SUCCESS";
            Instant finishedAt = clock.instant();
            DirectorySyncReport report = new DirectorySyncReport(
                    runId, pluginId, mode, status, snapshot.snapshotId(),
                    startedAt.toString(), finishedAt.toString(),
                    List.copyOf(domainReports), globalAccountsDeleted,
                    List.copyOf(topWarnings), List.copyOf(topSkipped),
                    null, null);
            persistRun(report, triggerSource, triggeredBy, startedAt, finishedAt);
            return report;
        } finally {
            lock.set(false);
        }
    }

    private DomainSyncReport reconcileDomain(
            IdentityPluginConfig plugin,
            DomainDirectorySnapshot domainSnapshot,
            boolean applyChanges,
            String triggeredBy) {
        String domainId = domainSnapshot.domainId();
        try {
            DomainSyncReport report;
            if (applyChanges) {
                report = transactions.execute(status -> doReconcileDomain(plugin, domainSnapshot, true));
            } else {
                report = doReconcileDomain(plugin, domainSnapshot, false);
            }
            if (report == null) {
                throw new IllegalStateException("Domain reconciliation returned null");
            }
            if (applyChanges) {
                writeDomainAudit(plugin.id(), domainId, report, triggeredBy);
            }
            return report;
        } catch (RuntimeException e) {
            log.warn("Directory sync for plugin [{}] domain [{}] failed and rolled back: {}",
                    plugin.id(), domainId, e.getMessage());
            return new DomainSyncReport(
                    domainId, "FAILED",
                    0, 0, 0, 0, 0, 0, 0,
                    List.of(), List.of(), List.of(),
                    e.getMessage());
        }
    }

    private DomainSyncReport doReconcileDomain(
            IdentityPluginConfig plugin,
            DomainDirectorySnapshot domainSnapshot,
            boolean applyChanges) {
        String domainId = domainSnapshot.domainId();
        ManagedScope scope = domainSnapshot.managedScope();
        boolean revokeDomainRequested = scope.absencePolicy() == AbsencePolicy.REVOKE_DOMAIN;
        boolean revokeDomainAllowed = revokeDomainRequested && plugin.directoryPolicy().allowDomainMembershipRevoke();
        List<String> warnings = new ArrayList<>();
        List<SyncSkippedItem> skipped = new ArrayList<>();
        for (PluginSkipped ps : domainSnapshot.skipped()) {
            skipped.add(new SyncSkippedItem(ps.who(), domainId, ps.reason()));
        }
        // Checked before anything else so a preview reports what the sync would fail on.
        userSvc.requireStorablePermissionAttributes(scope.managedAttributeKeys(), domainId);

        // Acquire org table write lock plus domain, unit, position, and domain-member locks before reading
        // the snapshot so the whole domain transaction observes one consistent tree and membership state
        // and never inverts lock order against concurrent organization writes or domain config replacement.
        if (applyChanges) {
            // Member removals join this transaction, so take the stream lock before any domain or member locks.
            if (revokeDomainAllowed) platformEvents.lockStream();
            organizationSvc.lockDomainForDirectorySync(domainId);
        }

        OrganizationSnapshot orgSnapshot = organizationSvc.getSnapshot(domainId);
        Map<String, List<SysOrgUnit>> childrenByParent = orgSnapshot.units().stream()
                .collect(Collectors.groupingBy(SysOrgUnit::getParentId, Collectors.toCollection(ArrayList::new)));
        Map<String, SysOrgUnit> unitById = new HashMap<>();
        for (SysOrgUnit unit : orgSnapshot.units()) {
            unitById.put(unit.getId(), unit);
        }
        List<SysOrgUnit> roots = childrenByParent.getOrDefault(SystemUtils.ROOT_PARENT_ID, List.of());
        if (roots.isEmpty()) {
            throw new ServiceException("Target domain [" + domainId
                    + "] has no root organization; create the domain root organization first");
        }
        String rootId = roots.getFirst().getId();

        // Collect all existing domain users and memberships before mutation.
        List<UserInfo> domainUsers = loadDomainUsers(domainId);
        Map<String, UserInfo> domainUsersById = new LinkedHashMap<>();
        Map<String, UserInfo> domainUsersByLogin = new LinkedHashMap<>();
        for (UserInfo info : domainUsers) {
            domainUsersById.put(info.getId(), info);
            if (info.getLoginCode() != null) {
                domainUsersByLogin.put(info.getLoginCode(), info);
            }
        }
        Map<String, Map<String, Boolean>> membershipsByUser = orgSnapshot.memberships().stream()
                .collect(Collectors.groupingBy(
                        SysOrgMembership::getUserId,
                        Collectors.toMap(
                                SysOrgMembership::getOrgId,
                                m -> Objects.equals(1, m.getLocked()),
                                (a, b) -> a || b,
                                LinkedHashMap::new)));

        Map<String, Map<String, List<String>>> existingAttrs = scope.managedAttributeKeys().isEmpty() || domainUsersById.isEmpty()
                ? Map.of()
                : userSvc.getPermissionAttributes(domainUsersById.keySet(), domainId);

        // 1. Identify existing managedOrgIds and preserve all existing scope anchors (including the domain root).
        ManagedTree managedTree = resolveExistingManagedScope(domainId, rootId, childrenByParent, scope.rootOrgPaths());
        Set<String> managedOrgIds = managedTree.managedOrgIds();
        Set<String> retainedOrgIds = new LinkedHashSet<>(managedTree.anchorAndAncestorIds());

        // 2. Resolve and create missing organizations declared in organizations[] and members[].orgPaths.
        int organizationsCreated = 0;
        Map<List<String>, String> resolvedOrgIds = new LinkedHashMap<>();
        int previewOrgSeq = 0;
        Set<List<String>> desiredPaths = new LinkedHashSet<>();
        for (SnapshotOrganization org : domainSnapshot.organizations()) {
            desiredPaths.add(org.path());
        }
        for (SnapshotMember member : domainSnapshot.members()) {
            if (member.orgPaths() != null) {
                desiredPaths.addAll(member.orgPaths());
            }
        }
        for (List<String> path : desiredPaths) {
            String parentId = rootId;
            for (String segment : path) {
                Optional<SysOrgUnit> existing = findUniqueChild(domainId, parentId, segment, childrenByParent);
                if (existing.isEmpty()) {
                    SysOrgUnit created = SysOrgUnit.builder().name(segment).parentId(parentId).build();
                    String newId;
                    if (applyChanges) {
                        newId = organizationSvc.saveOrgUnit(created, domainId);
                    } else {
                        newId = "__preview_org_" + (++previewOrgSeq);
                    }
                    created.setId(newId);
                    childrenByParent.computeIfAbsent(parentId, ignored -> new ArrayList<>()).add(created);
                    unitById.put(newId, created);
                    organizationsCreated++;
                    parentId = newId;
                } else {
                    parentId = existing.get().getId();
                }
                retainedOrgIds.add(parentId);
                // Any node under a managed path that falls under rootOrgPaths belongs to managedOrgIds.
                List<String> currentPath = pathOf(parentId, rootId, unitById);
                if (DirectorySnapshotValidator.isPathUnderAnyRoot(currentPath, scope.rootOrgPaths())) {
                    managedOrgIds.add(parentId);
                }
            }
            retainedOrgIds.add(parentId);
            resolvedOrgIds.put(path, parentId);
            managedOrgIds.add(parentId);
        }

        // 3. Reconcile snapshot members.
        int accountsCreated = 0;
        int accountsJoined = 0;
        int membershipsChanged = 0;
        int attributesChanged = 0;
        Set<String> snapshotLoginCodes = new LinkedHashSet<>();

        for (SnapshotMember member : domainSnapshot.members()) {
            String loginCode = member.loginCode();
            snapshotLoginCodes.add(loginCode);

            if (externalIdentityResolver.isBuiltinLoginCode(loginCode)) {
                skipped.add(new SyncSkippedItem(loginCode, domainId, "built-in account is protected"));
                continue;
            }
            UserInfo existingDomainUser = domainUsersByLogin.get(loginCode);
            if (existingDomainUser != null && Objects.equals(1, existingDomainUser.getIsAdmin())) {
                skipped.add(new SyncSkippedItem(loginCode, domainId, "built-in domain admin is protected"));
                continue;
            }

            List<SysUser> globalMatches = userDao.queryList(CSysUser.builder().loginCodeEqual(loginCode).build());
            if (globalMatches.size() > 1) {
                skipped.add(new SyncSkippedItem(loginCode, domainId, "multiple local accounts share this loginCode"));
                continue;
            }
            SysUser existingGlobal = globalMatches.isEmpty() ? null : globalMatches.getFirst();
            if (existingGlobal != null) {
                if (SystemUtils.SUPER_ADMIN.equals(existingGlobal.getId())) {
                    skipped.add(new SyncSkippedItem(loginCode, domainId, "built-in account is protected"));
                    continue;
                }
                if (!Objects.equals(1, existingGlobal.getActive())) {
                    skipped.add(new SyncSkippedItem(loginCode, domainId, "account was deleted and is not restored by sync"));
                    continue;
                }
                if (!Objects.equals(1, existingGlobal.getEnable())) {
                    skipped.add(new SyncSkippedItem(loginCode, domainId, "account is disabled and is not re-enabled by sync"));
                    continue;
                }
            }

            String userId;
            boolean isNewAccount = (existingGlobal == null);
            if (existingDomainUser != null) {
                userId = existingDomainUser.getId();
            } else {
                // Only brand-new global accounts receive snapshot profile; existing accounts keep stored profile intact.
                UserBatchItem item = isNewAccount
                        ? new UserBatchItem(
                                loginCode,
                                member.profile() != null ? member.profile().userName() : null,
                                member.profile() != null ? member.profile().mobileNumber() : null,
                                member.profile() != null ? member.profile().email() : null,
                                member.profile() != null ? member.profile().imsAddress() : null,
                                member.profile() != null ? member.profile().notes() : null)
                        : new UserBatchItem(loginCode, null, null, null, null, null);
                if (applyChanges) {
                    try {
                        UserBatchResult res = userSvc.importUserBatch(List.of(item), domainId).getFirst();
                        if (res.created()) accountsCreated++;
                        if (res.joined()) accountsJoined++;
                        userId = res.userId();
                    } catch (ServiceException e) {
                        skipped.add(new SyncSkippedItem(loginCode, domainId, "account import failed: " + e.getMessage()));
                        continue;
                    }
                } else {
                    if (isNewAccount) {
                        accountsCreated++;
                    }
                    accountsJoined++;
                    userId = existingGlobal != null ? existingGlobal.getId() : "__preview_user_" + loginCode;
                }
            }

            // Reconcile org memberships using the single unified rule (omitted/null orgPaths leaves memberships untouched):
            //   1) locked memberships (locked=1) are ALWAYS kept;
            //   2) memberships outside managedOrgIds are NEVER touched;
            //   3) unlocked memberships inside managedOrgIds follow snapshot orgPaths.
            if (member.orgPaths() != null) {
                Map<String, Boolean> currentMap = membershipsByUser.getOrDefault(userId, Map.of());
                Set<String> wantedOrgIds = new LinkedHashSet<>();
                for (Map.Entry<String, Boolean> entry : currentMap.entrySet()) {
                    if (Boolean.TRUE.equals(entry.getValue()) || !managedOrgIds.contains(entry.getKey())) {
                        wantedOrgIds.add(entry.getKey());
                    }
                }
                for (List<String> orgPath : member.orgPaths()) {
                    String orgId = resolvedOrgIds.get(orgPath);
                    if (orgId != null) {
                        wantedOrgIds.add(orgId);
                    }
                }
                if (!wantedOrgIds.equals(currentMap.keySet())) {
                    if (applyChanges) {
                        try {
                            membershipsChanged += organizationSvc.replaceMemberships(
                                    List.of(new UserMemberships(userId, List.copyOf(wantedOrgIds))), domainId);
                        } catch (ServiceException e) {
                            skipped.add(new SyncSkippedItem(loginCode, domainId, "membership update failed: " + e.getMessage()));
                            continue;
                        }
                    } else {
                        membershipsChanged++;
                    }
                }
            }

            // Reconcile declared managedAttributeKeys only.
            if (!scope.managedAttributeKeys().isEmpty()) {
                Map<String, List<String>> currentAttrs = existingAttrs.getOrDefault(userId, Map.of());
                Map<String, List<String>> desiredAttrs = new LinkedHashMap<>();
                boolean attrDiff = false;
                for (String key : scope.managedAttributeKeys()) {
                    List<String> desiredVals = member.attributes().getOrDefault(key, List.of());
                    List<String> currentVals = currentAttrs.getOrDefault(key, List.of());
                    desiredAttrs.put(key, desiredVals);
                    if (!sameStringSet(desiredVals, currentVals)) {
                        attrDiff = true;
                    }
                }
                if (attrDiff) {
                    if (applyChanges) {
                        userSvc.importPermissionAttributes(
                                List.of(new PermissionAttributeImport(userId, desiredAttrs)), domainId);
                    }
                    attributesChanged++;
                }
            }
        }

        // 4. Handle absencePolicy == REVOKE_DOMAIN (strictly gated by platform allowDomainMembershipRevoke).
        int domainMembershipsRevoked = 0;
        if (revokeDomainRequested) {
            if (!revokeDomainAllowed) {
                warnings.add(WARNING_DOMAIN_REVOKE_DISABLED);
            } else {
                for (UserInfo user : domainUsers) {
                    String loginCode = user.getLoginCode();
                    if (loginCode == null || snapshotLoginCodes.contains(loginCode)) {
                        continue;
                    }
                    if (Objects.equals(1, user.getIsAdmin()) || externalIdentityResolver.isBuiltinLoginCode(loginCode)) {
                        continue;
                    }
                    Map<String, Boolean> currentMap = membershipsByUser.getOrDefault(user.getId(), Map.of());
                    boolean hasAnyInside = currentMap.keySet().stream().anyMatch(managedOrgIds::contains);
                    if (!hasAnyInside) {
                        continue;
                    }
                    if (!Objects.equals(1, user.getEnable())) {
                        skipped.add(new SyncSkippedItem(loginCode, domainId,
                                "account is disabled and is not modified by sync"));
                        continue;
                    }
                    boolean hasLockedInside = currentMap.entrySet().stream()
                            .anyMatch(e -> managedOrgIds.contains(e.getKey()) && Boolean.TRUE.equals(e.getValue()));
                    boolean hasOutside = currentMap.keySet().stream()
                            .anyMatch(orgId -> !managedOrgIds.contains(orgId));

                    if (!hasLockedInside && !hasOutside) {
                        // Absent from snapshot, zero locked inside, zero memberships outside managed scope -> revoke domain.
                        if (applyChanges) {
                            try {
                                userSvc.deleteByIds(Set.of(user.getId()), domainId);
                                domainMembershipsRevoked++;
                            } catch (ServiceException e) {
                                skipped.add(new SyncSkippedItem(loginCode, domainId, "domain revoke failed: " + e.getMessage()));
                            }
                        } else {
                            domainMembershipsRevoked++;
                        }
                    } else {
                        // Either has manual orgs outside managed scope OR has locked orgs inside managed scope:
                        // remove only unlocked memberships inside managedOrgIds; keep domain membership & outside/locked orgs.
                        Set<String> keptOrgIds = new LinkedHashSet<>();
                        for (Map.Entry<String, Boolean> entry : currentMap.entrySet()) {
                            if (Boolean.TRUE.equals(entry.getValue()) || !managedOrgIds.contains(entry.getKey())) {
                                keptOrgIds.add(entry.getKey());
                            }
                        }
                        if (!keptOrgIds.equals(currentMap.keySet())) {
                            if (applyChanges) {
                                try {
                                    membershipsChanged += organizationSvc.replaceMemberships(
                                            List.of(new UserMemberships(user.getId(), List.copyOf(keptOrgIds))), domainId);
                                } catch (ServiceException e) {
                                    skipped.add(new SyncSkippedItem(loginCode, domainId, "membership cleanup failed: " + e.getMessage()));
                                }
                            } else {
                                membershipsChanged++;
                            }
                        }
                        // Clear managedAttributeKeys when absent member has no locked managed membership.
                        if (!hasLockedInside && !scope.managedAttributeKeys().isEmpty()) {
                            Map<String, List<String>> currentAttrs = existingAttrs.getOrDefault(user.getId(), Map.of());
                            Map<String, List<String>> cleared = new LinkedHashMap<>();
                            boolean hasAnyManagedAttr = false;
                            for (String key : scope.managedAttributeKeys()) {
                                cleared.put(key, List.of());
                                if (!currentAttrs.getOrDefault(key, List.of()).isEmpty()) {
                                    hasAnyManagedAttr = true;
                                }
                            }
                            if (hasAnyManagedAttr) {
                                if (applyChanges) {
                                    userSvc.importPermissionAttributes(
                                            List.of(new PermissionAttributeImport(user.getId(), cleared)), domainId);
                                }
                                attributesChanged++;
                            }
                        }
                    }
                }
            }
        }

        // 5. Delete managed organizations absent from the snapshot (preserving existing scope anchors and domain root).
        // Because retainedOrgIds is ancestor-closed and managedOrgIds is descendant-closed, every descendant of any node
        // in orgsToDelete is also in orgsToDelete; deleting each top-most absent root cascades its subtree bottom-up.
        Set<String> orgsToDelete = new LinkedHashSet<>(managedOrgIds);
        orgsToDelete.removeAll(retainedOrgIds);
        int organizationsDeleted = orgsToDelete.size();
        if (applyChanges && !orgsToDelete.isEmpty()) {
            List<String> topAbsentOrgIds = orgsToDelete.stream()
                    .filter(id -> !orgsToDelete.contains(unitById.get(id).getParentId()))
                    .toList();
            for (String topAbsentOrgId : topAbsentOrgIds) {
                organizationSvc.deleteOrgUnit(topAbsentOrgId, domainId);
            }
        }

        // 6. Non-blocking warning for target organizations lacking any covering direct or ancestor subtree role grant.
        List<List<String>> orgsWithoutRoleGrants = findOrgsWithoutRoleGrants(
                resolvedOrgIds, orgSnapshot.roleGrants(), rootId, unitById);

        return new DomainSyncReport(
                domainId, "SUCCESS",
                organizationsCreated, organizationsDeleted, accountsCreated, accountsJoined,
                membershipsChanged, attributesChanged, domainMembershipsRevoked,
                orgsWithoutRoleGrants, List.copyOf(warnings), List.copyOf(skipped), null);
    }

    private int processGlobalDepartures(
            IdentityPluginConfig plugin,
            List<GlobalDeparture> departures,
            Map<String, UserInfo> targetUsersById,
            boolean applyChanges,
            List<String> topWarnings,
            List<SyncSkippedItem> topSkipped) {
        if (departures == null || departures.isEmpty()) {
            return 0;
        }
        if (!plugin.directoryPolicy().allowGlobalAccountDelete()) {
            topWarnings.add(WARNING_GLOBAL_DELETE_DISABLED);
            return 0;
        }

        // Match only against non-builtin accounts that belong to the configured target domains.
        Map<String, UserInfo> byLoginCode = new LinkedHashMap<>();
        Map<String, List<UserInfo>> byUserName = new LinkedHashMap<>();
        for (UserInfo info : targetUsersById.values()) {
            if (info.getLoginCode() != null) {
                byLoginCode.put(info.getLoginCode(), info);
            }
            if (info.getUserName() != null && !info.getUserName().isBlank()) {
                byUserName.computeIfAbsent(info.getUserName().trim(), ignored -> new ArrayList<>()).add(info);
            }
        }

        int deleted = 0;
        Set<String> alreadyDeletedIds = new LinkedHashSet<>();
        for (GlobalDeparture dep : departures) {
            UserInfo matched;
            String who;
            if (dep.matchBy() == DepartureMatchBy.LOGIN_CODE) {
                who = dep.loginCode();
                matched = byLoginCode.get(dep.loginCode());
            } else {
                who = dep.userName();
                List<UserInfo> candidates = byUserName.getOrDefault(dep.userName().trim(), List.of()).stream()
                        .filter(u -> !Objects.equals(1, u.getIsAdmin())
                                && !externalIdentityResolver.isBuiltinLoginCode(u.getLoginCode()))
                        .toList();
                if (candidates.size() > 1) {
                    topSkipped.add(new SyncSkippedItem(who, null,
                            "several accounts in target domains have this userName; departure skipped"));
                    continue;
                }
                matched = candidates.isEmpty() ? null : candidates.getFirst();
            }
            if (matched == null || !alreadyDeletedIds.add(matched.getId())) {
                continue;
            }
            if (Objects.equals(1, matched.getIsAdmin())
                    || externalIdentityResolver.isBuiltinLoginCode(matched.getLoginCode())) {
                topSkipped.add(new SyncSkippedItem(who, null, "built-in account cannot be deleted by global departure"));
                continue;
            }
            if (applyChanges) {
                try {
                    userSvc.deleteGlobalAccounts(Set.of(matched.getId()));
                    deleted++;
                } catch (ServiceException e) {
                    topSkipped.add(new SyncSkippedItem(who, null,
                            "departed, but global account was not deleted: " + e.getMessage()));
                }
            } else {
                deleted++;
            }
        }
        return deleted;
    }

    private static Optional<SysOrgUnit> findUniqueChild(
            String domainId,
            String parentId,
            String segment,
            Map<String, List<SysOrgUnit>> childrenByParent) {
        List<SysOrgUnit> matched = childrenByParent.getOrDefault(parentId, List.of()).stream()
                .filter(u -> segment.equals(u.getName()))
                .toList();
        if (matched.size() > 1) {
            throw new ServiceException("Several organizations named [" + segment
                    + "] exist under the same parent in domain [" + domainId + "]");
        }
        return matched.isEmpty() ? Optional.empty() : Optional.of(matched.getFirst());
    }

    private record ManagedTree(Set<String> managedOrgIds, Set<String> anchorAndAncestorIds) {}

    private ManagedTree resolveExistingManagedScope(
            String domainId,
            String rootId,
            Map<String, List<SysOrgUnit>> childrenByParent,
            List<List<String>> rootOrgPaths) {
        Set<String> managed = new LinkedHashSet<>();
        Set<String> anchors = new LinkedHashSet<>();
        anchors.add(rootId);
        for (List<String> rootPath : rootOrgPaths) {
            String startId = rootId;
            List<String> traversed = new ArrayList<>();
            traversed.add(rootId);
            boolean found = true;
            for (String segment : rootPath) {
                Optional<SysOrgUnit> matched = findUniqueChild(domainId, startId, segment, childrenByParent);
                if (matched.isEmpty()) {
                    found = false;
                    break;
                }
                startId = matched.get().getId();
                traversed.add(startId);
            }
            if (!found) {
                continue;
            }
            anchors.addAll(traversed);
            Deque<String> queue = new ArrayDeque<>();
            queue.add(startId);
            while (!queue.isEmpty()) {
                String current = queue.poll();
                if (managed.add(current)) {
                    for (SysOrgUnit child : childrenByParent.getOrDefault(current, List.of())) {
                        queue.add(child.getId());
                    }
                }
            }
        }
        return new ManagedTree(managed, anchors);
    }

    private List<List<String>> findOrgsWithoutRoleGrants(
            Map<List<String>, String> resolvedOrgIds,
            List<SysOrgRoleGrant> roleGrants,
            String rootId,
            Map<String, SysOrgUnit> unitById) {
        Set<String> directGrantedOrgIds = new LinkedHashSet<>();
        Set<String> subtreeGrantedOrgIds = new LinkedHashSet<>();
        if (roleGrants != null) {
            for (SysOrgRoleGrant grant : roleGrants) {
                if (SysOrgRoleGrant.ORGANIZATION.equals(grant.getGrantType())) {
                    directGrantedOrgIds.add(grant.getSourceId());
                } else if (SysOrgRoleGrant.SUBTREE.equals(grant.getGrantType())) {
                    subtreeGrantedOrgIds.add(grant.getSourceId());
                }
            }
        }
        List<List<String>> uncovered = new ArrayList<>();
        for (Map.Entry<List<String>, String> entry : resolvedOrgIds.entrySet()) {
            String orgId = entry.getValue();
            boolean covered = directGrantedOrgIds.contains(orgId) || subtreeGrantedOrgIds.contains(orgId);
            if (!covered) {
                String cursor = orgId;
                int guard = 0;
                while (cursor != null && !rootId.equals(cursor) && guard++ < 64) {
                    SysOrgUnit unit = unitById.get(cursor);
                    if (unit == null) break;
                    cursor = unit.getParentId();
                    if (cursor != null && subtreeGrantedOrgIds.contains(cursor)) {
                        covered = true;
                        break;
                    }
                }
            }
            if (!covered) {
                uncovered.add(entry.getKey());
            }
        }
        return List.copyOf(uncovered);
    }

    private List<String> pathOf(String orgId, String rootId, Map<String, SysOrgUnit> unitById) {
        Deque<String> segments = new ArrayDeque<>();
        String cursor = orgId;
        int guard = 0;
        while (cursor != null && !rootId.equals(cursor) && guard++ < 64) {
            SysOrgUnit unit = unitById.get(cursor);
            if (unit == null) break;
            segments.addFirst(unit.getName());
            cursor = unit.getParentId();
        }
        return List.copyOf(segments);
    }

    private List<UserInfo> loadDomainUsers(String domainId) {
        List<UserInfo> all = new ArrayList<>();
        for (int pageNum = 1; ; pageNum++) {
            Page<UserInfo> page = userSvc.getUserInfoPage(pageNum, 1000, null, domainId);
            if (page == null || page.getData() == null || page.getData().isEmpty()) {
                break;
            }
            all.addAll(page.getData());
            if (all.size() >= page.getTotalRows()) {
                break;
            }
        }
        return all;
    }

    private void writeDomainAudit(String pluginId, String domainId, DomainSyncReport report, String triggeredBy) {
        if (auditLogDao == null) {
            return;
        }
        try {
            AuditLog audit = new AuditLog();
            audit.setId(UUID.randomUUID().toString());
            audit.setDomainId(domainId);
            audit.setBussiness(AUDIT_BUSINESS);
            audit.setByAi(false);
            audit.setUserId(triggeredBy == null || triggeredBy.isBlank() ? "system" : triggeredBy);
            audit.setUserName("identity-plugin:" + pluginId);
            audit.setOperation(AuditLog.OPERATION_UPD);
            audit.setDescription("Directory sync [" + pluginId + "]: orgsCreated=" + report.organizationsCreated()
                    + ", orgsDeleted=" + report.organizationsDeleted()
                    + ", accountsCreated=" + report.accountsCreated()
                    + ", accountsJoined=" + report.accountsJoined()
                    + ", membershipsChanged=" + report.membershipsChanged()
                    + ", attributesChanged=" + report.attributesChanged()
                    + ", domainRevoked=" + report.domainMembershipsRevoked()
                    + ", skipped=" + report.skipped().size());
            audit.setParamter(toJsonSafe(report));
            audit.setOperateTime(clock.millis());
            auditLogDao.save(audit, domainId);
        } catch (RuntimeException e) {
            log.warn("Failed to write AuditLog for directory sync plugin [{}] domain [{}]: {}",
                    pluginId, domainId, e.getMessage());
        }
    }

    private void persistRun(DirectorySyncReport report, String triggerSource, String triggeredBy,
            Instant startedAt, Instant finishedAt) {
        if (syncRunDao == null) {
            return;
        }
        try {
            SyncRunRecord record = new SyncRunRecord(
                    report.runId(),
                    report.pluginId(),
                    report.mode(),
                    triggerSource == null || triggerSource.isBlank() ? "MANUAL" : triggerSource,
                    triggeredBy == null || triggeredBy.isBlank() ? "system" : triggeredBy,
                    report.snapshotId(),
                    report.status(),
                    startedAt.toEpochMilli(),
                    finishedAt.toEpochMilli(),
                    toJsonSafe(report),
                    report.errorCode(),
                    report.errorMessage());
            syncRunDao.save(record);
        } catch (RuntimeException e) {
            log.warn("Failed to persist sync run ledger for plugin [{}]: {}", report.pluginId(), e.getMessage());
        }
    }

    private static boolean sameStringSet(Collection<String> a, Collection<String> b) {
        Set<String> sa = a == null ? Set.of() : new LinkedHashSet<>(a);
        Set<String> sb = b == null ? Set.of() : new LinkedHashSet<>(b);
        return sa.equals(sb);
    }

    private static String toJsonSafe(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            return "{}";
        }
    }
}
