<script setup lang="ts">
import { computed, inject, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElButton } from "element-plus/es/components/button/index";
import { ElCheckbox } from "element-plus/es/components/checkbox/index";
import { ElDialog } from "element-plus/es/components/dialog/index";
import { ElInput } from "element-plus/es/components/input/index";
import { ElOption, ElSelect } from "element-plus/es/components/select/index";
import { ElTag } from "element-plus/es/components/tag/index";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type {
  ObjectCoauthorUpdateInput,
  ObjectPermissionChangeInput,
  ObjectPermissionDetail,
  ObjectPermissionGrantScope,
  ObjectPermissionGrantSourceRow,
} from "@ontomato/contracts/object-policy-access";
import type { PanelOptionList } from "@ontomato/contracts/panel-projection";

type ObjectPermissionPolicyGrantRow = ObjectPermissionDetail["policies"][number];
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import { DataState, type DataStateResult } from "@ontomato/foundation-ui/data-state";
import { panelAddress } from "@ontomato/contracts/panel-host";
import { panelContextKey, projectionKey } from "@ontomato/panel-runtime/core/context";
import {
  panelMemberKey, useMemberData, useMemberOutput, useMemberRead, useMemberRefresh,
} from "@ontomato/panel-runtime/core/member";
import { useDataStateLabels } from "@ontomato/panel-runtime/core/data-state-labels";
import { useOperationRunner, type OperationOutcome } from "@ontomato/panel-runtime/core/operation-dispatch";

const DEFAULT_POLICY_DETAIL_PATH = "/permissions/policies/detail";

/**
 * Unified "Permissions" tab for every governable object detail panel.
 *
 * Reads the authorization owner's `ObjectPermissionDetail` (`data.detail`) and applies mutations through
 * `operations.change` (`permissionPolicies.changeObjectPermission`). All vocabulary, levels, scopes, and
 * user-visible strings come directly from the owner's response so every object page shares one view and wording.
 */
const props = withDefaults(
  defineProps<{
    /** Direct detail payload for standalone usage outside `data.detail` binding. */
    detail?: ObjectPermissionDetail | null;
    /** Route path used when clicking a policy link to open its detail page. */
    policyDetailPath?: string;
    /** Local operation name bound to `permissionPolicies.changeObjectPermission` (default `"change"`). */
    changeOperation?: string;
    /** Local operation name bound to `objectCoauthors.update` (default `"coauthors"`). */
    coauthorsOperation?: string;
    /** Direct active member choices for standalone/test hosts outside `data.members`. */
    memberOptions?: ReadonlyArray<{ id: string; name: string }>;
  }>(),
  {
    detail: undefined,
    policyDetailPath: DEFAULT_POLICY_DETAIL_PATH,
    changeOperation: "change",
    coauthorsOperation: "coauthors",
    memberOptions: undefined,
  },
);

const emit = defineEmits<{
  /** Emitted when the user submits a permission change (primarily for standalone/test hosts). */
  change: [payload: ObjectPermissionChangeInput];
  /** Emitted when the user saves object coauthors (primarily for standalone/test hosts). */
  updateCoauthors: [payload: ObjectCoauthorUpdateInput];
  /** Emitted when a change operation settles. */
  done: [outcome: OperationOutcome];
  /** Emitted when a policy link is activated. */
  openPolicy: [policyId: string];
}>();

const i18n = useI18n();
const t = (key: string, params?: Record<string, unknown>) =>
  i18n.te(key) ? (params ? i18n.t(key, params) : i18n.t(key)) : key;
const locale = computed(() => i18n.locale.value);

const panel = inject(panelContextKey, null);
const slot = inject(projectionKey, null);
const memberGetter = inject(panelMemberKey, null);
const member = computed(() => (memberGetter ? memberGetter() : null));
const dataStateLabels = useDataStateLabels();

const detailDatum = props.detail === undefined && member.value?.projection.data?.detail
  ? useMemberData("detail")
  : null;
const refreshDetail = detailDatum ? useMemberRefresh("detail") : null;
const readMembers = member.value?.projection.data?.members ? useMemberRead("members") : null;

const detailState = computed<DataStateResult<ObjectPermissionDetail>>(() => {
  if (props.detail !== undefined) {
    return props.detail ? { status: "ready", value: props.detail } : { status: "empty" };
  }
  if (!detailDatum) return { status: "empty" };
  const current = detailDatum.value;
  if (current.status !== "ready") return current as DataStateResult<ObjectPermissionDetail>;
  if (!current.value || typeof current.value !== "object") return { status: "empty" };
  return { status: "ready", value: current.value as unknown as ObjectPermissionDetail };
});

const resolvedDetail = computed<ObjectPermissionDetail | null>(() =>
  detailState.value.status === "ready" ? detailState.value.value : null,
);

if (memberGetter) {
  useMemberOutput("status", () => detailState.value.status);
}

const changeDescriptor = computed<PanelOwnerOperationDescriptor | null>(() => {
  const ops = member.value?.operations.value;
  if (!ops || ops.status !== "ready") return null;
  return ops.value[props.changeOperation] ?? null;
});

const coauthorsDescriptor = computed<PanelOwnerOperationDescriptor | null>(() => {
  const ops = member.value?.operations.value;
  if (!ops || ops.status !== "ready") return null;
  return ops.value[props.coauthorsOperation] ?? null;
});

const pendingSuccessKey = ref<string | null>(null);

const { running, run } = useOperationRunner({
  panel: () => panel,
  slot: () => slot,
  member: () => member.value,
  t,
  locale: () => locale.value,
  notifySuccess: () => false,
  onDone: (name, answered) => {
    emit("done", answered);
    if (answered.kind === "success") {
      if (name === props.coauthorsOperation) {
        coauthorsDialogOpen.value = false;
      }
      refreshDetail?.();
      if (pendingSuccessKey.value && panel) {
        const message = label(pendingSuccessKey.value);
        if (message) panel.notify({ kind: "success", text: message });
      }
    }
    pendingSuccessKey.value = null;
  },
});

const refreshingDetail = computed(() =>
  Boolean(detailDatum && detailDatum.value.status === "ready" && detailDatum.value.refreshing),
);
const busy = computed(() => running.value || refreshingDetail.value);
const labels = computed<Record<string, string>>(() => resolvedDetail.value?.labels ?? {});
const canManage = computed(() => Boolean(resolvedDetail.value?.canManage));
const canEditCoauthors = computed(() => Boolean(resolvedDetail.value?.authorRow?.canEditCoauthors));
const showActionsColumn = computed(() => canManage.value || canEditCoauthors.value);
const isAction = computed(() => Boolean(resolvedDetail.value?.kindDescriptor.action));
const ladderLevels = computed(() => resolvedDetail.value?.kindDescriptor.levels ?? []);

const LEVEL_RANK: Readonly<Record<string, number>> = {
  USE: 1,
  VIEW: 2,
  EDIT: 3,
};

function hasWildcardSource(sources?: readonly ObjectPermissionGrantSourceRow[]): boolean {
  return Boolean(sources?.some((source) => source.readOnly));
}

function hasExactSource(sources?: readonly ObjectPermissionGrantSourceRow[]): boolean {
  return Boolean(sources?.some((source) => !source.readOnly));
}

function hasCoveredExactSource(sources?: readonly ObjectPermissionGrantSourceRow[]): boolean {
  return Boolean(sources?.some((source) => !source.readOnly && source.covered));
}

function isWildcardOnly(sources?: readonly ObjectPermissionGrantSourceRow[]): boolean {
  return Boolean(sources?.length && sources.every((source) => source.readOnly));
}

function wildcardFloorRank(sources?: readonly ObjectPermissionGrantSourceRow[]): number {
  let maxRank = 0;
  for (const source of sources ?? []) {
    if (!source.readOnly) continue;
    maxRank = Math.max(maxRank, LEVEL_RANK[source.verb] ?? 0);
  }
  return maxRank;
}

function canUpgradeBeyondWildcard(row: ObjectPermissionPolicyGrantRow): boolean {
  const floor = wildcardFloorRank(row.grantSources);
  if (floor === 0) return true;
  return ladderLevels.value.some((opt) => (LEVEL_RANK[opt.id] ?? 0) > floor);
}

function isLadderOptionLockedByWildcard(row: ObjectPermissionPolicyGrantRow, optionId: string): boolean {
  const floor = wildcardFloorRank(row.grantSources);
  if (floor === 0) return false;
  const rank = LEVEL_RANK[optionId] ?? 0;
  return isWildcardOnly(row.grantSources) ? rank <= floor : rank < floor;
}

function isActionVerbWildcardLocked(row: ObjectPermissionPolicyGrantRow, verb: "EXECUTE" | "EDIT"): boolean {
  const sources = row.grantSources ?? [];
  return sources.some((source) => source.readOnly && source.verb === verb)
    && !sources.some((source) => !source.readOnly && source.verb === verb);
}

function label(key: string, fallback = ""): string {
  return labels.value[key] ?? fallback;
}

function format(key: string, params: Record<string, string | number>): string {
  const template = labels.value[key] ?? "";
  return template.replace(/\{(\w+)\}/g, (_, token: string) => String(params[token] ?? ""));
}

function isRelativeScope(kind: ObjectPermissionGrantScope["kind"]): boolean {
  return kind !== "all";
}

function defaultScopeForAction(): ObjectPermissionGrantScope {
  return { kind: "all" };
}

function makeScope(
  kind: ObjectPermissionGrantScope["kind"],
  className?: string | null,
  field?: string | null,
): ObjectPermissionGrantScope {
  if (!isRelativeScope(kind)) return { kind: "all" };
  return {
    kind,
    className: className?.trim() || resolvedDetail.value?.actionTarget?.className || null,
    field: field?.trim() || resolvedDetail.value?.actionTarget?.keyField || null,
  };
}

interface ScopeDraft {
  kind: ObjectPermissionGrantScope["kind"];
  className: string;
  field: string;
}

function toScopeDraft(scope: ObjectPermissionGrantScope | null | undefined, current: ObjectPermissionDetail): ScopeDraft {
  return {
    kind: scope?.kind ?? "all",
    className: scope?.className ?? current.actionTarget?.className ?? "",
    field: scope?.field ?? current.actionTarget?.keyField ?? "",
  };
}

function resolveValidScopes(drafts: readonly ScopeDraft[]): ObjectPermissionGrantScope[] | null {
  if (!drafts.length) return null;
  const resolved: ObjectPermissionGrantScope[] = [];
  for (const draft of drafts) {
    const scope = makeScope(draft.kind, draft.className, draft.field);
    if (isRelativeScope(scope.kind) && (!scope.className || !scope.field)) return null;
    resolved.push(scope);
  }
  return resolved;
}

// Local drafts for action scope inputs (domain-wide & per-policy) preserving all existing scopes.
const domainScopeDrafts = ref<ScopeDraft[]>([]);
const policyScopeDrafts = reactive<Record<string, ScopeDraft[]>>({});

watch(
  resolvedDetail,
  (next) => {
    if (!next) return;
    const domScopes = next.domainWide.scopes?.length
      ? next.domainWide.scopes
      : next.domainWide.scope
        ? [next.domainWide.scope]
        : [];
    domainScopeDrafts.value = domScopes.length
      ? domScopes.map((s) => toScopeDraft(s, next))
      : [toScopeDraft(null, next)];
    const activeIds = new Set<string>();
    for (const row of next.policies) {
      activeIds.add(row.policyId);
      const rowScopes = row.scopes?.length ? row.scopes : row.scope ? [row.scope] : [];
      policyScopeDrafts[row.policyId] = rowScopes.length
        ? rowScopes.map((s) => toScopeDraft(s, next))
        : [toScopeDraft(null, next)];
    }
    for (const key of Object.keys(policyScopeDrafts)) {
      if (!activeIds.has(key)) delete policyScopeDrafts[key];
    }
  },
  { immediate: true },
);

async function dispatchChange(payload: ObjectPermissionChangeInput, successKey: string) {
  emit("change", payload);
  const descriptor = changeDescriptor.value;
  if (!descriptor || !panel || !slot) return;
  pendingSuccessKey.value = successKey;
  await run(
    props.changeOperation,
    descriptor,
    payload as unknown as Readonly<Record<string, RuntimeJsonValue>>,
  );
}

async function setDomainWide(enabled: boolean) {
  const current = resolvedDetail.value;
  if (!current || !canManage.value || busy.value || current.domainWide.enabled === enabled) return;
  if (!enabled && isWildcardOnly(current.domainWide.grantSources)) return;
  if (isAction.value) {
    if (!enabled) {
      await dispatchChange(
        { kind: current.kind, id: current.id, action: "setDomainWide", enabled: false },
        "domainClosed",
      );
      return;
    }
    const scopes = resolveValidScopes(domainScopeDrafts.value);
    if (!scopes) return;
    await dispatchChange(
      { kind: current.kind, id: current.id, action: "setDomainWide", enabled: true, scopes },
      "domainOpened",
    );
    return;
  }
  await dispatchChange(
    { kind: current.kind, id: current.id, action: "setDomainWide", enabled },
    enabled ? "domainOpened" : "domainClosed",
  );
}

async function commitDomainScopes() {
  const current = resolvedDetail.value;
  if (!current || !canManage.value || !current.domainWide.enabled || !isAction.value || busy.value) return;
  const scopes = resolveValidScopes(domainScopeDrafts.value);
  if (!scopes) return;
  await dispatchChange(
    {
      kind: current.kind,
      id: current.id,
      action: "setDomainWide",
      enabled: true,
      scopes,
    },
    "saved",
  );
}

async function setPolicyLevel(row: ObjectPermissionPolicyGrantRow, level: "USE" | "VIEW" | "EDIT") {
  const current = resolvedDetail.value;
  if (!current || !canManage.value || busy.value || row.level === level) return;
  if (isLadderOptionLockedByWildcard(row, level)) return;
  await dispatchChange(
    { kind: current.kind, id: current.id, action: "setPolicyGrant", policyId: row.policyId, level },
    "saved",
  );
}

async function toggleActionEdit(row: ObjectPermissionPolicyGrantRow, nextEdit: boolean) {
  const current = resolvedDetail.value;
  if (!current || !canManage.value || busy.value) return;
  if (!nextEdit && isActionVerbWildcardLocked(row, "EDIT")) return;
  if (!nextEdit && !row.execute) {
    if (isWildcardOnly(row.grantSources)) return;
    await removePolicy(row);
    return;
  }
  await dispatchChange(
    {
      kind: current.kind,
      id: current.id,
      action: "setPolicyGrant",
      policyId: row.policyId,
      edit: nextEdit,
    },
    "saved",
  );
}

async function toggleActionExecute(row: ObjectPermissionPolicyGrantRow, nextExecute: boolean) {
  const current = resolvedDetail.value;
  if (!current || !canManage.value || busy.value) return;
  if (!nextExecute && isActionVerbWildcardLocked(row, "EXECUTE")) return;
  if (!nextExecute && !row.edit) {
    if (isWildcardOnly(row.grantSources)) return;
    await removePolicy(row);
    return;
  }
  if (!nextExecute) {
    await dispatchChange(
      {
        kind: current.kind,
        id: current.id,
        action: "setPolicyGrant",
        policyId: row.policyId,
        execute: false,
      },
      "saved",
    );
    return;
  }
  const drafts = policyScopeDrafts[row.policyId] ?? [toScopeDraft(null, current)];
  const scopes = resolveValidScopes(drafts);
  if (!scopes) return;
  await dispatchChange(
    {
      kind: current.kind,
      id: current.id,
      action: "setPolicyGrant",
      policyId: row.policyId,
      execute: true,
      scopes,
    },
    "saved",
  );
}

async function commitActionScopes(row: ObjectPermissionPolicyGrantRow) {
  const current = resolvedDetail.value;
  if (!current || !canManage.value || busy.value || !row.execute) return;
  const drafts = policyScopeDrafts[row.policyId] ?? [];
  const scopes = resolveValidScopes(drafts);
  if (!scopes) return;
  await dispatchChange(
    {
      kind: current.kind,
      id: current.id,
      action: "setPolicyGrant",
      policyId: row.policyId,
      execute: true,
      scopes,
    },
    "saved",
  );
}

async function removePolicy(row: ObjectPermissionPolicyGrantRow) {
  const current = resolvedDetail.value;
  if (!current || !canManage.value || busy.value || isWildcardOnly(row.grantSources)) return;
  await dispatchChange(
    { kind: current.kind, id: current.id, action: "removePolicyGrant", policyId: row.policyId },
    "removed",
  );
}

function openPolicy(policyId: string) {
  emit("openPolicy", policyId);
  if (panel && props.policyDetailPath) {
    void panel.navigate(panelAddress(props.policyDetailPath, { selected: policyId }));
  }
}

function formatRoles(roles: readonly { id: string; name: string }[]): string {
  if (!roles.length) return label("noRoles");
  return roles.map((role) => role.name).join("、");
}

function formatCandidateOption(candidate: ObjectPermissionDetail["candidatePolicies"][number]): string {
  const people = format("peopleCount", { count: candidate.affectedUserCount });
  return `${candidate.name}（${formatRoles(candidate.roles)} · ${people}）`;
}

// ---- Add-to-policy dialog ----
const addDialogOpen = ref(false);
const addPolicyId = ref("");
const addLevel = ref<"USE" | "VIEW" | "EDIT">("USE");
const addActionExecute = ref(true);
const addActionEdit = ref(false);
const addActionScopeKind = ref<ObjectPermissionGrantScope["kind"]>("all");
const addActionScopeClass = ref("");
const addActionScopeField = ref("");

function openAddDialog() {
  const current = resolvedDetail.value;
  if (!current || !canManage.value) return;
  addPolicyId.value = current.candidatePolicies[0]?.id ?? "";
  addLevel.value = (current.kindDescriptor.levels[0]?.id as "USE" | "VIEW" | "EDIT") ?? "EDIT";
  addActionExecute.value = true;
  addActionEdit.value = false;
  addActionScopeKind.value = defaultScopeForAction().kind;
  addActionScopeClass.value = current.actionTarget?.className ?? "";
  addActionScopeField.value = current.actionTarget?.keyField ?? "";
  addDialogOpen.value = true;
}

const canConfirmAdd = computed(() => {
  if (!addPolicyId.value || busy.value) return false;
  if (!isAction.value) return true;
  if (!addActionExecute.value && !addActionEdit.value) return false;
  if (addActionExecute.value && isRelativeScope(addActionScopeKind.value)) {
    return Boolean(addActionScopeClass.value.trim() && addActionScopeField.value.trim());
  }
  return true;
});

async function confirmAddToPolicy() {
  const current = resolvedDetail.value;
  if (!current || !canConfirmAdd.value) return;
  if (isAction.value) {
    const payload: ObjectPermissionChangeInput = {
      kind: current.kind,
      id: current.id,
      action: "setPolicyGrant",
      policyId: addPolicyId.value,
      ...(addActionExecute.value
        ? {
            execute: true,
            scopes: [makeScope(addActionScopeKind.value, addActionScopeClass.value, addActionScopeField.value)],
          }
        : {}),
      ...(addActionEdit.value ? { edit: true } : {}),
    };
    await dispatchChange(payload, "saved");
  } else {
    await dispatchChange(
      {
        kind: current.kind,
        id: current.id,
        action: "setPolicyGrant",
        policyId: addPolicyId.value,
        level: addLevel.value,
      },
      "saved",
    );
  }
  addDialogOpen.value = false;
}

// ---- Manage-coauthors dialog ----
const coauthorsDialogOpen = ref(false);
const selectedCoauthorIds = ref<string[]>([]);
const loadedMemberOptions = ref<Array<{ id: string; name: string }>>([]);
const loadingMembers = ref(false);
let memberSearchGeneration = 0;

const coauthorCandidateOptions = computed(() => {
  const creatorId = resolvedDetail.value?.authorRow?.owner?.id ?? null;
  const byId = new Map<string, string>();
  for (const coauthor of resolvedDetail.value?.authorRow?.coauthors ?? []) {
    if (coauthor.id && coauthor.id !== creatorId) byId.set(coauthor.id, coauthor.name);
  }
  const source = props.memberOptions ?? loadedMemberOptions.value;
  for (const option of source) {
    if (option.id && option.id !== creatorId) byId.set(option.id, option.name);
  }
  return [...byId.entries()].map(([id, name]) => ({ id, name }));
});

function searchMembers(keyword = "") {
  if (!readMembers) return;
  const generation = ++memberSearchGeneration;
  const trimmed = keyword.trim();
  loadingMembers.value = true;
  void readMembers(trimmed ? { keyword: trimmed } : {}).then((result) => {
    if (generation !== memberSearchGeneration) return;
    loadingMembers.value = false;
    if (result.status !== "ready") return;
    const list = result.value as unknown as PanelOptionList;
    loadedMemberOptions.value = list.options
      .filter((opt) => typeof opt.value === "string" && opt.value.length > 0)
      .map((opt) => ({
        id: String(opt.value),
        name: typeof opt.label === "string" ? opt.label : String(opt.value),
      }));
  });
}

function openCoauthorsDialog() {
  const current = resolvedDetail.value;
  if (!current || !canEditCoauthors.value) return;
  selectedCoauthorIds.value = (current.authorRow?.coauthors ?? []).map((item) => item.id);
  coauthorsDialogOpen.value = true;
  if (props.memberOptions === undefined) {
    searchMembers("");
  }
}

async function confirmCoauthors() {
  const current = resolvedDetail.value;
  if (!current || !canEditCoauthors.value || busy.value) return;
  const creatorId = current.authorRow?.owner?.id ?? null;
  const cleaned = [...new Set(selectedCoauthorIds.value.filter((id) => id && id !== creatorId))];
  const payload: ObjectCoauthorUpdateInput = {
    kind: current.kind,
    id: current.id,
    coauthorIds: cleaned,
  };
  emit("updateCoauthors", payload);
  const descriptor = coauthorsDescriptor.value;
  if (descriptor && panel && slot) {
    pendingSuccessKey.value = "coauthorsSaved";
    await run(
      props.coauthorsOperation,
      descriptor,
      payload as unknown as Readonly<Record<string, RuntimeJsonValue>>,
    );
    return;
  }
  coauthorsDialogOpen.value = false;
}
</script>

<template>
  <DataState :result="detailState" :labels="dataStateLabels">
    <div v-if="resolvedDetail" class="sdk-obj-perm">
      <p v-if="label('intro')" class="sdk-obj-perm-intro">{{ label("intro") }}</p>
      <p v-if="!canManage && canEditCoauthors && label('readOnlyPoliciesNotice')" class="sdk-obj-perm-readonly">
        {{ label("readOnlyPoliciesNotice") }}
      </p>
      <p v-else-if="!canManage && !canEditCoauthors && label('readOnlyNotice')" class="sdk-obj-perm-readonly">
        {{ label("readOnlyNotice") }}
      </p>

      <div class="sdk-obj-perm-table-wrap">
        <table class="sdk-obj-perm-table">
          <thead>
            <tr>
              <th>{{ label("colAudience") }}</th>
              <th>{{ label("colPermission") }}</th>
              <th>{{ label("colImpact") }}</th>
              <th v-if="showActionsColumn" class="sdk-obj-perm-col-actions">{{ label("colActions") }}</th>
            </tr>
          </thead>
          <tbody>
            <!-- Row 1: Everyone in domain -->
            <tr class="sdk-obj-perm-fixed-row">
              <td>
                <strong class="sdk-obj-perm-audience-title">{{ label("domainWide") }}</strong>
                <div v-if="hasWildcardSource(resolvedDetail.domainWide.grantSources)" class="sdk-obj-perm-source-badges">
                  <ElTag type="warning" effect="plain" size="small" data-domain-wildcard-source>
                    {{ label("wildcardSource", "*") }}
                  </ElTag>
                </div>
              </td>
              <td>
                <template v-if="!resolvedDetail.domainWide.supported">
                  <span class="sdk-obj-perm-muted">
                    {{ resolvedDetail.domainWide.hint || label("editOnlyDomainHint") }}
                  </span>
                </template>
                <template v-else-if="canManage">
                  <div class="sdk-obj-perm-control-row">
                    <div class="sdk-obj-perm-seg" role="group" :aria-label="label('domainWide')">
                      <button
                        type="button"
                        class="sdk-obj-perm-seg-btn"
                        :class="{ 'is-active': !resolvedDetail.domainWide.enabled }"
                        :disabled="busy || isWildcardOnly(resolvedDetail.domainWide.grantSources)"
                        :title="isWildcardOnly(resolvedDetail.domainWide.grantSources) ? label('wildcardSource') : undefined"
                        @click="setDomainWide(false)"
                      >
                        {{ label("notOpen") }}
                      </button>
                      <button
                        type="button"
                        class="sdk-obj-perm-seg-btn"
                        :class="{ 'is-active': resolvedDetail.domainWide.enabled }"
                        :disabled="busy"
                        @click="setDomainWide(true)"
                      >
                        {{ isAction ? label("actionExecuteLabel") : (ladderLevels[0]?.label ?? resolvedDetail.domainWide.levelLabel) }}
                      </button>
                    </div>
                    <template v-if="isAction && resolvedDetail.domainWide.enabled">
                      <template v-for="(draft, idx) in domainScopeDrafts" :key="idx">
                        <ElSelect
                          v-model="draft.kind"
                          size="small"
                          class="sdk-obj-perm-scope-select"
                          :disabled="busy || isWildcardOnly(resolvedDetail.domainWide.grantSources)"
                          @change="commitDomainScopes"
                        >
                          <ElOption
                            v-for="scopeOpt in resolvedDetail.scopes"
                            :key="scopeOpt.id"
                            :value="scopeOpt.id"
                            :label="scopeOpt.label"
                          />
                        </ElSelect>
                        <template v-if="isRelativeScope(draft.kind)">
                          <ElInput
                            v-model="draft.className"
                            size="small"
                            class="sdk-obj-perm-scope-input"
                            :placeholder="label('scopeClassPlaceholder')"
                            :disabled="busy || isWildcardOnly(resolvedDetail.domainWide.grantSources)"
                            @change="commitDomainScopes"
                          />
                          <ElInput
                            v-model="draft.field"
                            size="small"
                            class="sdk-obj-perm-scope-input"
                            :placeholder="label('scopeFieldPlaceholder')"
                            :disabled="busy || isWildcardOnly(resolvedDetail.domainWide.grantSources)"
                            @change="commitDomainScopes"
                          />
                        </template>
                      </template>
                    </template>
                  </div>
                  <div v-if="hasCoveredExactSource(resolvedDetail.domainWide.grantSources)" class="sdk-obj-perm-muted sdk-obj-perm-covered-hint" data-domain-covered-hint>
                    {{ label("wildcardSource") }}
                  </div>
                </template>
                <template v-else>
                  <ElTag v-if="resolvedDetail.domainWide.enabled" type="success" size="small">
                    {{ resolvedDetail.domainWide.levelLabel }}
                  </ElTag>
                  <span v-else class="sdk-obj-perm-muted">{{ label("notOpen") }}</span>
                </template>
              </td>
              <td class="sdk-obj-perm-impact">
                <template v-if="resolvedDetail.domainWide.enabled">
                  {{ format("allPeopleCount", { count: resolvedDetail.domainWide.affectedUserCount }) }}
                </template>
                <span v-else class="sdk-obj-perm-muted">—</span>
              </td>
              <td v-if="showActionsColumn"></td>
            </tr>

            <!-- Row 2: Authors -->
            <tr v-if="resolvedDetail.authorRow" class="sdk-obj-perm-fixed-row">
              <td>
                <strong class="sdk-obj-perm-audience-title">{{ label("author") }}</strong>
                <div v-if="resolvedDetail.authorRow.owner || resolvedDetail.authorRow.coauthors !== undefined" class="sdk-obj-perm-author-lines">
                  <div v-if="resolvedDetail.authorRow.owner" class="sdk-obj-perm-author-line">
                    <span class="sdk-obj-perm-muted sdk-obj-perm-author-label">{{ label("creator") }}</span>
                    <span>{{ resolvedDetail.authorRow.owner.name }}</span>
                  </div>
                  <div class="sdk-obj-perm-author-line">
                    <span class="sdk-obj-perm-muted sdk-obj-perm-author-label">{{ label("coauthors") }}</span>
                    <span v-if="resolvedDetail.authorRow.coauthors?.length">
                      {{ resolvedDetail.authorRow.coauthors.map((a) => a.name).join(", ") }}
                    </span>
                    <span v-else class="sdk-obj-perm-muted">{{ label("noCoauthors") }}</span>
                  </div>
                  <div
                    v-if="resolvedDetail.authorRow.inheritedFromApplication && resolvedDetail.authorRow.inheritedAuthors?.length"
                    class="sdk-obj-perm-muted sdk-obj-perm-author-line"
                  >
                    {{
                      format("inheritedFromApp", {
                        app: resolvedDetail.authorRow.inheritedFromApplication.name,
                        authors: resolvedDetail.authorRow.inheritedAuthors.map((a) => a.name).join(", "),
                      })
                    }}
                  </div>
                </div>
                <span v-else class="sdk-obj-perm-audience-sub">
                  {{ resolvedDetail.authorRow.authors.map((a) => a.name).join("、") }}
                </span>
              </td>
              <td>
                <ElTag type="info" size="small">{{ resolvedDetail.authorRow.levelLabel }}</ElTag>
                <span class="sdk-obj-perm-muted sdk-obj-perm-auto">{{ label("authorAutomatic") }}</span>
              </td>
              <td class="sdk-obj-perm-impact">
                {{ format("peopleCount", { count: resolvedDetail.authorRow.userCount }) }}
              </td>
              <td v-if="showActionsColumn" class="sdk-obj-perm-col-actions">
                <ElButton
                  v-if="canEditCoauthors"
                  text
                  size="small"
                  :disabled="busy"
                  @click="openCoauthorsDialog"
                >
                  {{ label("manageCoauthors") }}
                </ElButton>
              </td>
            </tr>

            <!-- Dynamic rows: Ordinary permission policies -->
            <tr v-for="row in resolvedDetail.policies" :key="row.policyId">
              <td>
                <span class="sdk-obj-perm-kind-chip">{{ label("policy") }}</span>
                <button
                  type="button"
                  class="sdk-obj-perm-policy-link"
                  @click="openPolicy(row.policyId)"
                >
                  {{ row.policyName }}
                </button>
                <div v-if="hasWildcardSource(row.grantSources)" class="sdk-obj-perm-source-badges">
                  <ElTag type="warning" effect="plain" size="small" data-policy-wildcard-source>
                    {{ label("wildcardSource", "*") }}
                  </ElTag>
                </div>
              </td>
              <td>
                <template v-if="!canManage">
                  <ElTag type="info" size="small">{{ row.levelLabel }}</ElTag>
                </template>
                <template v-else-if="isAction">
                  <div class="sdk-obj-perm-control-row">
                    <ElCheckbox
                      :model-value="Boolean(row.execute)"
                      :disabled="busy || isActionVerbWildcardLocked(row, 'EXECUTE')"
                      :title="isActionVerbWildcardLocked(row, 'EXECUTE') ? label('wildcardSource') : undefined"
                      @change="(checked) => toggleActionExecute(row, Boolean(checked))"
                    >
                      {{ label("actionExecuteLabel") }}
                    </ElCheckbox>
                    <template v-if="row.execute && policyScopeDrafts[row.policyId]">
                      <template v-for="(draft, idx) in policyScopeDrafts[row.policyId]" :key="idx">
                        <ElSelect
                          v-model="draft.kind"
                          size="small"
                          class="sdk-obj-perm-scope-select"
                          :disabled="busy || isActionVerbWildcardLocked(row, 'EXECUTE')"
                          @change="commitActionScopes(row)"
                        >
                          <ElOption
                            v-for="scopeOpt in resolvedDetail.scopes"
                            :key="scopeOpt.id"
                            :value="scopeOpt.id"
                            :label="scopeOpt.label"
                          />
                        </ElSelect>
                        <template v-if="isRelativeScope(draft.kind)">
                          <ElInput
                            v-model="draft.className"
                            size="small"
                            class="sdk-obj-perm-scope-input"
                            :placeholder="label('scopeClassPlaceholder')"
                            :disabled="busy || isActionVerbWildcardLocked(row, 'EXECUTE')"
                            @change="commitActionScopes(row)"
                          />
                          <ElInput
                            v-model="draft.field"
                            size="small"
                            class="sdk-obj-perm-scope-input"
                            :placeholder="label('scopeFieldPlaceholder')"
                            :disabled="busy || isActionVerbWildcardLocked(row, 'EXECUTE')"
                            @change="commitActionScopes(row)"
                          />
                        </template>
                      </template>
                    </template>
                    <ElCheckbox
                      :model-value="Boolean(row.edit)"
                      :disabled="busy || isActionVerbWildcardLocked(row, 'EDIT')"
                      :title="isActionVerbWildcardLocked(row, 'EDIT') ? label('wildcardSource') : undefined"
                      @change="(checked) => toggleActionEdit(row, Boolean(checked))"
                    >
                      {{ label("actionEditLabel") }}
                    </ElCheckbox>
                  </div>
                </template>
                <template v-else-if="ladderLevels.length <= 1 || (isWildcardOnly(row.grantSources) && !canUpgradeBeyondWildcard(row))">
                  <ElTag type="info" size="small">{{ row.levelLabel }}</ElTag>
                </template>
                <template v-else>
                  <div class="sdk-obj-perm-seg" role="group" :aria-label="row.policyName">
                    <button
                      v-for="opt in ladderLevels"
                      :key="opt.id"
                      type="button"
                      class="sdk-obj-perm-seg-btn"
                      :class="{ 'is-active': row.level === opt.id }"
                      :disabled="busy || isLadderOptionLockedByWildcard(row, opt.id)"
                      :title="isLadderOptionLockedByWildcard(row, opt.id) ? label('wildcardSource') : undefined"
                      @click="setPolicyLevel(row, opt.id as 'USE' | 'VIEW' | 'EDIT')"
                    >
                      {{ opt.label }}
                    </button>
                  </div>
                </template>
                <div
                  v-if="hasCoveredExactSource(row.grantSources)"
                  class="sdk-obj-perm-muted sdk-obj-perm-covered-hint"
                  data-policy-covered-hint
                >
                  {{ label("wildcardSource") }}
                </div>
              </td>
              <td class="sdk-obj-perm-impact">
                <div>
                  {{ formatRoles(row.roles) }} · {{ format("peopleCount", { count: row.affectedUserCount }) }}
                </div>
                <div v-if="row.entries.length" class="sdk-obj-perm-muted sdk-obj-perm-entries">
                  {{ format("usedByEntries", { entries: row.entries.map((e) => e.label).join("、") }) }}
                </div>
              </td>
              <td v-if="showActionsColumn" class="sdk-obj-perm-col-actions">
                <ElButton
                  v-if="canManage && (!row.grantSources?.length || hasExactSource(row.grantSources))"
                  text
                  size="small"
                  :disabled="busy"
                  data-remove-policy-grant
                  @click="removePolicy(row)"
                >
                  {{ label("remove") }}
                </ElButton>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="canManage" class="sdk-obj-perm-footer">
        <ElButton size="small" :disabled="busy" @click="openAddDialog">
          {{ label("addToPolicy") }}
        </ElButton>
      </div>

      <ElDialog
        v-model="addDialogOpen"
        :title="format('addToPolicyTitle', { name: resolvedDetail.name })"
        width="480px"
        append-to-body
        destroy-on-close
      >
        <div v-if="resolvedDetail.candidatePolicies.length" class="sdk-obj-perm-dialog-body">
          <div class="sdk-obj-perm-field">
            <label class="sdk-obj-perm-field-label">{{ label("selectPolicy") }}</label>
            <ElSelect v-model="addPolicyId" class="sdk-obj-perm-full">
              <ElOption
                v-for="candidate in resolvedDetail.candidatePolicies"
                :key="candidate.id"
                :value="candidate.id"
                :label="formatCandidateOption(candidate)"
              />
            </ElSelect>
          </div>
          <div class="sdk-obj-perm-field">
            <label class="sdk-obj-perm-field-label">{{ label("selectPermission") }}</label>
            <template v-if="isAction">
              <div class="sdk-obj-perm-dialog-action">
                <ElCheckbox v-model="addActionExecute">{{ label("actionExecuteLabel") }}</ElCheckbox>
                <template v-if="addActionExecute">
                  <ElSelect v-model="addActionScopeKind" size="small" class="sdk-obj-perm-scope-select">
                    <ElOption
                      v-for="scopeOpt in resolvedDetail.scopes"
                      :key="scopeOpt.id"
                      :value="scopeOpt.id"
                      :label="scopeOpt.label"
                    />
                  </ElSelect>
                  <template v-if="isRelativeScope(addActionScopeKind)">
                    <ElInput
                      v-model="addActionScopeClass"
                      size="small"
                      class="sdk-obj-perm-scope-input"
                      :placeholder="label('scopeClassPlaceholder')"
                    />
                    <ElInput
                      v-model="addActionScopeField"
                      size="small"
                      class="sdk-obj-perm-scope-input"
                      :placeholder="label('scopeFieldPlaceholder')"
                    />
                  </template>
                </template>
                <ElCheckbox v-model="addActionEdit">{{ label("actionEditLabel") }}</ElCheckbox>
              </div>
            </template>
            <ElSelect v-else v-model="addLevel" class="sdk-obj-perm-full">
              <ElOption
                v-for="opt in ladderLevels"
                :key="opt.id"
                :value="opt.id"
                :label="opt.label"
              />
            </ElSelect>
          </div>
        </div>
        <p v-else class="sdk-obj-perm-muted">{{ label("allPoliciesGranted") }}</p>
        <template #footer>
          <ElButton @click="addDialogOpen = false">{{ label("cancel") }}</ElButton>
          <ElButton
            v-if="resolvedDetail.candidatePolicies.length"
            type="primary"
            :disabled="!canConfirmAdd"
            @click="confirmAddToPolicy"
          >
            {{ label("confirm") }}
          </ElButton>
        </template>
      </ElDialog>

      <ElDialog
        v-model="coauthorsDialogOpen"
        :title="format('manageCoauthorsTitle', { name: resolvedDetail.name })"
        width="480px"
        append-to-body
        destroy-on-close
      >
        <div class="sdk-obj-perm-dialog-body">
          <div v-if="resolvedDetail.authorRow?.owner" class="sdk-obj-perm-field">
            <label class="sdk-obj-perm-field-label">{{ label("creator") }}</label>
            <div>{{ resolvedDetail.authorRow.owner.name }}</div>
            <p v-if="label('creatorImmutableHint')" class="sdk-obj-perm-muted sdk-obj-perm-hint">
              {{ label("creatorImmutableHint") }}
            </p>
          </div>
          <div class="sdk-obj-perm-field">
            <label class="sdk-obj-perm-field-label">{{ label("selectCoauthors") }}</label>
            <ElSelect
              v-model="selectedCoauthorIds"
              multiple
              filterable
              remote
              reserve-keyword
              :remote-method="searchMembers"
              :loading="loadingMembers"
              class="sdk-obj-perm-full"
            >
              <ElOption
                v-for="memberOpt in coauthorCandidateOptions"
                :key="memberOpt.id"
                :value="memberOpt.id"
                :label="memberOpt.name"
              />
            </ElSelect>
          </div>
        </div>
        <template #footer>
          <ElButton @click="coauthorsDialogOpen = false">{{ label("cancel") }}</ElButton>
          <ElButton type="primary" :disabled="busy" @click="confirmCoauthors">
            {{ label("confirm") }}
          </ElButton>
        </template>
      </ElDialog>
    </div>
  </DataState>
</template>

<style scoped>
.sdk-obj-perm {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sdk-obj-perm-intro,
.sdk-obj-perm-readonly {
  margin: 0;
  font-size: 13px;
  color: var(--sdk-text-color-secondary, #6b7280);
  line-height: 1.5;
}

.sdk-obj-perm-table-wrap {
  border: 1px solid var(--sdk-border-color-lighter, #e5e7eb);
  border-radius: 8px;
  overflow-x: auto;
  background: var(--sdk-bg-color-overlay, #fff);
}

.sdk-obj-perm-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.sdk-obj-perm-table th,
.sdk-obj-perm-table td {
  padding: 10px 12px;
  text-align: start;
  border-bottom: 1px solid var(--sdk-border-color-lighter, #e5e7eb);
  vertical-align: middle;
}

.sdk-obj-perm-table tbody tr:last-child td {
  border-bottom: none;
}

.sdk-obj-perm-table th {
  font-weight: 500;
  color: var(--sdk-text-color-secondary, #6b7280);
  background: var(--sdk-fill-color-lighter, #f9fafb);
  white-space: nowrap;
}

.sdk-obj-perm-fixed-row {
  background: var(--sdk-fill-color-blank, transparent);
}

.sdk-obj-perm-audience-title {
  font-weight: 600;
  color: var(--sdk-text-color-primary, #111827);
}

.sdk-obj-perm-audience-sub {
  margin-inline-start: 6px;
  color: var(--sdk-text-color-regular, #374151);
}

.sdk-obj-perm-author-lines {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 4px;
}

.sdk-obj-perm-author-line {
  font-size: 12px;
  color: var(--sdk-text-color-regular, #374151);
  line-height: 1.4;
}

.sdk-obj-perm-author-label {
  display: inline-block;
  margin-inline-end: 6px;
}

.sdk-obj-perm-hint {
  margin: 0;
}

.sdk-obj-perm-kind-chip {
  display: inline-block;
  margin-inline-end: 6px;
  font-size: 12px;
  color: var(--sdk-text-color-secondary, #6b7280);
}

.sdk-obj-perm-policy-link {
  appearance: none;
  border: none;
  background: none;
  padding: 0;
  font: inherit;
  color: var(--sdk-color-primary, #2563eb);
  cursor: pointer;
  text-decoration: none;
}

.sdk-obj-perm-policy-link:hover {
  text-decoration: underline;
}

.sdk-obj-perm-control-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.sdk-obj-perm-seg {
  display: inline-flex;
  border: 1px solid var(--sdk-border-color, #d1d5db);
  border-radius: 6px;
  overflow: hidden;
  background: var(--sdk-fill-color-lighter, #f9fafb);
}

.sdk-obj-perm-seg-btn {
  appearance: none;
  border: none;
  border-inline-end: 1px solid var(--sdk-border-color, #d1d5db);
  background: transparent;
  padding: 4px 10px;
  font-size: 12px;
  color: var(--sdk-text-color-regular, #374151);
  cursor: pointer;
}

.sdk-obj-perm-seg-btn:last-child {
  border-inline-end: none;
}

.sdk-obj-perm-seg-btn.is-active {
  background: var(--sdk-color-primary, #2563eb);
  color: #fff;
  font-weight: 500;
}

.sdk-obj-perm-seg-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.sdk-obj-perm-scope-select {
  width: 150px;
}

.sdk-obj-perm-scope-input {
  width: 130px;
}

.sdk-obj-perm-impact {
  font-size: 12px;
  color: var(--sdk-text-color-regular, #374151);
}

.sdk-obj-perm-entries {
  margin-top: 2px;
}

.sdk-obj-perm-source-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}

.sdk-obj-perm-covered-hint {
  margin-top: 4px;
}

.sdk-obj-perm-muted {
  color: var(--sdk-text-color-secondary, #6b7280);
  font-size: 12px;
}

.sdk-obj-perm-auto {
  margin-inline-start: 6px;
}

.sdk-obj-perm-col-actions {
  width: 84px;
  text-align: end;
}

.sdk-obj-perm-footer {
  display: flex;
  justify-content: flex-start;
}

.sdk-obj-perm-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sdk-obj-perm-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sdk-obj-perm-field-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--sdk-text-color-primary, #111827);
}

.sdk-obj-perm-full {
  width: 100%;
}

.sdk-obj-perm-dialog-action {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
</style>
