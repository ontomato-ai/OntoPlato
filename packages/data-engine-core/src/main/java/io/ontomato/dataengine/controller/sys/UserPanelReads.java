package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.config.PlatformRefusalException;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc.MemberOperation;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

@Configuration(proxyBeanMethods = false)
class UserPanelReads {
    private static final String TYPE = "platform:User";
    private final UserGovernancePanelSvc members;
    private final AuthorizationService authorization;

    UserPanelReads(UserGovernancePanelSvc members, AuthorizationService authorization) {
        this.members = members;
        this.authorization = authorization;
    }

    @Bean
    WorkbenchPanelRead memberQuery() {
        return new WorkbenchPanelRead(TYPE, "query", (WorkbenchPanelRead.RowOperationsHandler) (subject, p, rowOperations) -> {
            requireManagement(subject, UserController.Operations.READ);
            if (!rowOperations.stream().allMatch(MemberOperation::supportsRowOperation)) {
                throw new OwnerRefusal("PANEL_OPERATION_READ_UNAVAILABLE", "The member list does not carry the requested row operation");
            }
            var identity = subject.identity();
            var page = (Map<?, ?>) p.getOrDefault("page", Map.of());
            var result = members.queryPage(identity.domainId(), (String) p.get("search"),
                    (Integer) page.get("number"), (Integer) page.get("size"));
            boolean inspectKeys = !result.members().isEmpty() && rowOperations.stream().anyMatch(UserGovernancePanelSvc::inspectsApiKeys);
            if (inspectKeys) requireManagement(subject, UserController.Operations.API_KEYS_INSPECT);
            var copy = copy();
            if (rowOperations.isEmpty() || result.members().isEmpty()) return members.queryResult(result, copy);
            var answer = members.queryWithOperationReasons(result, rowOperations, copy);
            return new WorkbenchPanelRead.RowOperationsResult(answer.value(), memberConclusions(answer.operationReasons()));
        });
    }

    private static Map<String, Map<String, Map<String, WorkbenchPanelRead.RowOperationAvailability>>> memberConclusions(
            Map<String, Map<String, String>> reasons) {
        if (reasons.isEmpty()) throw new IllegalStateException("The member list did not answer the requested row operations");
        var byPrimaryKey = new LinkedHashMap<String, Map<String, WorkbenchPanelRead.RowOperationAvailability>>();
        reasons.forEach((primaryKey, operations) -> {
            var conclusions = new LinkedHashMap<String, WorkbenchPanelRead.RowOperationAvailability>();
            operations.forEach((operation, reason) -> conclusions.put(operation,
                    new WorkbenchPanelRead.RowOperationAvailability(reason)));
            byPrimaryKey.put(primaryKey, conclusions);
        });
        return Map.of(TYPE, byPrimaryKey);
    }

    @Bean
    WorkbenchPanelRead memberOperationRefusals() {
        return new WorkbenchPanelRead(TYPE, "operationRefusals", (subject, parameters) -> {
            String operation = (String) parameters.get("operation");
            if (operation == null || operation.isBlank()) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an operation");
            }
            var primaryKeys = WorkbenchPanelRead.availabilityPrimaryKeys(parameters);
            if (UserGovernancePanelSvc.inspectsApiKeys(operation))
                requireManagement(subject, UserController.Operations.API_KEYS_INSPECT);
            if (MemberOperation.REMOVE.id().equals(operation))
                requireManagement(subject, UserController.Operations.READ);
            return members.inspectOperation(subject.identity().domainId(), operation, primaryKeys, copy());
        });
    }

    @Bean
    WorkbenchPanelRead memberRecord() {
        return read("record", UserController.Operations.READ,
                (domain, copy, p) -> members.record(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead memberForm() {
        return readSubject("form", UserController.Operations.READ, (subject, copy, p) -> members.form(
                subject.identity().domainId(), primaryKey(p), draft(p), subject.identity().userId(), copy));
    }

    @Bean
    WorkbenchPanelRead memberCreateForm() {
        return readSubject("createForm", UserController.Operations.READ, (subject, copy, p) -> members.form(
                subject.identity().domainId(), null, draft(p), subject.identity().userId(), copy));
    }

    @Bean
    WorkbenchPanelRead memberLookupAccount() {
        return read("lookupAccount", UserController.Operations.ACCOUNT_LOOKUP,
                (domain, copy, p) -> members.lookupAccount(domain, (String) p.get("keyword"), copy));
    }

    @Bean
    WorkbenchPanelRead memberEffectiveAccess() {
        return readSubject("effectiveAccess", UserController.Operations.EFFECTIVE_PERMISSIONS_READ,
                (viewer, copy, p) -> members.effectiveAccess(viewer, primaryKey(p), (String) p.get("category"),
                        GovernancePanelReads.jsonObject(p, "workbenchCatalog"), copy));
    }

    @Bean
    WorkbenchPanelRead memberEffectiveAccessCounts() {
        return effective("effectiveAccessCounts", (domain, copy, p) -> members.effectiveAccessCounts(
                domain, primaryKey(p), GovernancePanelReads.jsonObject(p, "workbenchCatalog"), copy));
    }

    @Bean
    WorkbenchPanelRead memberEffectivePermissions() {
        return effective("effectivePermissions", (domain, copy, p) -> members.effectivePermissions(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead memberEffectiveGrantSources() {
        return effective("effectiveGrantSources", (domain, copy, p) -> members.effectiveGrantSources(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead memberEffectiveOrgShares() {
        return effective("effectiveOrgShares", (domain, copy, p) -> members.effectiveOrgShares(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead memberEffectiveManagementGroups() {
        return effective("effectiveManagementGroups",
                (domain, copy, p) -> members.effectiveManagementGroups(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead memberEffectiveSubjectDataPermissions() {
        return dataPermissions("effectiveSubjectDataPermissions", "subject");
    }

    @Bean
    WorkbenchPanelRead memberEffectiveManagedDataPermissions() {
        return dataPermissions("effectiveManagedDataPermissions", "managed");
    }

    @Bean
    WorkbenchPanelRead memberEffectiveDataPermissions() {
        return dataPermissions("effectiveDataPermissions", "effective");
    }

    private WorkbenchPanelRead dataPermissions(String name, String scope) {
        return effective(name, (domain, copy, p) -> members.effectiveDataPermissions(domain, primaryKey(p), scope, copy));
    }

    private WorkbenchPanelRead effective(String name, MemberReader reader) {
        return read(name, UserController.Operations.EFFECTIVE_PERMISSIONS_READ, reader);
    }

    private WorkbenchPanelRead read(String name, String operation, MemberReader reader) {
        return readSubject(name, operation, (subject, copy, p) -> reader.read(subject.identity().domainId(), copy, p));
    }

    private WorkbenchPanelRead readSubject(String name, String operation, SubjectReader reader) {
        return new WorkbenchPanelRead(TYPE, name, (subject, parameters) -> {
            requireManagement(subject, operation);
            return reader.read(subject, copy(), parameters);
        });
    }

    private void requireManagement(SubjectContext subject, String operation) {
        var decision = authorization.decide(subject, new Management(operation));
        if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
    }

    private static GovernancePanelCopy copy() {
        return GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
    }

    private static String primaryKey(Map<String, Object> parameters) {
        return (String) parameters.get("primaryKey");
    }

    private static JSONObject draft(Map<String, Object> parameters) {
        @SuppressWarnings("unchecked")
        var values = (Map<String, Object>) parameters.get("values");
        return values == null ? null : new JSONObject(values);
    }

    private interface SubjectReader {
        Object read(SubjectContext subject, GovernancePanelCopy copy, Map<String, Object> parameters);
    }

    private interface MemberReader {
        Object read(String domain, GovernancePanelCopy copy, Map<String, Object> parameters);
    }
}
