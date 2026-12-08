package io.ontomato.dataengine.controller;

import com.fasterxml.jackson.annotation.JsonAnySetter;
import io.ontomato.dataengine.bean.workflow.StepActorPolicy;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.PraxisCallerRegistrations;
import io.ontomato.dataengine.service.identity.PraxisCallerRegistrations.Coordinate;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identity.UserCredentials;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Resolves the background API key for a workflow step that declares an explicit execution
 * principal in its published frozen definition.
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
  public static final String REGISTRATION_PATH = "/internal/praxis/caller-registration";

  public record StepCredentialRequest(
      String domainId, String workflowId, Integer version, Integer stepNo, String nodeId, String purpose) {
    @JsonAnySetter
    public void rejectUnknownProperty(String name, Object value) {
      throw new IllegalArgumentException("Unexpected step credential field: " + name);
    }
  }

  public record RunCredentialRequest(
      String domainId, UUID runId, UUID workItemId, UUID mailboxItemId, String purpose) {
    @JsonAnySetter
    public void rejectUnknownProperty(String name, Object value) {
      throw new IllegalArgumentException("Unexpected run credential field: " + name);
    }
  }

  public record RegistrationRequest(UUID runId, UUID workItemId, UUID mailboxItemId) {
    @JsonAnySetter
    public void rejectUnknownProperty(String name, Object value) {
      throw new IllegalArgumentException("Unexpected registration field: " + name);
    }
  }

  public record StepCredentialResponse(String executionUserId, String loginCode, String apiKey) {}

  private final PraxisServiceAuthentication authentication;
  private final WorkflowDao workflows;
  private final MemberSubjectDirectory subjects;
  private final AgentExecutionIdentity executionIdentity;
  private final UserCredentials credentials;
  private final SaTokenIdentityService identity;
  private final PraxisCallerRegistrations registrations;
  private final TaskStore triggers;

  public PraxisStepCredentialController(
      PraxisServiceAuthentication authentication,
      WorkflowDao workflows,
      MemberSubjectDirectory subjects,
      AgentExecutionIdentity executionIdentity,
      UserCredentials credentials,
      SaTokenIdentityService identity,
      PraxisCallerRegistrations registrations,
      TaskStore triggers) {
    this.authentication = authentication;
    this.workflows = workflows;
    this.subjects = subjects;
    this.executionIdentity = executionIdentity;
    this.credentials = credentials;
    this.identity = identity;
    this.registrations = registrations;
    this.triggers = triggers;
  }

  @PostMapping(PATH)
  public StepCredentialResponse resolve(
      HttpServletRequest request, @RequestBody StepCredentialRequest body) {
    authentication.authenticate(request);
    if (isBlank(body.domainId()) || isBlank(body.workflowId()) || body.version() == null
        || body.version() < 1 || (body.stepNo() == null) == isBlank(body.nodeId())
        || (body.stepNo() != null && body.stepNo() < 1)
        || (body.purpose() != null && !"execution".equals(body.purpose()))) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
          "A workflow version and either a node ID or a step number are required");
    }
    String domain = body.domainId();
    WorkflowStep step = workflows.queryPublishedSteps(body.workflowId(), domain, body.version()).stream()
        .filter(candidate -> body.stepNo() != null
            ? body.stepNo().equals(candidate.getStepNo())
            : body.nodeId().equals(candidate.getNodeId()))
        .findFirst().orElseThrow(() ->
            new ResponseStatusException(HttpStatus.NOT_FOUND, "Published workflow step not found"));
    String configured = "execution".equals(body.purpose()) ? step.getExecutor()
        : selectorMember(step);
    if (isBlank(configured) || ("execution".equals(body.purpose()) && "requester".equals(configured))) {
      throw new ResponseStatusException(HttpStatus.CONFLICT, "Published workflow step declares no execution member");
    }
    return issue(domain, resolveMemberId(domain, configured.trim()));
  }

  private static String selectorMember(WorkflowStep step) {
    if (step.getNodeId() != null) return step.getSelectorExecutionPrincipal();
    StepActorPolicy policy = step.getActorPolicy();
    if (policy != null && (StepActorPolicy.MODE_RULE.equals(policy.getMode())
        || StepActorPolicy.MODE_AGENT.equals(policy.getMode()))) {
      return policy.getExecutionPrincipalId();
    }
    return null;
  }

  @PostMapping(RUN_PATH)
  public StepCredentialResponse runCredential(
      HttpServletRequest request, @RequestBody RunCredentialRequest body) {
    authentication.authenticate(request);
    String domain = body.domainId();
    Coordinate coordinate = coordinate(body.runId(), body.workItemId(), body.mailboxItemId());
    boolean mailbox = coordinate.mailboxItemId() != null;
    boolean runOnly = !mailbox && coordinate.workItemId() == null;
    if (isBlank(domain) || (runOnly && !java.util.Set.of("requester", "triggerExecutor", "system")
        .contains(body.purpose() == null ? "" : body.purpose())) || (!runOnly && body.purpose() != null)) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid credential coordinates or purpose");
    }
    if (runOnly || mailbox) {
      var spawned = triggers.praxisRun(domain, mailbox ? coordinate.mailboxItemId() : coordinate.runId(), mailbox);
      if (spawned.isPresent()) {
        var snapshot = spawned.get().snapshot();
        String member = mailbox ? snapshot.definition().agentMailboxIdentity(snapshot.executorId()).executeAs()
            : snapshot.executorId();
        return issue(domain, member);
      }
      if ("triggerExecutor".equals(body.purpose())) {
        throw new AgentHttpException(403, "PRAXIS_TRIGGER_NOT_RECORDED", "The platform has no trigger dispatch for this Run");
      }
    }
    return issue(domain, registrations.requireOwner(domain, coordinate));
  }

  @PostMapping(REGISTRATION_PATH)
  @ResponseStatus(HttpStatus.NO_CONTENT)
  public void register(HttpServletRequest request, @RequestBody RegistrationRequest body) {
    authentication.authenticate(request);
    var caller = identity.getCurrentUser();
    if (caller == null || caller.getDomainId() == null) {
      throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "A current domain member is required");
    }
    identity.getCurrentCredentialExpiresAt();
    var member = executionIdentity.requireTarget(caller.getDomainId(), caller.getId());
    registrations.register(member, coordinate(body.runId(), body.workItemId(), body.mailboxItemId()));
  }

  @DeleteMapping(REGISTRATION_PATH)
  @ResponseStatus(HttpStatus.NO_CONTENT)
  public void closeRegistration(HttpServletRequest request, @RequestBody RunCredentialRequest body) {
    authentication.authenticate(request);
    Coordinate coordinate = coordinate(body.runId(), body.workItemId(), body.mailboxItemId());
    if (isBlank(body.domainId()) || coordinate.workItemId() != null || body.purpose() != null) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A domain and terminal execution coordinate are required");
    }
    if (coordinate.runId() != null) registrations.removeRun(body.domainId(), coordinate.runId());
    else registrations.removeMailboxItem(body.domainId(), coordinate.mailboxItemId());
  }

  private static Coordinate coordinate(UUID run, UUID workItem, UUID mailboxItem) {
    if ((run == null) == (mailboxItem == null) || (workItem != null && run == null)) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A Run or mailbox item coordinate is required");
    }
    return new Coordinate(run, workItem, mailboxItem);
  }

  private StepCredentialResponse issue(String domain, String userId) {
    User member = executionIdentity.requireTarget(domain, userId);
    return new StepCredentialResponse(member.getId(), member.getLoginCode(), credentials.forOwner(domain, member.getId()));
  }

  @ExceptionHandler(HttpMessageNotReadableException.class)
  public ResponseEntity<Map<String, String>> invalidCoordinate() {
    return ResponseEntity.badRequest().body(Map.of("message", "Invalid Praxis credential coordinates"));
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
