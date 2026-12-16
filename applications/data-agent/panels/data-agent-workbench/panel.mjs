import { computed, ref, watch } from "vue";
import { appIcon, mountPanel, usePanelContext, usePanelOutput } from "@ontomato/sdk/panel";

const workbenchPath = "/applications/app-data-agent-workbench/workbench";
const taskRef = id => ({ className: "platform:Trigger", primaryKey: id });
const schedulePath = task => task ? `${workbenchPath}?resultTaskId=${encodeURIComponent(task.primaryKey)}` : workbenchPath;

await mountPanel({
  setup() {
    const { instance, currentUser, navigate, notify } = usePanelContext();
    const state = instance.state;
    const values = state.values;
    if (values.value.agentId && !values.value.agent) {
      void state.setState({ agent: { className: "platform:AgentDefinition", primaryKey: values.value.agentId }, filterAgent: values.value.agentId });
    }
    const scheduleTitle = computed(() => values.value.compose === "new" ? "新建定时任务" : values.value.compose === "edit" ? "编辑定时任务" : "定时任务详情");
    const mode = computed(() => values.value.mode || "chat");
    const allTasks = computed(() => values.value.allTasks === true);
    const artifact = computed(() => values.value.artifact);
    const selectedName = usePanelOutput("agents", "selectedLabel");
    const hasReportSkill = usePanelOutput("chat", "reportSkill");
    const chatSessionId = usePanelOutput("chat", "sessionId");
    let sessionSwitchSeq = 0;
    watch(chatSessionId, () => { sessionSwitchSeq += 1; }, { flush: "sync" });
    const chat = ref(null);
    const previewValues = computed(() => (
      hasReportSkill.value === true && artifact.value?.sessionId === chatSessionId.value
        ? {
            async createPpt(message) {
              const component = chat.value?.component;
              if (!component) return;
              const startSwitchSeq = sessionSwitchSeq;
              const previousError = component.sendError;
              try {
                await component.requestArtifactAction(message);
              } catch (error) {
                // Dispatched send failures already appear below the composer; leaving the session
                // (even if switching back before settlement) supersedes this action without a stale toast.
                if (sessionSwitchSeq !== startSwitchSeq) return;
                if (component.sendError && component.sendError !== previousError) return;
                throw error;
              }
            },
          }
        : {}
    ));
    const returnToSchedule = computed(() => Boolean(values.value.resultTaskId && values.value.sessionId));
    const accountName = computed(() => currentUser.value?.displayName || currentUser.value?.userName || "当前用户");
    const set = patch => state.setState(patch);
    const report = error => notify({ kind: "error", text: error instanceof Error ? error.message : String(error) });

    function selectAgent(agent) {
      void set({ agent, agentId: agent.primaryKey, filterAgent: agent.primaryKey, session: null, sessionId: null, resultTaskId: null, draft: "", selectedTask: null, artifact: null, allTasks: false, mode: "chat", compose: null });
    }
    function showAll() {
      void set({ allTasks: true, filterAgent: null, agentId: null, session: null, sessionId: null, resultTaskId: null, draft: "", selectedTask: null, artifact: null, mode: "chat" });
    }
    function newConversation() {
      void set({ session: null, sessionId: null, resultTaskId: null, draft: "", selectedTask: null, artifact: null, mode: "chat", compose: null });
    }
    function openSession(session) {
      void set({ session, sessionId: session.primaryKey, resultTaskId: null, artifact: null, mode: "chat", compose: null });
    }
    function openSchedule(task) {
      void set({ selectedTask: task, scheduleChatPath: schedulePath(task), compose: null, mode: "schedule", artifact: null });
    }
    function newSchedule() {
      void set({ selectedTask: null, mode: "schedule", compose: "new", scheduleValues: values.value.agentId ? { "/agentId": values.value.agentId } : null, createdTask: null, createCancelled: null });
    }
    async function scheduleConversation(conversation) {
      try {
        const instruction = await conversation.initialInstruction();
        void set({ selectedTask: null, mode: "schedule", compose: "new", createdTask: null, createCancelled: null, scheduleValues: { "/task/title": conversation.title || "", "/agentId": conversation.agentId, "/instruction": instruction, "/task/enabled": true } });
      } catch (error) { report(error); }
    }
    function backToChat() { void set({ mode: "chat", compose: null }); }
    function backToSchedule() {
      const task = taskRef(values.value.resultTaskId);
      void set({ mode: "schedule", selectedTask: task, scheduleChatPath: schedulePath(task), resultTaskId: null, compose: null, artifact: null });
    }
    function refreshTasks() { void instance.refreshObjects().catch(report); }

    watch(() => values.value.agent, agent => {
      if (!allTasks.value && agent?.primaryKey) void set({ filterAgent: agent.primaryKey, agentId: agent.primaryKey });
    });
    watch(() => values.value.createdTask, task => {
      if (!task) return;
      void set({ selectedTask: task, scheduleChatPath: schedulePath(task), compose: null, scheduleValues: null });
      refreshTasks();
    });
    watch(() => values.value.createCancelled, cancelled => { if (cancelled) backToChat(); });
    watch(returnToSchedule, showResult => {
      if (showResult && mode.value === "schedule") {
        void set({ mode: "chat", session: null, artifact: null });
      }
    });
    return { appIcon, scheduleTitle, mode, allTasks, artifact, selectedName, chat, previewValues, accountName, returnToSchedule, selectAgent, showAll, newConversation, openSession, openSchedule, newSchedule, scheduleConversation, backToChat, backToSchedule, refreshTasks, openDashboards: () => navigate("/applications/app-data-agent-workbench/dashboards"), openAgents: () => navigate("/applications/app-data-agent-workbench/agents") };
  },
});
