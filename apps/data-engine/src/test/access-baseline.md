# Data Engine access baseline

Captured against product sources at `6a23a640`. Run the two service-free tests from the repository root.

```sh
./mvnw -B -ntp -pl apps/data-engine -am -Dtest=DataEngineAccessBaselineTest -Dsurefire.failIfNoSpecifiedTests=false test
```

The [snapshot](resources/data-engine-endpoint-access.tsv) includes product Spring MVC mappings, explicit request conditions and shipped static files. Framework fallbacks and gateway rewrites are outside this capture. The test sends anonymous and Workbench service-token requests through the production Sa-Token filter. The handler column records registered management operations and the reviewed controller-owned credential rules. A filter pass is only admission to the handler. Query grants, the Praxis service token, per-object grants, data permission, request-specific checks and the controller-owned guard bodies are covered by their own tests and require the corresponding credential or fixture. `handler-owned` records the remaining local policies. Spring resolves the shipped page as `GET /chat.html`. The page calls `/chat`, for which there is no registered product mapping.

The Bean test checks the production Spring definitions with no active profiles and database-backed work deferred. Account and data-permission lookups use test substitutes under their production Bean names. It checks uniqueness and the absence of `@Primary` or conditional selection on the registered types. Deleting the pre-merge interfaces and the three host assembly classes is a separate merge check. Full eager startup is covered by `EnterpriseStartupAssemblyTest.fullApplicationStartsWithoutLazyBeansOrCircularReferences`, which requires a disposable pgvector PostgreSQL service.

## Existing tests whose behavior the merge must preserve

Names below are relative to the test tree in each module. Service-backed cases require CI or the specified test service.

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
- `PermissionQueryFixture` shares the DuckDB adapter with `ParameterizedRowConditionExecutionTest`. Move the fixture and its dependent tests to the host when merging.

### Workflow assignment and schedule identity

- Host: `WorkflowDaoDuckDbTest`.
- Core: `WorkflowExecutionEndpointsTest`, `WorkflowServiceImplTest`, `WorkflowPanelFormTest`, `WorkflowPendingQueryTest`, `WorkflowCountBoundaryTest`, `PraxisStepCredentialControllerTest`, `AgentExecutionSettingsTest`, `PlatformScheduleTest`, `TaskStoreHostSessionTest`, `TaskMailTest`, `TriggerExecutionTest`, `TriggerFileActionRefusalTest`, `TriggerPanelReadsTest`, `TriggerUpgradeReferencesTest`, `TriggerUpgradePostgresTest`.
- Extension: `MemberCapabilityGrantLookupTest`, `RoleCapabilityGrantTest`, `AgentExecutionPermissionTest`, `EnterpriseAgentExecutionIdentityTest`, `LegacyTriggerStagingTest`.

### Assertions tied to a removed edition seam

- `AuthorizationAccessInspectorTest.admitsWorkflowOnlyAndDistributionOnlyWhileKeepingSourcesSeparate` includes a real workflow-grant case and a case that forces the inactive edition-only bypass. The bypass asserts an allowed target and `distribution` provenance.
- `AssetLookupPostgresBoundaryTest.lookupsMapStoredRowsAndKeepDomainFiltersWithMissingTablesReturningNoAssets` includes real persistence and domain-filter checks. Its `deny` fixture separately asserts that the retired edition lookup switch suppresses queries of populated tables.
- `AssetLookupPolicyRequiredTest`, `ProductionEnvironmentLoginPolicyRequiredTest`, `EnterpriseAssetLookupAssemblyTest`, `EnterpriseProductionEnvironmentLoginAssemblyTest`, and `OssIdentityTypesAbsentTest` assert edition machinery. `KnowledgeTitlePersistenceTest` passes a caller-selected prefix. The merged implementation will own the shipped prefix.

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

## Configuration resource

The packaged `datarag-enterprise.properties` can be shadowed by a same-name site file. The container and offline upgrade classpaths start with the site configuration directory, and default-file synchronization keeps extra files. A Spring 6.2.7 probe with temporary inputs selected the site resource when present and the JAR otherwise. The deployment repository and default sync inputs contain no direct reference to the file name. Actual site usage has not been checked.
