package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.annotation.JsonAnySetter;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.WorkflowStartAuthorization;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Service-authenticated workflow authorization and candidate resolution endpoints for Praxis.
 *
 * <p>Accepts only workflow coordinates and verified runtime identity facts so Praxis resolves
 * next-node candidates and start admission under service identity without borrowing an operator's
 * member-directory permissions.</p>
 */
@RestController
@Owned
public class PraxisWorkflowController {
  public static final String STEP_CANDIDATES_PATH = "/internal/praxis/step-candidates";
  public static final String CAN_START_PATH = "/internal/praxis/can-start";

  public record StepCandidatesRequest(
      String domainId, String workflowId, Integer version, Integer stepNo, String nodeId) {
    @JsonAnySetter
    public void rejectUnknownProperty(String name, Object value) {
      throw new IllegalArgumentException("Unexpected step candidates field: " + name);
    }
  }

  public record CanStartRequest(String domainId, String workflowId, Integer version, String userId) {
    @JsonAnySetter
    public void rejectUnknownProperty(String name, Object value) {
      throw new IllegalArgumentException("Unexpected workflow start field: " + name);
    }
  }

  public record Candidate(String id, String loginCode, String displayName) {}

  public record StepCandidatesResponse(
      String workflowId,
      int version,
      int stepNo,
      String nodeId,
      String eligibleKind,
      String roleCode,
      String principal,
      boolean degraded,
      List<Candidate> candidates) {}

  private record ResolvedNode(int stepNo, String nodeId, String eligibleKind, String roleCode, String principal) {}

  private final PraxisServiceAuthentication authentication;
  private final WorkflowService workflowService;
  private final MemberSubjectDirectory subjects;
  private final SysRoleDao roleDao;
  private final ObjectPermissionService objectPermissions;
  private final WorkflowStartAuthorization workflowStart;

  public PraxisWorkflowController(
      PraxisServiceAuthentication authentication,
      WorkflowService workflowService,
      MemberSubjectDirectory subjects,
      SysRoleDao roleDao,
      ObjectPermissionService objectPermissions,
      WorkflowStartAuthorization workflowStart) {
    this.authentication = authentication;
    this.workflowService = workflowService;
    this.subjects = subjects;
    this.roleDao = roleDao;
    this.objectPermissions = objectPermissions;
    this.workflowStart = workflowStart;
  }

  @PostMapping(STEP_CANDIDATES_PATH)
  public StepCandidatesResponse stepCandidates(
      HttpServletRequest request, @RequestBody StepCandidatesRequest body) {
    authentication.authenticate(request);
    if (body == null || isBlank(body.domainId()) || isBlank(body.workflowId())
        || body.version() == null || body.version() < 1
        || (body.stepNo() == null) == isBlank(body.nodeId())
        || (body.stepNo() != null && body.stepNo() < 1)) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
          "domainId, workflowId, version, and either stepNo or nodeId are required");
    }
    String domainId = body.domainId().trim();
    Workflow active = requireActiveRevision(body.workflowId().trim(), domainId, body.version());
    ResolvedNode target = resolveNode(active, body.stepNo(), body.nodeId());

    List<MemberSubjectDirectory.MemberIdentity> activeMembers = subjects.activeMemberIdentitiesInDomain(domainId);
    boolean degraded = activeMembers.isEmpty();
    List<Candidate> candidates = degraded ? List.of() : resolveCandidates(domainId, target, activeMembers);
    return new StepCandidatesResponse(
        active.getId(),
        active.getVersion(),
        target.stepNo(),
        target.nodeId(),
        target.eligibleKind(),
        target.roleCode(),
        target.principal(),
        degraded,
        candidates);
  }

  @PostMapping(CAN_START_PATH)
  public ResponseEntity<Map<String, Object>> canStart(
      HttpServletRequest request, @RequestBody CanStartRequest body) {
    authentication.authenticate(request);
    if (body == null || isBlank(body.domainId()) || isBlank(body.workflowId())
        || body.version() == null || body.version() < 1 || isBlank(body.userId())) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
          "domainId, workflowId, version, and userId are required");
    }
    String domainId = body.domainId().trim();
    Workflow active = requireActiveRevision(body.workflowId().trim(), domainId, body.version());
    String locale = request.getHeader("Accept-Language");
    if (isBlank(locale)) {
      locale = LocaleContextHolder.getLocale().toLanguageTag();
    }
    var decision = workflowStart.decide(body.userId().trim(), active, locale);
    if (decision.allowed()) {
      return ResponseEntity.ok(Map.of("allowed", true));
    }
    return ResponseEntity.status(HttpStatus.FORBIDDEN).body(Map.of(
        "allowed", false,
        "error", Map.of("code", decision.code(), "message", decision.reason())));
  }

  private Workflow requireActiveRevision(String workflowId, String domainId, int version) {
    Workflow active = workflowService.queryActiveById(workflowId, domainId);
    if (active == null || !Objects.equals(active.getVersion(), version)) {
      throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Active workflow revision not found");
    }
    return active;
  }

  private static ResolvedNode resolveNode(Workflow active, Integer stepNo, String nodeId) {
    JSONObject definition = active.getDefinition();
    JSONArray nodes = definition == null ? null : definition.getJSONArray("nodes");
    if (nodes != null && !nodes.isEmpty()) {
      int matchedIndex = -1;
      JSONObject matchedNode = null;
      if (nodeId != null && !nodeId.isBlank()) {
        String wanted = nodeId.trim();
        for (int i = 0; i < nodes.size(); i++) {
          JSONObject candidate = nodes.getJSONObject(i);
          if (candidate != null && wanted.equals(candidate.getString("id"))) {
            matchedIndex = i;
            matchedNode = candidate;
            break;
          }
        }
      } else if (stepNo != null && stepNo >= 1 && stepNo <= nodes.size()) {
        matchedIndex = stepNo - 1;
        matchedNode = nodes.getJSONObject(matchedIndex);
      }
      if (matchedNode == null) {
        throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Workflow step not found");
      }
      return parseCanonicalNode(matchedIndex + 1, matchedNode);
    }

    List<WorkflowStep> steps = active.getSteps() == null ? List.of() : active.getSteps();
    WorkflowStep step = steps.stream()
        .filter(candidate -> stepNo != null
            ? Objects.equals(candidate.getStepNo(), stepNo)
            : nodeId != null && nodeId.trim().equals(candidate.getNodeId()))
        .findFirst()
        .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Workflow step not found"));
    String roleCode = trimToNull(step.getRoleCode());
    return new ResolvedNode(
        step.getStepNo() == null ? 0 : step.getStepNo(),
        step.getNodeId(),
        roleCode != null ? "role" : "any",
        roleCode,
        null);
  }

  private static ResolvedNode parseCanonicalNode(int stepNo, JSONObject node) {
    String id = node.getString("id");
    JSONObject authorization = node.getJSONObject("authorization");
    String authRole = authorization == null ? null : trimToNull(authorization.getString("roleCode"));
    JSONObject actor = node.getJSONObject("actor");
    JSONObject eligible = actor == null ? null : actor.getJSONObject("eligible");
    if (eligible != null) {
      String kind = trimToNull(eligible.getString("kind"));
      if ("principal".equals(kind)) {
        return new ResolvedNode(stepNo, id, "principal", null, trimToNull(eligible.getString("id")));
      }
      if ("role".equals(kind)) {
        String roleCode = trimToNull(eligible.getString("roleCode"));
        return new ResolvedNode(stepNo, id, "role", roleCode != null ? roleCode : authRole, null);
      }
      if ("any".equals(kind)) {
        return new ResolvedNode(stepNo, id, "any", null, null);
      }
      if (kind != null) {
        return new ResolvedNode(stepNo, id, kind, null, null);
      }
    }
    return new ResolvedNode(stepNo, id, authRole != null ? "role" : "none", authRole, null);
  }

  private List<Candidate> resolveCandidates(
      String domainId, ResolvedNode target, List<MemberSubjectDirectory.MemberIdentity> activeMembers) {
    return switch (target.eligibleKind()) {
      case "principal" -> {
        String expected = target.principal();
        if (expected == null) yield List.of();
        for (var member : activeMembers) {
          if (expected.equals(member.id())) {
            yield List.of(toCandidate(member));
          }
        }
        List<Candidate> byLogin = activeMembers.stream()
            .filter(member -> member.loginCode() != null && expected.equalsIgnoreCase(member.loginCode()))
            .map(PraxisWorkflowController::toCandidate)
            .toList();
        yield byLogin.size() == 1 ? byLogin : List.of();
      }
      case "role" -> {
        String roleCode = target.roleCode();
        if (roleCode == null) yield List.of();
        List<SysRole> domainRoles = roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
            .filter(role -> Objects.equals(domainId, role.getDomainId()))
            .filter(role -> role.getRoleName() != null && role.getId() != null)
            .toList();
        Set<String> matchingRoleIds = domainRoles.stream()
            .filter(role -> role.getRoleName().trim().equals(roleCode))
            .map(SysRole::getId)
            .collect(Collectors.toSet());
        if (matchingRoleIds.isEmpty()) {
          List<SysRole> folded = domainRoles.stream()
              .filter(role -> role.getRoleName().trim().equalsIgnoreCase(roleCode))
              .toList();
          long distinctNames = folded.stream().map(role -> role.getRoleName().trim()).distinct().count();
          if (distinctNames == 1) {
            matchingRoleIds = folded.stream().map(SysRole::getId).collect(Collectors.toSet());
          }
        }
        if (matchingRoleIds.isEmpty()) yield List.of();
        Set<String> effectiveMemberIds = objectPermissions.effectiveUsersByRole(domainId, matchingRoleIds)
            .values().stream()
            .flatMap(Set::stream)
            .collect(Collectors.toSet());
        yield activeMembers.stream()
            .filter(member -> effectiveMemberIds.contains(member.id()))
            .map(PraxisWorkflowController::toCandidate)
            .toList();
      }
      case "any" -> activeMembers.stream().map(PraxisWorkflowController::toCandidate).toList();
      default -> List.of();
    };
  }

  private static Candidate toCandidate(MemberSubjectDirectory.MemberIdentity member) {
    return new Candidate(member.id(), member.loginCode(), member.displayName());
  }

  @ExceptionHandler(OwnerRefusal.class)
  public ResponseEntity<Map<String, Object>> ownerRefusal(OwnerRefusal refusal) {
    return ResponseEntity.status(HttpStatus.FORBIDDEN).body(Map.of(
        "allowed", false,
        "error", Map.of(
            "code", refusal.code() == null ? WorkflowStartAuthorization.FORBIDDEN_CODE : refusal.code(),
            "message", refusal.getMessage() == null ? "Forbidden" : refusal.getMessage())));
  }

  @ExceptionHandler(HttpMessageNotReadableException.class)
  public ResponseEntity<Map<String, String>> invalidRequest() {
    return ResponseEntity.badRequest().body(Map.of("message", "Invalid Praxis workflow request"));
  }

  private static boolean isBlank(String value) {
    return value == null || value.isBlank();
  }

  private static String trimToNull(String value) {
    if (value == null) return null;
    String trimmed = value.trim();
    return trimmed.isEmpty() ? null : trimmed;
  }
}
