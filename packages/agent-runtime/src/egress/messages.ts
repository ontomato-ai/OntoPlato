import type { EgressDecisionSource } from "@ontomato/contracts/sandbox-egress";
import type { AgentNotification } from "@ontomato/contracts/agent-channel";

type AgentQuestionOption = NonNullable<AgentNotification["options"]>[number];

type SupportedLanguage = "en" | "zh-CN" | "zh-TW" | "ja" | "de" | "fr" | "it" | "ar";

interface EgressCopy {
  askPrompt(method: string, host: string, path: string): string;
  denyOption: string;
  allowOnceOption: string;
  allowSessionOption: string;
  noticeApprovedOnce(method: string, host: string, path: string): string;
  noticeApprovedSession(method: string, host: string, path: string): string;
  noticeDenied(method: string, host: string, path: string): string;
  noticeCancelledOrTimeout(method: string, host: string, path: string): string;
  errorDomainAllowGuide(method: string, host: string, path: string): string;
  errorDeploymentDenied(method: string, host: string, path: string): string;
  errorPrivateNetwork(method: string, host: string, path: string): string;
  errorInvalidTarget(host: string): string;
  errorUserDenied(method: string, host: string, path: string): string;
  errorApprovalTimeout(method: string, host: string, path: string): string;
}

const COPY: Record<SupportedLanguage, EgressCopy> = {
  "zh-CN": {
    askPrompt: (m, h, p) => `沙箱请求访问外部网络：\n- 方法：${m}\n- 域名：${h}\n- 路径：${p}\n\n是否允许本次出网请求？`,
    denyOption: "拒绝",
    allowOnceOption: "允许本次",
    allowSessionOption: "本次会话允许此域名",
    noticeApprovedOnce: (m, h, p) => `已允许本次出网请求：${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `已允许本次会话访问域名 ${h}（触发请求：${m} ${h}${p}）`,
    noticeDenied: (m, h, p) => `已拒绝出网请求：${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `出网请求确认已超时或取消，未发出请求：${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `出网请求被拒绝（${m} ${h}${p}）。请域管理员前往「系统设置 → 连接 → 沙箱出网」放行域名 ${h}。`,
    errorDeploymentDenied: (m, h, p) => `出网请求被部署级出网策略拒绝（${m} ${h}${p}）。请联系运维或安全管理员调整部署配置。`,
    errorPrivateNetwork: (m, h, p) => `出网请求被拒绝（${m} ${h}${p}）：目标解析到内网或受保护地址。如需访问企业内网 API，请由部署管理员开启 allowPrivateNetworks 并放行域名 ${h}。`,
    errorInvalidTarget: (h) => `出网目标非法（${h}）：仅允许通过域名访问外部 HTTP/HTTPS 服务，禁止直连 IP 或内部服务名。`,
    errorUserDenied: (m, h, p) => `发起人拒绝了本次出网请求（${m} ${h}${p}）。`,
    errorApprovalTimeout: (m, h, p) => `等待发起人确认超时或已取消，未发出出网请求（${m} ${h}${p}）。`,
  },
  "zh-TW": {
    askPrompt: (m, h, p) => `沙箱請求存取外部網路：\n- 方法：${m}\n- 網域：${h}\n- 路徑：${p}\n\n是否允許此次出網請求？`,
    denyOption: "拒絕",
    allowOnceOption: "允許此次",
    allowSessionOption: "此次工作階段允許此網域",
    noticeApprovedOnce: (m, h, p) => `已允許此次出網請求：${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `已允許此次工作階段存取網域 ${h}（觸發請求：${m} ${h}${p}）`,
    noticeDenied: (m, h, p) => `已拒絕出網請求：${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `出網請求確認已逾時或取消，未送出請求：${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `出網請求被拒絕（${m} ${h}${p}）。請域管理員前往「系統設定 → 連線 → 沙箱出網」放行網域 ${h}。`,
    errorDeploymentDenied: (m, h, p) => `出網請求被部署級出網策略拒絕（${m} ${h}${p}）。請聯絡維運或安全管理員調整部署設定。`,
    errorPrivateNetwork: (m, h, p) => `出網請求被拒絕（${m} ${h}${p}）：目標解析到內網或受保護位址。如需存取企業內網 API，請由部署管理員開啟 allowPrivateNetworks 並放行網域 ${h}。`,
    errorInvalidTarget: (h) => `出網目標無效（${h}）：僅允許透過網域存取外部 HTTP/HTTPS 服務，禁止直連 IP 或內部服務名稱。`,
    errorUserDenied: (m, h, p) => `發起人拒絕了此次出網請求（${m} ${h}${p}）。`,
    errorApprovalTimeout: (m, h, p) => `等待發起人確認逾時或已取消，未送出出網請求（${m} ${h}${p}）。`,
  },
  en: {
    askPrompt: (m, h, p) => `Sandbox requests outbound network access:\n- Method: ${m}\n- Domain: ${h}\n- Path: ${p}\n\nAllow this outbound request?`,
    denyOption: "Deny",
    allowOnceOption: "Allow once",
    allowSessionOption: "Allow this domain for this session",
    noticeApprovedOnce: (m, h, p) => `Allowed outbound request once: ${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `Allowed ${h} for this session (triggered by ${m} ${h}${p})`,
    noticeDenied: (m, h, p) => `Denied outbound request: ${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `Outbound request approval timed out or was cancelled; request not sent: ${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `Outbound request denied (${m} ${h}${p}). Ask a domain administrator to allow ${h} in System settings -> Connections -> Sandbox egress.`,
    errorDeploymentDenied: (m, h, p) => `Outbound request denied by deployment egress policy (${m} ${h}${p}). Contact your deployment or security administrator.`,
    errorPrivateNetwork: (m, h, p) => `Outbound request denied (${m} ${h}${p}): target resolved to a private or protected address. To reach an internal enterprise API, enable allowPrivateNetworks in deployment egress policy and allow ${h}.`,
    errorInvalidTarget: (h) => `Invalid outbound target (${h}): only domain-based HTTP/HTTPS targets are permitted; direct IPs and internal service names are blocked.`,
    errorUserDenied: (m, h, p) => `Outbound request was denied by the initiator (${m} ${h}${p}).`,
    errorApprovalTimeout: (m, h, p) => `Outbound request approval timed out or was cancelled (${m} ${h}${p}).`,
  },
  ja: {
    askPrompt: (m, h, p) => `サンドボックスが外部ネットワークへのアクセスを要求しています：\n- メソッド：${m}\n- ドメイン：${h}\n- パス：${p}\n\nこの外部通信を許可しますか？`,
    denyOption: "拒否",
    allowOnceOption: "今回のみ許可",
    allowSessionOption: "このセッション中はドメインを許可",
    noticeApprovedOnce: (m, h, p) => `今回のみ外部通信を許可しました：${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `このセッション中のドメイン ${h} へのアクセスを許可しました（要求：${m} ${h}${p}）`,
    noticeDenied: (m, h, p) => `外部通信を拒否しました：${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `外部通信の確認がタイムアウトまたはキャンセルされたため送信しませんでした：${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `外部通信が拒否されました（${m} ${h}${p}）。ドメイン管理者に「システム設定 → 接続 → サンドボックス外部通信」で ${h} の許可を依頼してください。`,
    errorDeploymentDenied: (m, h, p) => `デプロイの外部通信ポリシーにより拒否されました（${m} ${h}${p}）。運用またはセキュリティ管理者にお問い合わせください。`,
    errorPrivateNetwork: (m, h, p) => `外部通信が拒否されました（${m} ${h}${p}）：接続先がプライベートまたは保護されたアドレスに解決されました。社内 API にアクセスするにはデプロイ設定で allowPrivateNetworks を有効化し、${h} を許可してください。`,
    errorInvalidTarget: (h) => `無効な外部通信先です（${h}）：ドメイン指定の HTTP/HTTPS のみ許可され、直接 IP や内部サービス名は禁止されています。`,
    errorUserDenied: (m, h, p) => `開始者により外部通信が拒否されました（${m} ${h}${p}）。`,
    errorApprovalTimeout: (m, h, p) => `確認がタイムアウトまたはキャンセルされたため外部通信を中止しました（${m} ${h}${p}）。`,
  },
  de: {
    askPrompt: (m, h, p) => `Die Sandbox fordert ausgehenden Netzwerkzugriff an:\n- Methode: ${m}\n- Domain: ${h}\n- Pfad: ${p}\n\nDiese ausgehende Anfrage erlauben?`,
    denyOption: "Ablehnen",
    allowOnceOption: "Einmal erlauben",
    allowSessionOption: "Domain für diese Sitzung erlauben",
    noticeApprovedOnce: (m, h, p) => `Ausgehende Anfrage einmalig erlaubt: ${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `Domain ${h} für diese Sitzung erlaubt (ausgelöst durch ${m} ${h}${p})`,
    noticeDenied: (m, h, p) => `Ausgehende Anfrage abgelehnt: ${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `Genehmigung für ausgehende Anfrage abgelaufen oder abgebrochen; Anfrage nicht gesendet: ${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `Ausgehende Anfrage abgelehnt (${m} ${h}${p}). Bitten Sie einen Domain-Administrator, ${h} unter Systemeinstellungen → Verbindungen → Sandbox-Ausgang freizugeben.`,
    errorDeploymentDenied: (m, h, p) => `Ausgehende Anfrage durch Bereitstellungsrichtlinie abgelehnt (${m} ${h}${p}). Wenden Sie sich an den Betriebs- oder Sicherheitsadministrator.`,
    errorPrivateNetwork: (m, h, p) => `Ausgehende Anfrage abgelehnt (${m} ${h}${p}): Ziel löst auf eine private oder geschützte Adresse auf. Aktivieren Sie allowPrivateNetworks in der Bereitstellungsrichtlinie und erlauben Sie ${h}.`,
    errorInvalidTarget: (h) => `Ungültiges Ziel (${h}): Nur domainbasierte HTTP/HTTPS-Ziele sind erlaubt; direkte IPs und interne Dienstnamen sind blockiert.`,
    errorUserDenied: (m, h, p) => `Ausgehende Anfrage wurde vom Auslöser abgelehnt (${m} ${h}${p}).`,
    errorApprovalTimeout: (m, h, p) => `Zeitüberschreitung oder Abbruch bei der Freigabe der ausgehenden Anfrage (${m} ${h}${p}).`,
  },
  fr: {
    askPrompt: (m, h, p) => `Le bac à sable demande un accès réseau sortant :\n- Méthode : ${m}\n- Domaine : ${h}\n- Chemin : ${p}\n\nAutoriser cette requête sortante ?`,
    denyOption: "Refuser",
    allowOnceOption: "Autoriser cette fois",
    allowSessionOption: "Autoriser ce domaine pour la session",
    noticeApprovedOnce: (m, h, p) => `Requête sortante autorisée une fois : ${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `Domaine ${h} autorisé pour cette session (requête : ${m} ${h}${p})`,
    noticeDenied: (m, h, p) => `Requête sortante refusée : ${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `Approbation de la requête sortante expirée ou annulée ; requête non envoyée : ${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `Requête sortante refusée (${m} ${h}${p}). Demandez à un administrateur de domaine d'autoriser ${h} dans Paramètres système → Connexions → Sortie sandbox.`,
    errorDeploymentDenied: (m, h, p) => `Requête sortante refusée par la politique de déploiement (${m} ${h}${p}). Contactez votre administrateur.`,
    errorPrivateNetwork: (m, h, p) => `Requête sortante refusée (${m} ${h}${p}) : la cible pointe vers une adresse privée ou protégée. Activez allowPrivateNetworks au niveau du déploiement et autorisez ${h}.`,
    errorInvalidTarget: (h) => `Cible sortante invalide (${h}) : seuls les domaines HTTP/HTTPS sont autorisés ; les IP directes et noms de services internes sont bloqués.`,
    errorUserDenied: (m, h, p) => `Requête sortante refusée par l'initiateur (${m} ${h}${p}).`,
    errorApprovalTimeout: (m, h, p) => `Délai d'approbation dépassé ou annulé (${m} ${h}${p}).`,
  },
  it: {
    askPrompt: (m, h, p) => `La sandbox richiede accesso alla rete in uscita:\n- Metodo: ${m}\n- Dominio: ${h}\n- Percorso: ${p}\n\nConsentire questa richiesta in uscita?`,
    denyOption: "Rifiuta",
    allowOnceOption: "Consenti una volta",
    allowSessionOption: "Consenti questo dominio per la sessione",
    noticeApprovedOnce: (m, h, p) => `Richiesta in uscita consentita una volta: ${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `Dominio ${h} consentito per questa sessione (richiesta: ${m} ${h}${p})`,
    noticeDenied: (m, h, p) => `Richiesta in uscita rifiutata: ${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `Approvazione della richiesta in uscita scaduta o annullata; richiesta non inviata: ${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `Richiesta in uscita rifiutata (${m} ${h}${p}). Chiedi a un amministratore di dominio di consentire ${h} in Impostazioni di sistema → Connessioni → Uscita sandbox.`,
    errorDeploymentDenied: (m, h, p) => `Richiesta in uscita rifiutata dalla politica di distribuzione (${m} ${h}${p}). Contatta l'amministratore.`,
    errorPrivateNetwork: (m, h, p) => `Richiesta in uscita rifiutata (${m} ${h}${p}): la destinazione risolve a un indirizzo privato o protetto. Abilita allowPrivateNetworks nella configurazione di distribuzione e consenti ${h}.`,
    errorInvalidTarget: (h) => `Destinazione in uscita non valida (${h}): sono consentiti solo domini HTTP/HTTPS; IP diretti e nomi di servizi interni sono bloccati.`,
    errorUserDenied: (m, h, p) => `Richiesta in uscita rifiutata dall'iniziatore (${m} ${h}${p}).`,
    errorApprovalTimeout: (m, h, p) => `Approvazione della richiesta in uscita scaduta o annullata (${m} ${h}${p}).`,
  },
  ar: {
    askPrompt: (m, h, p) => `تطلب البيئة المعزولة الوصول إلى الشبكة الخارجية:\n- الطريقة: ${m}\n- النطاق: ${h}\n- المسار: ${p}\n\nهل تسمح بهذا الطلب الصادر؟`,
    denyOption: "رفض",
    allowOnceOption: "السماح هذه المرة",
    allowSessionOption: "السماح لهذا النطاق في هذه الجلسة",
    noticeApprovedOnce: (m, h, p) => `تم السماح بالطلب الصادر هذه المرة: ${m} ${h}${p}`,
    noticeApprovedSession: (m, h, p) => `تم السماح للنطاق ${h} خلال هذه الجلسة (الطلب: ${m} ${h}${p})`,
    noticeDenied: (m, h, p) => `تم رفض الطلب الصادر: ${m} ${h}${p}`,
    noticeCancelledOrTimeout: (m, h, p) => `انتهت مهلة تأكيد الطلب الصادر أو تم إلغاؤه ولم يُرسل الطلب: ${m} ${h}${p}`,
    errorDomainAllowGuide: (m, h, p) => `تم رفض الطلب الصادر (${m} ${h}${p}). اطلب من مسؤول النطاق السماح للنطاق ${h} في إعدادات النظام ← الاتصالات ← خروج البيئة المعزولة.`,
    errorDeploymentDenied: (m, h, p) => `تم رفض الطلب الصادر بموجب سياسة النشر (${m} ${h}${p}). تواصل مع مسؤول التشغيل أو الأمان.`,
    errorPrivateNetwork: (m, h, p) => `تم رفض الطلب الصادر (${m} ${h}${p}): يشير الهدف إلى عنوان شبكة خاصة أو محمية. للوصول إلى واجهة داخلية، فعّل allowPrivateNetworks في سياسة النشر واسمح للنطاق ${h}.`,
    errorInvalidTarget: (h) => `هدف صادر غير صالح (${h}): يُسمح فقط بنطاقات HTTP/HTTPS وتُحظر عناوين IP المباشرة وأسماء الخدمات الداخلية.`,
    errorUserDenied: (m, h, p) => `رفض المُبادر الطلب الصادر (${m} ${h}${p}).`,
    errorApprovalTimeout: (m, h, p) => `انتهت مهلة موافقة المُبادر أو تم الإلغاء (${m} ${h}${p}).`,
  },
};

function normalizeLang(language: string | undefined): SupportedLanguage {
  const lower = (language ?? "en").trim().toLowerCase();
  if (lower.startsWith("zh-tw") || lower.startsWith("zh-hk") || lower.startsWith("zh-hant")) return "zh-TW";
  if (lower.startsWith("zh")) return "zh-CN";
  if (lower.startsWith("ja")) return "ja";
  if (lower.startsWith("de")) return "de";
  if (lower.startsWith("fr")) return "fr";
  if (lower.startsWith("it")) return "it";
  if (lower.startsWith("ar")) return "ar";
  return "en";
}

export function egressAskQuestion(
  language: string | undefined,
  target: { method: string; host: string; path: string },
): { message: string; defaultAssumption: string; options: AgentQuestionOption[] } {
  const copy = COPY[normalizeLang(language)];
  const safePath = target.path || "/";
  return {
    message: copy.askPrompt(target.method, target.host, safePath),
    defaultAssumption: copy.denyOption,
    options: [
      { label: copy.denyOption, isDefault: true },
      { label: copy.allowOnceOption },
      { label: copy.allowSessionOption },
    ],
  };
}

export function egressSettlementNotice(
  language: string | undefined,
  outcome: "approved_once" | "approved_session" | "denied" | "cancelled_or_timeout",
  target: { method: string; host: string; path: string },
): string {
  const copy = COPY[normalizeLang(language)];
  const safePath = target.path || "/";
  switch (outcome) {
    case "approved_once":
      return copy.noticeApprovedOnce(target.method, target.host, safePath);
    case "approved_session":
      return copy.noticeApprovedSession(target.method, target.host, safePath);
    case "denied":
      return copy.noticeDenied(target.method, target.host, safePath);
    case "cancelled_or_timeout":
      return copy.noticeCancelledOrTimeout(target.method, target.host, safePath);
  }
}

export function egressDenialMessage(
  language: string | undefined,
  source: EgressDecisionSource,
  target: { method: string; host: string; path: string },
): string {
  const copy = COPY[normalizeLang(language)];
  const safePath = target.path || "/";
  switch (source) {
    case "deployment_disabled":
    case "deployment_rule":
    case "deployment_locked_default":
      return copy.errorDeploymentDenied(target.method, target.host, safePath);
    case "private_network_blocked":
      return copy.errorPrivateNetwork(target.method, target.host, safePath);
    case "invalid_target":
      return copy.errorInvalidTarget(target.host);
    case "user_denied":
      return copy.errorUserDenied(target.method, target.host, safePath);
    case "approval_timeout":
    case "approval_cancelled":
      return copy.errorApprovalTimeout(target.method, target.host, safePath);
    case "domain_rule":
    case "default_policy":
    case "approval_unavailable":
    default:
      return copy.errorDomainAllowGuide(target.method, target.host, safePath);
  }
}
