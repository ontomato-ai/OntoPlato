<script setup lang="ts">
import { computed, ref, shallowRef, watch } from "vue";
import { ElMessage } from "element-plus";
import { ElAlert } from "element-plus/es/components/alert/index";
import { ElButton } from "element-plus/es/components/button/index";
import { ElDialog } from "element-plus/es/components/dialog/index";
import { vLoading } from "element-plus/es/components/loading/index";
import { useI18n } from "vue-i18n";
import type { PersonalBoardSavePanelInput, PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import { readPersonalBoardSource, readPersonalBoards, type PersonalBoardSource, type SavePersonalBoardPanel } from "../api";
import { describeBoardChange, parseBoardCandidate, type BoardChange, type BoardEditTarget } from "../board-edit";
import { dialogErrorSummary, pinError, type PinError } from "./utils/pin-error";
import BoardCandidatePreview from "./BoardCandidatePreview.vue";

/**
 * Reviews a candidate personal board an agent turn produced (`*.board.json`) and saves it only on the reader's
 * confirmation, through the registered `personalBoards.savePanel` operation with the revision the candidate was based on.
 *
 * The candidate is checked against the board its conversation was explicitly given to edit before anything of a board is
 * read: a candidate naming any other board is refused without reading it. The stored board is then read, and the reader
 * sees a still preview of the candidate and what it changes. Save is possible only once every check passed; a check that
 * could not run keeps the candidate an unsaved draft and says why. Closing without confirming saves nothing.
 */
const props = defineProps<{
  /** Reads the candidate file's text from the conversation. */
  readCandidate: () => Promise<string>;
  /** The edit target the candidate's conversation holds for the board the candidate names, or null when it holds none. */
  resolveTarget: (candidate: PersonalBoardSavePanelInput) => Promise<BoardEditTarget | null>;
  save: SavePersonalBoardPanel;
}>();
const visible = defineModel<boolean>({ required: true });
const emit = defineEmits<{ saved: [panelId: string] }>();
const { t, locale } = useI18n();

const loading = ref(false);
const saving = ref(false);
const issues = ref<string[]>([]);
/** The parsed candidate, frozen as it was checked: what the reader reviews is exactly what a confirmation saves. */
const candidate = shallowRef<Readonly<PersonalBoardSavePanelInput> | null>(null);
const target = shallowRef<BoardEditTarget | null>(null);
/** The reader's boards, once read; null until then or when the read failed. */
const boards = shallowRef<readonly PersonalBoardSummary[] | null>(null);
const board = shallowRef<PersonalBoardSummary | null>(null);
const current = shallowRef<PersonalBoardSource | null>(null);
const change = shallowRef<BoardChange | null>(null);
const failure = shallowRef<PinError | null>(null);
const failureSummary = computed(() => (failure.value ? dialogErrorSummary(failure.value, t, locale.value) : null));

/** Why the candidate cannot be saved as it is, if it cannot. */
const blocker = computed(() => {
  const value = candidate.value;
  if (!value || loading.value) return null;
  if (!target.value) return failure.value ? t("personalBoard.edit.checkUnavailable") : t("personalBoard.edit.targetMismatch");
  if (target.value.panelId !== value.panelId) return t("personalBoard.edit.targetMismatch");
  if (target.value.expectedRevision !== value.expectedRevision)
    return t("personalBoard.edit.revisionMismatch", { base: value.expectedRevision, expected: target.value.expectedRevision });
  if (!boards.value) return t("personalBoard.edit.checkUnavailable");
  if (!board.value || !board.value.available) return t("personalBoard.edit.notYourBoard");
  if (!board.value.editable || board.value.scope !== "personal") return t("personalBoard.edit.notEditable");
  if (!current.value) return t("personalBoard.edit.checkUnavailable");
  if (current.value.revision !== value.expectedRevision)
    return t("personalBoard.edit.staleRevision", { base: value.expectedRevision, current: current.value.revision });
  return null;
});
const canSave = computed(() =>
  Boolean(candidate.value) && Boolean(current.value) && Boolean(board.value)
  && !failure.value && !blocker.value && !loading.value && !saving.value);

const changeLines = computed(() => {
  const value = change.value;
  if (!value) return [];
  const lines: string[] = [];
  if (value.addedMembers.length) lines.push(t("personalBoard.edit.addedMembers", { names: value.addedMembers.join(", ") }));
  if (value.removedMembers.length) lines.push(t("personalBoard.edit.removedMembers", { names: value.removedMembers.join(", ") }));
  if (value.changedMembers.length) lines.push(t("personalBoard.edit.changedMembers", { names: value.changedMembers.join(", ") }));
  if (value.layoutChanged) lines.push(t("personalBoard.edit.layoutChanged"));
  if (value.scriptChanged) lines.push(t("personalBoard.edit.scriptChanged"));
  if (value.styleChanged) lines.push(t("personalBoard.edit.styleChanged"));
  if (value.textChanged) lines.push(t("personalBoard.edit.textChanged"));
  if (value.newProjections || value.changedProjections)
    lines.push(t("personalBoard.edit.projections", { added: value.newProjections, changed: value.changedProjections }));
  return lines.length ? lines : [t("personalBoard.edit.noChange")];
});

function deepFreeze<T>(value: T): T {
  if (value && typeof value === "object" && !Object.isFrozen(value)) {
    Object.freeze(value);
    for (const item of Object.values(value)) deepFreeze(item);
  }
  return value;
}

let review = 0;
watch(visible, async (open) => {
  if (!open) return;
  const run = ++review;
  const stale = () => run !== review;
  issues.value = [];
  failure.value = null;
  candidate.value = null;
  target.value = null;
  boards.value = null;
  board.value = null;
  current.value = null;
  change.value = null;
  loading.value = true;
  try {
    const parsed = parseBoardCandidate(await props.readCandidate());
    if (stale()) return;
    if (!parsed.ok) {
      issues.value = parsed.issues;
      return;
    }
    const checked = deepFreeze(structuredClone(parsed.candidate));
    candidate.value = checked;
    // Only the board and revision this turn was given may be read: any other board or base revision stops here.
    target.value = await props.resolveTarget(checked);
    if (stale() || !target.value || target.value.panelId !== checked.panelId || target.value.expectedRevision !== checked.expectedRevision) return;
    const list = (await readPersonalBoards()).boards;
    if (stale()) return;
    boards.value = list;
    board.value = list.find((item) => item.panelId === checked.panelId) ?? null;
    if (!board.value?.available || !board.value.editable || board.value.scope !== "personal") return;
    const source = await readPersonalBoardSource(checked.panelId);
    if (stale()) return;
    current.value = source;
    change.value = describeBoardChange(source, checked);
  } catch (error) {
    if (!stale()) failure.value = pinError(error);
  } finally {
    if (!stale()) loading.value = false;
  }
}, { immediate: true });

async function confirm() {
  const checked = candidate.value;
  if (!canSave.value || !checked) return;
  saving.value = true;
  failure.value = null;
  try {
    const saved = await props.save(checked);
    if (!saved) return;
    ElMessage.success(t("personalBoard.edit.saved", { revision: saved.revision }));
    visible.value = false;
    emit("saved", saved.panelId);
  } catch (error) {
    failure.value = pinError(error);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-dialog v-model="visible" :title="t('personalBoard.edit.reviewTitle')" width="min(720px, calc(100vw - 24px))" append-to-body>
    <div v-loading="loading" class="review">
      <template v-if="issues.length">
        <el-alert type="error" :closable="false" :title="t('personalBoard.edit.invalidCandidate')" show-icon />
        <ul class="issues" data-testid="board-candidate-issues">
          <li v-for="issue in issues" :key="issue">{{ issue }}</li>
        </ul>
      </template>
      <template v-else-if="candidate">
        <dl class="facts">
          <dt>{{ t("personalBoard.edit.board") }}</dt>
          <dd>{{ board?.name || candidate.panelId }}</dd>
          <dt>{{ t("personalBoard.edit.baseRevision") }}</dt>
          <dd>{{ candidate.expectedRevision }}<template v-if="current"> · {{ t("personalBoard.edit.currentRevision", { revision: current.revision }) }}</template></dd>
        </dl>
        <el-alert v-if="blocker" type="warning" :closable="false" :title="blocker" show-icon data-testid="board-candidate-blocker" />
        <BoardCandidatePreview v-if="current && change" :candidate="candidate" :current="current" :change="change" />
        <section v-if="changeLines.length" class="changes">
          <h4>{{ t("personalBoard.edit.changes") }}</h4>
          <ul data-testid="board-candidate-changes">
            <li v-for="line in changeLines" :key="line">{{ line }}</li>
          </ul>
        </section>
      </template>
      <div v-if="failureSummary" class="failure" role="alert" data-testid="board-candidate-failure">
        <strong>{{ failureSummary.headline }}</strong>
        <span v-if="failureSummary.detail">{{ failureSummary.detail }}</span>
      </div>
      <p class="draft-note">{{ t("personalBoard.edit.draftNote") }}</p>
    </div>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">{{ t("personalBoard.edit.keepDraft") }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!canSave" data-testid="board-candidate-save" @click="confirm">
        {{ t("personalBoard.edit.confirmSave") }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.review {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 80px;
}
.facts {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 4px 12px;
  margin: 0;
  font-size: var(--text-sm);
}
.facts dt {
  color: var(--el-text-color-secondary);
}
.facts dd {
  margin: 0;
  color: var(--el-text-color-primary);
  min-width: 0;
  overflow-wrap: anywhere;
}
.changes h4 {
  margin: 0 0 4px;
  font-size: var(--text-sm);
  font-weight: 600;
}
.changes ul,
.issues {
  margin: 0;
  padding-inline-start: 18px;
  font-size: var(--text-sm);
  color: var(--el-text-color-regular);
  overflow-wrap: anywhere;
}
.draft-note {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs, 12px);
}
.failure {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--text-sm);
}
.failure strong {
  color: var(--el-color-danger);
  font-weight: 600;
}
</style>
