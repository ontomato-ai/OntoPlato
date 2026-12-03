package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.bean.workflow.StepActorPolicy;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import java.util.Objects;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Resolves the background API key for a workflow step that declares an explicit execution
 * principal in its active frozen definition.
 *
 * <p>Accepts only workflow coordinates ({@code domainId}, {@code workflowId}, {@code version},
 * {@code stepNo}) and never a caller-supplied subject or role. The platform reads the frozen
 * definition itself, verifies the declared member is still enabled in that domain, and returns the
 * member's sealed internal API key without logging it.</p>
 */
@RestController
@Owned
public class PraxisStepCredentialController {
  public static final String PATH = "/internal/praxis/step-credential";
  public static final String RUN_PATH = "/internal/praxis/run-credential";

  public record StepCredentialRequest(
      String domainId, String workflowId, Integer version, Integer stepNo) {}

  public record RunCredentialRequest(String domainId, String principal) {}

  public record StepCredentialResponse(String executionUserId, String loginCode, String apiKey) {}

  private final PraxisServiceAuthentication authentication;
  private final WorkflowService workflowService;
  private final MemberSubjectDirectory subjects;
  private final AgentExecutionIdentity executionIdentity;
  private final UserCredentials credentials;

  public PraxisStepCredentialController(
      PraxisServiceAuthentication authentication,
      WorkflowService workflowService,
      MemberSubjectDirectory subjects,
      AgentExecutionIdentity executionIdentity,
      UserCredentials credentials) {
    this.authentication = authentication;
    this.workflowService = workflowService;
    this.subjects = subjects;
    this.executionIdentity = executionIdentity;
    this.credentials = credentials;
  }

  @PostMapping(PATH)
  public StepCredentialResponse resolve(
      HttpServletRequest request, @RequestBody StepCredentialRequest body) {
    authentication.authenticate(request);
    if (body == null
        || isBlank(body.domainId())
        || isBlank(body.workflowId())
        || body.version() == null
        || body.version() < 1
        || body.stepNo() == null
        || body.stepNo() < 1) {
      throw new ResponseStatusException(
          HttpStatus.BAD_REQUEST, "domainId, workflowId, version, and stepNo are required");
    }
    String domainId = body.domainId().trim();
    String workflowId = body.workflowId().trim();
    Workflow active = workflowService.queryActiveById(workflowId, domainId);
    if (active == null || !Objects.equals(active.getVersion(), body.version())) {
      throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Active workflow revision not found");
    }
    WorkflowStep step =
        WorkflowController.workflowSteps(active).stream()
            .filter(candidate -> Objects.equals(candidate.getStepNo(), body.stepNo()))
            .findFirst()
            .orElseThrow(
                () -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Workflow step not found"));

    StepActorPolicy policy = step.getActorPolicy();
    String mode = policy == null ? StepActorPolicy.MODE_NONE : policy.getMode();
    String configured =
        policy == null || policy.getExecutionPrincipalId() == null
            ? null
            : policy.getExecutionPrincipalId().trim();
    if ((!StepActorPolicy.MODE_RULE.equals(mode) && !StepActorPolicy.MODE_AGENT.equals(mode))
        || isBlank(configured)) {
      throw new ResponseStatusException(
          HttpStatus.CONFLICT, "Workflow step declares no execution principal");
    }

    String targetUserId = resolveMemberId(domainId, configured);
    User member = executionIdentity.requireTarget(domainId, targetUserId);
    String apiKey = credentials.forOwner(domainId, member.getId());
    return new StepCredentialResponse(member.getId(), member.getLoginCode(), apiKey);
  }

  /**
   * Issues the internal Key for the subject a trusted Praxis worker must act as after a timer,
   * Agent callback, or other offline transition. Praxis supplies only the domain and subject; the
   * platform still verifies that the subject is an enabled member of that domain.
   */
  @PostMapping(RUN_PATH)
  public StepCredentialResponse runCredential(
      HttpServletRequest request, @RequestBody RunCredentialRequest body) {
    authentication.authenticate(request);
    if (body == null || isBlank(body.domainId()) || isBlank(body.principal())) {
      throw new ResponseStatusException(
          HttpStatus.BAD_REQUEST, "domainId and principal are required");
    }
    String domainId = body.domainId().trim();
    String targetUserId = resolveMemberId(domainId, body.principal().trim());
    User member = executionIdentity.requireTarget(domainId, targetUserId);
    credentials.prepareForExecutionSetting(member);
    String apiKey = credentials.forOwner(domainId, member.getId());
    return new StepCredentialResponse(member.getId(), member.getLoginCode(), apiKey);
  }

  @ExceptionHandler(AgentHttpException.class)
  public ResponseEntity<Map<String, Object>> handleAgentError(AgentHttpException error) {
    return ResponseEntity.status(error.status())
        .body(Map.of("error", Map.of("code", error.code(), "message", error.getMessage())));
  }

  private String resolveMemberId(String domainId, String reference) {
    for (MemberSubjectDirectory.Subject subject : subjects.subjectsInDomain(domainId)) {
      if (reference.equals(subject.id()) || reference.equalsIgnoreCase(subject.loginCode())) {
        return subject.id();
      }
    }
    return reference;
  }

  private static boolean isBlank(String value) {
    return value == null || value.isBlank();
  }
}
