package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService.MarketSkillAdoptInput;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService.MarketSkillDeleteInput;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService.MarketSkillSaveInput;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService.MarketSkillSaveResult;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.DeleteResult;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Internal transactional market endpoints for domain-scoped skills.
 */
@RestController
@Owned
@RequestMapping("/internal/product-storage/skills/market")
class MarketSkillController {
    static final String SKILL_LIBRARY_CHANGE = "skills.library.change";

    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final ManagementRequestAccess management;
    private final AuthorizationService authorization;
    private final GovernedProductStorageService storage;

    MarketSkillController(
            WorkbenchServiceAuthentication workbench,
            SaTokenIdentityService identity,
            ManagementRequestAccess management,
            AuthorizationService authorization,
            GovernedProductStorageService storage) {
        this.workbench = workbench;
        this.identity = identity;
        this.management = management;
        this.authorization = authorization;
        this.storage = storage;
    }

    @ManagementEndpoint(value = {MarketInstallationController.CHANGE, SKILL_LIBRARY_CHANGE}, enforced = false)
    @PostMapping("/save")
    public MarketSkillSaveResult save(HttpServletRequest request, @RequestBody MarketSkillSaveInput input) {
        if (input == null || blank(input.domainId()) || blank(input.id()) || input.definition() == null || !input.definition().isObject()) {
            throw ProductStorageTypes.badRequest("A domainId, skill id, and definition object are required.");
        }
        var subject = marketSkillActor(request, input.domainId());
        return storage.marketSaveSkill(input, subject);
    }

    @ManagementEndpoint(value = {MarketInstallationController.CHANGE, SKILL_LIBRARY_CHANGE}, enforced = false)
    @PostMapping("/delete")
    public DeleteResult delete(HttpServletRequest request, @RequestBody MarketSkillDeleteInput input) {
        if (input == null || blank(input.domainId()) || blank(input.id()) || input.instanceId() == null) {
            throw ProductStorageTypes.badRequest("A domainId, instanceId, and skill id are required.");
        }
        var subject = marketSkillActor(request, input.domainId());
        return storage.marketDeleteSkill(input, subject);
    }

    @ManagementEndpoint(value = {MarketInstallationController.CHANGE, SKILL_LIBRARY_CHANGE}, enforced = false)
    @PostMapping("/adopt")
    public Installation adopt(HttpServletRequest request, @RequestBody MarketSkillAdoptInput input) {
        if (input == null || blank(input.domainId()) || blank(input.id())) {
            throw ProductStorageTypes.badRequest("A domainId and skill id are required.");
        }
        marketSkillActor(request, input.domainId());
        return storage.marketAdoptSkill(input);
    }

    @ExceptionHandler(GovernedProductStorageService.Conflict.class)
    ResponseEntity<Map<String, Object>> storageError(GovernedProductStorageService.Conflict failure) {
        return ResponseEntity.status(failure.status).body(failure.body());
    }

    private SubjectContext marketSkillActor(HttpServletRequest request, String domainId) {
        workbench.authenticate(request);
        if (request.getHeader(PreviewExecution.HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "BUILD_TEST_UNSUPPORTED",
                    "Market management is unavailable in preview");
        }
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "A current user credential is required");
        }
        var user = management.require(MarketInstallationController.CHANGE);
        management.require(SKILL_LIBRARY_CHANGE);
        if (!domainId.equals(user.getDomainId())) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "The skill must be in your domain.");
        }
        return authorization.resolveSubject(new VerifiedIdentity(domainId, identity.workbenchSubjectId(user),
                AuthorizationService.CredentialLimit.UNRESTRICTED)).withJavaUserId(user.getId());
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }
}
