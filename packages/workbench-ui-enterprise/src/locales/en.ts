// 从原前端词条按已迁入页面的实际使用键生成；后续页面迁入时随之补充。
export default {
  ops: {"diagnosis": "Diagnosis chat", "title": "Self-operations workbench", "turns": "Turn evidence", "logs": "Live logs", "tests": "Automated tests", "results": "Test results", "cases": "Test cases", "dsl": "DSL execution", "knowledge": "Operations knowledge", "feedback": "User feedback", "back": "Back to administration", "references": "Evidence references", "referenceHint": "The download is a list of references and excludes log text; reading stays limited by source permissions and retention.", "legacy": "The legacy workspace has no runtime references yet; refresh to resolve the current evidence.", "diagnose": "Diagnose", "refresh": "Refresh references", "greeting": "What should we diagnose?", "placeholder": "Describe what went wrong, or paste a Turn key\u2026", "context": "(Current page: {page})", "contextTurn": "Turn {key}", "contextRun": "test run {run}", "contextCase": "case {case} of test run {run}"},
  "mcp": {
    "publishedAuthHint": "Connect with a platform API key to discover agents, start tasks and retrieve results.",
    "opsPublishedAuthHint": "Callers need an API key or a login token, plus the observability (observer) permission. Call send with a message to start a session; pass the returned sessionId to continue it, and call send with only the sessionId to fetch the result of a run that is still in progress."
  },
  "workbenchLanguages": {
    "ja": "日本語",
    "zhCN": "简体中文",
    "zhTW": "繁體中文"
  },
  "admin": {
    "deletedSuccess": "Deleted successfully",
    "skillExists": "Skill 【{id}】already exists, overwrite?"
  },
  // 公共仓的 assistant 词条由公共分支维护；这两个键在企业装配的公共英文包尚未带上时先由本 overlay 提供，
  // 保证企业有效词包的 en 与其余七语键集一致。公共仓合入后同名叶子被公共英文包覆盖为同一文案。
  "assistant": {
    "chartUndated": "Undated",
    "noChartRows": "No rows to draw."
  },
  "common": {
    "edit": "Edit",
    "unnamed": "Unnamed",
    "tip": "Tip",
    "pleaseFillRequired": "Please Fill Required",
    "selectField": "Select Field",
    "value": "Value",
    "enterDsName": "Enter Ds Name",
    "enterHost": "Enter Host",
    "enterDbName": "Enter Db Name",
    "enterUsername": "Enter Username",
    "enterPassword": "Enter Password"
  },
  "hotData": {
    "servicesWithCount": "{n} services"
  },
  "dataBrowser": {
    "eq": "Eq",
    "ne": "Ne",
    "contains": "Contains",
    "gt": "Gt",
    "lt": "Lt",
    "addCondition": "Add Condition",
    "gte": "Gte",
    "lte": "Lte",
    "null": "Null",
    "operator": "Operator"
  },
  "dsl": {
    "mqlStatement": "MQL Statement",
    "noMql": "No MQL"
  },
  "platform": {
    "formRemoveChoice": "Remove {label}",
    "formSearchOptions": "Search options",
    "formCreateOption": "Add a custom option",
    "formSelectFiltered": "Select all matching options",
    "formClearFiltered": "Clear matching options",
    "formMatrixSetAll": "Set all rows to {label}",
    "formMatrixRowNoLonger": "Row no longer offered",
    "apps": "Applications",
    "expandRail": "Pin sidebar",
    "collapseRail": "Unpin sidebar",
    "account": "Account",
    "signOut": "Log out",
    "language": "Language",
    "themeLight": "Light",
    "themeDark": "Dark",
    "save": "Save",
    "discard": "Discard",
    "unsavedChanges": "Unsaved changes",
    "openInNewTab": "Opens in a new tab",
    "pages": "Pages",
    "agentPlatform": "Agent platform",
    "operations": "Operations diagnosis",
    "governance": "Knowledge governance",
    "objectBrowser": "Object browser",
    "ontologyManager": "Ontology manager",
    "schedules": "Task triggers",
    "permissions": "Permissions",
    "settings": "System settings",
    "dataGovernance": "Data governance platform"
  },
  "stores": {
    "fetchMenuPermissionFailed": "Fetch Menu Permission Failed"
  },
  "user": {
    "notLoggedIn": "Not logged in",
    "loggedOut": "Logged out",
    "logoutConfirm": "Are you sure you want to log out?",
    "logoutConfirmTitle": "Logout Confirmation",
    "logoutFailed": "Logout failed"
  }
};
