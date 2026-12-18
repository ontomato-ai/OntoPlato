<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { ElButton } from "element-plus/es/components/button/index";
import { ElDialog } from "element-plus/es/components/dialog/index";
import { ElForm, ElFormItem } from "element-plus/es/components/form/index";
import { ElInput } from "element-plus/es/components/input/index";
import { vLoading } from "element-plus/es/components/loading/index";
import { ElOption, ElSelect } from "element-plus/es/components/select/index";
import { useI18n } from "vue-i18n";
import type { PersonalBoardPinInput, PersonalBoardPinResult, PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import { acceptsPins, readPersonalBoards, type PinToBoard } from "../api";
import { dialogErrorSummary, pinError, type PinError } from "./utils/pin-error";

/**
 * Pins one conversation result (a chart file or a dataset) to a personal board. Only a standard board the reader can
 * edit takes the pin, into one of its groups; a custom-layout board is listed but cannot be chosen, because a pin never
 * inserts into a freely authored panel. The reader may instead name a new board tab. The pin sends the artifact
 * reference and the chosen target only: the server reads and verifies the artifact itself.
 */
const props = defineProps<{
  kind: Extract<PersonalBoardPinInput["kind"], "chart" | "dataset">;
  sessionId: string;
  runId: string;
  artifactId: string;
  /** The result's name as the conversation shows it. */
  title: string;
  /** A chart's own caption, preferred over the file name as the pinned item's title. */
  caption?: string;
  pin: PinToBoard;
}>();
const visible = defineModel<boolean>({ required: true });
const emit = defineEmits<{ pinned: [result: PersonalBoardPinResult] }>();
const { t, locale } = useI18n();

const NEW = "__new__";
const boards = ref<PersonalBoardSummary[]>([]);
const boardId = ref<string>(NEW);
const groupId = ref("");
const boardName = ref("");
const loading = ref(false);
const loadFailed = ref(false);
const saving = ref(false);
const failure = ref<PinError | null>(null);
const failureSummary = computed(() => (failure.value ? dialogErrorSummary(failure.value, t, locale.value) : null));

const creating = computed(() => boardId.value === NEW);
const chosenBoard = computed(() => boards.value.find((board) => board.panelId === boardId.value) ?? null);
const groups = computed(() => chosenBoard.value?.groups ?? []);
const hasCustomBoards = computed(() => boards.value.some((board) => board.available && board.layoutKind === "custom"));
const itemTitle = computed(() => (props.caption?.trim() || props.title.trim()).slice(0, 200));
const canConfirm = computed(() => !loading.value && !saving.value
  && (creating.value ? boardName.value.trim().length > 0 : Boolean(chosenBoard.value && acceptsPins(chosenBoard.value))));

function boardLabel(board: PersonalBoardSummary) {
  if (!board.available) return t("personalBoard.pin.unavailableBoard", { name: board.name });
  if (board.layoutKind === "custom") return t("personalBoard.pin.customBoard", { name: board.name });
  if (!board.editable) return t("personalBoard.pin.readOnlyBoard", { name: board.name });
  return board.name;
}

watch(visible, async (open) => {
  if (!open) return;
  failure.value = null;
  loadFailed.value = false;
  boardName.value = itemTitle.value || t("personalBoard.pin.defaultBoardName");
  loading.value = true;
  try {
    const answer = await readPersonalBoards();
    boards.value = answer.boards;
    const selected = answer.boards.find((board) => board.panelId === answer.selectedPanelId && acceptsPins(board));
    boardId.value = (selected ?? answer.boards.find(acceptsPins))?.panelId ?? NEW;
  } catch {
    // The reader can still pin into a new board; the list only offers existing targets.
    boards.value = [];
    boardId.value = NEW;
    loadFailed.value = true;
  } finally {
    loading.value = false;
  }
}, { immediate: true });

watch(chosenBoard, (board) => {
  groupId.value = board?.groups?.[0]?.id ?? "";
});

async function confirm() {
  if (!canConfirm.value) return;
  saving.value = true;
  failure.value = null;
  const name = boardName.value.trim();
  const input: PersonalBoardPinInput = {
    sessionId: props.sessionId,
    runId: props.runId,
    artifactId: props.artifactId,
    kind: props.kind,
    ...(creating.value
      ? { boardName: name.slice(0, 200) }
      : { boardPanelId: boardId.value, ...(groupId.value ? { groupId: groupId.value } : {}) }),
    ...(itemTitle.value ? { title: itemTitle.value } : {}),
  };
  try {
    const result = await props.pin(input);
    if (!result) return;
    if (result.createdBoard) {
      // A chosen board that could no longer take the pin made the server open a new standard tab: say so plainly.
      ElMessage.success(creating.value
        ? t("personalBoard.pin.createdNamedBoard", { name })
        : t("personalBoard.pin.createdBoard"));
    } else {
      ElMessage.success(t(result.skipped ? "conversationResults.pinnedToBoardWithSkipped" : "conversationResults.pinnedToBoard"));
    }
    visible.value = false;
    emit("pinned", result);
  } catch (error) {
    failure.value = pinError(error);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-dialog v-model="visible" :title="t('conversationResults.pinToBoard')" width="min(460px, calc(100vw - 24px))" append-to-body>
    <p class="pin-title">{{ itemTitle || title }}</p>
    <el-form v-loading="loading" label-position="top" :disabled="saving" @submit.prevent>
      <el-form-item :label="t('personalBoard.pin.board')">
        <el-select v-model="boardId" class="full" data-testid="pin-board-select">
          <el-option :value="NEW" :label="t('personalBoard.pin.newBoard')" />
          <el-option
            v-for="board in boards"
            :key="board.panelId"
            :value="board.panelId"
            :label="boardLabel(board)"
            :disabled="!acceptsPins(board)"
          />
        </el-select>
        <p v-if="hasCustomBoards" class="hint" data-testid="pin-custom-hint">{{ t("personalBoard.pin.customHint") }}</p>
        <p v-if="loadFailed" class="hint">{{ t("personalBoard.pin.loadFailed") }}</p>
      </el-form-item>
      <el-form-item v-if="creating" :label="t('personalBoard.pin.newBoardName')" required>
        <el-input v-model="boardName" maxlength="200" data-testid="pin-board-name" />
      </el-form-item>
      <el-form-item v-else-if="groups.length > 0" :label="t('personalBoard.pin.group')">
        <el-select v-model="groupId" class="full" data-testid="pin-group-select">
          <el-option v-for="group in groups" :key="group.id" :value="group.id" :label="group.title || t('personalBoard.pin.untitledGroup')" />
        </el-select>
      </el-form-item>
    </el-form>
    <p v-if="saving" class="processing" role="status">{{ t("personalBoard.pin.pinning") }}</p>
    <div v-if="failureSummary" class="failure" role="alert">
      <strong>{{ failureSummary.headline }}</strong>
      <span v-if="failureSummary.detail">{{ failureSummary.detail }}</span>
    </div>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!canConfirm" data-testid="pin-confirm" @click="confirm">
        {{ t("common.confirmWorkbenchAction") }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.pin-title {
  margin: 0 0 14px;
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
}
.full {
  width: 100%;
}
.hint {
  margin: 6px 0 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs, 12px);
  line-height: 1.5;
}
.processing {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
}
.failure {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
}
.failure strong {
  color: var(--el-color-danger);
  font-weight: 600;
}
</style>
