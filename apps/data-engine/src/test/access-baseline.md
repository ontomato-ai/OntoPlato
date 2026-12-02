# Data Engine access baseline

The pre-merge snapshot was generated against product sources at `6a23a640` and committed in `ad3d1bc`. Run the two service-free tests from the repository root.

```sh
./mvnw -B -ntp -pl apps/data-engine -am -Dtest=DataEngineAccessBaselineTest -Dsurefire.failIfNoSpecifiedTests=false test
```

The [snapshot](resources/data-engine-endpoint-access.tsv) includes product Spring MVC mappings, explicit request conditions and shipped static files. Framework fallbacks and gateway rewrites are outside this capture. The test sends anonymous and Workbench service-token requests through the production Sa-Token filter. The handler column records registered management operations and the reviewed controller-owned credential rules. A filter pass is only admission to the handler. Query grants, the Praxis service token, per-object grants, data permission, request-specific checks and the controller-owned guard bodies are covered by their own tests and require the corresponding credential or fixture. `handler-owned` records the remaining local policies. Spring resolved the retired page as `GET /chat.html`. Removing that file subtracts one snapshot row, from 433 to 432. The retired page called `/chat`, which had no registered product mapping.

The Bean test checks the production Spring definitions with no active profiles and database-backed work deferred. Account and data-permission lookups use test substitutes under their production Bean names. It checks uniqueness and the absence of `@Primary` or conditional selection on the registered types. The post-merge check counts the surviving concrete Beans. The release-only interfaces and the three host assembly classes have been removed. Full eager startup is covered by `DataEngineStartupAssemblyTest.fullApplicationStartsWithoutLazyBeansOrCircularReferences`, which requires a disposable pgvector PostgreSQL service.

## Existing tests whose behavior the merge must preserve

Names and locations below describe the pre-merge tree. Service-backed cases require CI or the specified test service.

### Login, accounts and identity

- Host: `EnterpriseStartupAssemblyTest`.
- Core: `InternalDomainControllerTest`, `PrincipalDirectoryControllerTest`, `GovernanceDirectoryControllerTest`, `OntologyUserProvenanceReadsTest`, `QueryGrantScopeTest`, `OntologyAgentAccessTest`, `AgentClassScopeReadBoundaryTest`, `QueryRuntimeBoundaryTest`.
- Extension: `ApiKeyLoginTest`, `ServiceTokenLoginTest`, `SessionRestartTest`, `InternalApiKeyTest`, `CredentialDeliveryTest`, `DataGovernanceSsoSvcTest`, `ExternalIdentityAndTicketFlowTest`, `IdentityPluginAdminControllerTest`, `IdentityPluginRegistryTest`, `DirectorySyncEngineTest`, `NotPermissionExceptionHandlerTest`, `EnterpriseAuthCryptoTest`, `ProductionLoginCipherTest`, `SuperAdminSeedTest`, `PlatformIdentityIntegrationTest`, `DomainIdentityContractTest`, `DomainAdminPermissionTest`, `DomainListWithAdminsTest`, `DomainSvcListIdsTest`, `GlobalAccountDeletionTest`, `MemberApiBatchTest`, `MemberPrincipalDirectoryTest`, `MemberSubjectDirectoryTest`, `QueryIdentityBoundaryTest`, `AuthorizationCacheTest`, `LegacyAdministratorRoleMergeTest`.

### Object, application and management authorization

- Core: `AuthorizationServiceTest`, `AuthorizationPoliciesTest`, `AuthorizationAccessInspectorTest`, `AuthorizationPolicyGovernanceControllerTest`, `ObjectAuthorizationControllerTest`, `DraftAuthorIdentityTest`, `EntryDependencyChangesTest`, `ManagementOperationsCatalogTest`, `WorkbenchManagementControllerTest`, `WorkbenchPanelReadsTest`, `WorkbenchPanelReadExecutorTest`, `ApplicationCatalogEntryMenuTest`, `ApplicationCatalogParityTest`, `ApplicationCatalogReconciliationTest`, `ApplicationEntryEventsTest`, `ApplicationIconTest`, `ApplicationStandaloneToggleTest`, `PublishedAgentPresetsControllerTest`, `ActionAuthorizationParityTest`, `ActionGrantGuardTest`, `ActionRefusalTest`, `ActionRuntimeGrantBoundaryTest`, `ActionTrialServiceTest`, `ActionWriteScopeFreezeTest`, `ActionFunctionAdmissionTest`, `ActionFileUploadGuardTest`, `ActionFileUploadEndpointTest`, `WriteClassScopeTest`, `WriteWhereBoundaryTest`, `PreviewBusinessWriteBoundaryTest`, `SandboxPermissionServiceTest`, `SandboxAuthoringCapabilityTest`, `GenerationSandboxScopeTest`, `CaseExecutionGuardTest`.
- Extension: `ManagementRequestAccessTest`, `JdbcAuthorizationStoreTest`, `DomainDefaultObjectGrantsTest`, `EntryDependencyPublicationTest`, `LegacyAuthorizationUpgradeTest`, `PresetAgentRolePoliciesTest`, `ProductApplicationAccessTest`, `ApplicationRegistryBuiltinEntriesTest`, `MemberPermissionPolicyDirectoryTest`, `PermissionPolicyGovernancePanelSvcTest`, `RoleAndUserGovernancePanelTest`, `UserPanelReadsTest`, `GovernancePanelControllerTest`, `GovernancePanelReadsTest`, `GovernanceCountPanelReadsTest`, `FunctionExplanationBackfillControllerTest`, `DomainConfigControllerTest`, `DomainConfigImportServicePostgresTest`, `DomainDeletionPostgresTest`.

### Data permission, row filtering and column masking

- Core: `QueryPermissionPolicyTest`, `FieldPermissionTest`, `SubjectValueResolverTest`, `LiveInstanceGraphPermissionsTest`, `UnifiedQueryEntryContractTest`, `JSONRuleDaoRetiredPermissionFieldTest`.
- Extension: `AccountFieldRowPermissionContractTest`, `ParameterizedRowConditionExecutionTest`, `RowConditionInMergeTest`, `ThreeOneRowConditionVectorsTest`, `MissingClassPermissionTest`, `OrganizationRelativeScopeTest`, `OrganizationPermissionContractTest`, `OrganizationPermissionUpgradeTest`, `OrganizationMembershipTest`, `MemberOrganizationDirectoryTest`, `PermissionAttributeImportTest`, `RoleAndPolicyStoredValidationTest`, `SchemaImportAuthorizationTest`.
- `PermissionQueryFixture` shares the DuckDB adapter with `ParameterizedRowConditionExecutionTest`. The fixture, its dependent tests and their shared fixtures now live with the host tests.

### Workflow assignment and schedule identity

- Host: `WorkflowDaoDuckDbTest`.
- Core: `WorkflowExecutionEndpointsTest`, `WorkflowServiceImplTest`, `WorkflowPanelFormTest`, `WorkflowPendingQueryTest`, `WorkflowCountBoundaryTest`, `PraxisStepCredentialControllerTest`, `AgentExecutionSettingsTest`, `PlatformScheduleTest`, `TaskStoreHostSessionTest`, `TaskMailTest`, `TriggerExecutionTest`, `TriggerFileActionRefusalTest`, `TriggerPanelReadsTest`, `TriggerUpgradeReferencesTest`, `TriggerUpgradePostgresTest`.
- Extension: `MemberCapabilityGrantLookupTest`, `RoleCapabilityGrantTest`, `AgentExecutionPermissionTest`, `EnterpriseAgentExecutionIdentityTest`, `LegacyTriggerStagingTest`.

### Assertions removed with edition machinery

| Test | Retired fixture or contract |
| --- | --- |
| `AuthorizationAccessInspectorTest.explainsEntryOwnershipDistributionAndPoliciesUsingInspectedSubject` | `entryEntitlement` and `objectEntitlement` set true. The ownership and policy provenance remain asserted. |
| `AuthorizationAccessInspectorTest.admitsWorkflowOnlyAndDistributionOnlyWhileKeepingSourcesSeparate` | `unrestrictedStandaloneActions` set true. The workflow admission and provenance assertions remain. |
| `AuthorizationServiceTest.agentsResolveEachVerbFromObjectGrantsAndEditionEntitlements` | `domainWideObjectEntitlement` set true. The real per-verb object grant checks remain. |
| `AuthorizationPolicyGovernanceControllerTest.returnsDomainEntryRootsAndPublishedActionAndWorkflowFacts` | `entryEntitlement` set true. The remaining entry, role, grant, and workflow assertions remain. |
| `AssetLookupPostgresBoundaryTest.lookupsMapStoredRowsAndKeepDomainFiltersWithMissingTablesReturningNoAssets` | The test forces the lookup policy to deny reads of populated tables. The persistence, domain-filter, and missing-table assertions remain. |
| `AssetLookupPolicyRequiredTest`, `EnterpriseAssetLookupAssemblyTest`, `ProductionEnvironmentLoginPolicyRequiredTest`, `OssIdentityTypesAbsentTest` | The tests exercise retired edition-specific startup wiring. |
| `EnterpriseProductionEnvironmentLoginAssemblyTest` | The singleton assertion targets the removed login-policy Bean. The outbound HTTP login and refusal assertions remain in `ProductionEnvironmentLoginTest`. |
| `EnterpriseSandboxCleanupTest` | Checks the SSO wrapper type. The merged test checks `SSOProps` and preserves the sandbox assertions. |
| `KnowledgeTitlePersistenceTest` | The fixture selected an English title prefix. The title assertions now check the shipped prefix, with the persistence assertions unchanged. |

Tests that used edition hooks to arrange ordinary product behavior now use the corresponding application entry grants, object grants or management policies. The list-query budget test uses the action authorization decision as its test boundary and retains the original budget assertions. The function publication test supplies a real audience and retains both the draft and publication assertions. The fixed-product access case still asserts the existing `distribution` wire source for an allowed fixed product.

## Rename inventory

| Before | Proposed name or destination |
| --- | --- |
| `EnterpriseAuthorizationSubjects` | `AuthorizationSubjects` after removing the interface |
| `EnterpriseApplicationAccess` | `ApplicationAccess` after removing the interface |
| `EnterpriseScheduleIdentity` | `ScheduleIdentity` after removing the interface |
| `EnterpriseAgentExecutionIdentity` | `AgentExecutionIdentity` after removing the interface |
| `EnterpriseAuthCrypto` | `AuthCrypto` |
| `EnterpriseAuthExceptionHandler` | `AuthExceptionHandler` |
| `DomainEnterpriseController` | Fold `listWithAdmins` into `DomainController` |
| `io.ontomato.dataengine.applications.enterprise` | Move `ApplicationEntryController` into `io.ontomato.dataengine.applications` |
| `EnterpriseIdentityRuntimeSettings` | Remove the wrapper and inject `SSOProps` |
| `EnterpriseAssetLookupAssembly`, `EnterpriseKnowledgeTitleAssembly`, `EnterpriseProductionEnvironmentLoginAssembly` | Remove the assembly classes and retain the shipped choices in the owning code |
| `EnterpriseAgentExecutionIdentityTest`, `EnterpriseAuthCryptoTest` | Rename with their types |
| `EnterpriseStartupAssemblyTest`, `EnterpriseDataAdapterAssemblyTest`, `EnterpriseLangResourcesTest`, `EnterpriseSandboxCleanupTest`, `BussinessKnowledgeFormEnterpriseTest` | Drop the edition label |

The deployment tools call these six fully qualified names.

- `io.ontomato.dataengine.RAGMain`
- `io.ontomato.dataengine.migration.OfflineDataEngineMigration`
- `io.ontomato.dataengine.service.authorization.LegacyAuthorizationUpgrade`
- `io.ontomato.dataengine.service.sys.LegacyAdministratorRoleMerge`
- `io.ontomato.dataengine.schedules.LegacyTriggerStaging`
- `io.ontomato.dataengine.schedules.TriggerUpgrade`

`TriggerUpgrade check|apply [enterprise]` preserves the deployed invocation. The baseline already uses the single product database selection from PR #39.

## Site-overridable configuration filename

The shipped filename `datarag-enterprise.properties` is preserved as a runtime exception. The container and offline upgrade classpaths start with `/deploy/conf:/app/lib/*:/opt/datarag/lib/*`, and the Compose file mounts site `backend_data` on `/deploy`. `ProductFileSync` keeps extra files. A Spring 6.2.7 probe with temporary inputs selected the site resource when present and the JAR otherwise. The deployment repository and default sync inputs contain no direct reference to the file name. Actual site usage has not been checked.

## Merge checks

| Seam | Product implementation after merge |
| --- | --- |
| Request identity | `SaTokenIdentityService` directly owns signed-in and API key identity and the Workbench subject ID. |
| Data permission lookup | `UserPermissionSvc` exposes data permissions and retains its Sa-Token contract. |
| Domain lifecycle | `DomainSvcImpl` serves the domain lifecycle and `listWithAdmins` under `DomainController`. |
| Authorization subjects | `AuthorizationSubjects` resolves roles and organization roots directly. The five edition entitlement methods have been removed. |
| Authorization storage and first publication | `JdbcAuthorizationStore` owns persistence. `AuthorizationPolicies` requires the first publication audience. |
| Preset agent role grants | `PresetAgentPolicies` calls `PresetAgentRolePolicies` directly. |
| Action and workflow step grants | `MemberCapabilityGrantLookup` owns admission, target constraints and step data. |
| Grant catalogue | `MemberCapabilityGrantQuery` owns current role grants, step links and counts. |
| Platform access catalogue | `MemberPlatformAccessQuery` owns role and policy lookups. |
| Workflow assignment | `MemberAssignmentAuthority` decides from the same organization facts. |
| Workflow grant writes | `MemberWorkflowGrantSink` grants and revokes by workflow revision. Lifecycle event persistence stays in `WorkflowDao`. |
| Account and role directory | `MemberPrincipalDirectory` serves domain member and role lookup. |
| Subject candidates | `MemberSubjectDirectory` serves domain subjects and member identities. |
| Subject attributes | `MemberSubjectAttributeLookup` serves account fields and organizational scope. Account fields are validated against its product list. |
| Organization directory | `MemberOrganizationDirectory` serves units, positions, members and grant links. |
| Permission policy directory | `MemberPermissionPolicyDirectory` serves policy catalogue and links. |
| Action identity snapshots | `MemberIdentitySnapshotLookup` captures the effective account, domain member and roles. |
| Agent execution identity | `AgentExecutionIdentity` retains the user and API key paths and target membership checks. |
| Schedule and credential identity | `ScheduleIdentity` owns both the verified member and the credential used in background work. |
| Schema import | `SchemaPermissionServiceImpl` prepares and records import permission. |
| First database administrator | `SuperAdminSeedImpl` is invoked directly after table creation. |
| Runtime SSO settings | `BusinessConfigServiceImpl` reads `SSOProps` directly. |
| Application access | `ApplicationAccess` uses the same application registry, credential logic, and entry policies. |
| Action and metric table lookup | The DAOs issue their existing queries directly and retain independent input and domain checks. |
| Untitled knowledge | `KnowledgeServiceImpl` uses the shipped `业务知识` prefix. |
| Production login | `EnvServiceImpl` follows the configured credential flow directly. |
| Spring authentication | The filter, interceptor, exception handlers and JDBC configuration are loaded from the unified package. |
| Maven and image staging | `data-engine-app` depends on `data-engine-core` and the same built-in adapters, including M3. |
| Defaults, language and prompts | One defaults directory keeps the shipped knowledge tags, eight language packs and both prompt languages. |
| JDBC registration and migrations | Spring registers the same DAO and migration classes. Existing deployment main classes and arguments are unchanged. |
| Management operation registration | Existing controllers continue to contribute the same operation IDs and policies. |
| External contracts | The identity JAR SPI, adapter SPI version 1 and core Maven coordinate, panel batch-read protocol, and application declarations and SDK remain in use. |

The ESLint edit drops the obsolete Java module's ignore entry. The previous core/extension import restrictions were already absent on the merge base.
