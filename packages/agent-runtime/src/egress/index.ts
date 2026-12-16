export { EgressCertificateAuthority, type LeafCredentials } from "./ca";
export {
  classifyIpAddress,
  defaultHostResolver,
  detectDeploymentContainerSubnets,
  extractInterfaceSubnets,
  normalizeProtectedSubnets,
  validateAndResolveEgressTarget,
  type ContainerNetworkDetectionDeps,
  type HostResolver,
  type IpClassification,
  type ResolvedAddress,
  type TargetValidationResult,
} from "./network-guard";
export { egressAskQuestion, egressDenialMessage, egressSettlementNotice } from "./messages";
export { RuntimeEgressStore, type NewEgressRecord } from "./store";
export {
  EgressApprovalCoordinator,
  type EgressApprovalAnswerResult,
  type EgressApprovalChannelBridge,
  type EgressApprovalOutcome,
  type EgressApprovalRequest,
  type EgressApprovalTarget,
} from "./approvals";
export {
  SandboxEgressProxy,
  egressCaEnvironment,
  egressEnvironment,
  egressProxyEnvironment,
  type EgressContextResolver,
  type EgressInteractiveContext,
  type EgressRequestContext,
  type SandboxEgressProxyOptions,
} from "./proxy";
