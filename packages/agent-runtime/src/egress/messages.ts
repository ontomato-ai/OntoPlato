import type { EgressDecisionSource } from "@ontomato/contracts/sandbox-egress";
import type { AgentNotification } from "@ontomato/contracts/agent-channel";

type AgentQuestionOption = NonNullable<AgentNotification["options"]>[number];

type SupportedLanguage = "en" | "zh-CN" | "zh-TW" | "ja" | "de" | "fr" | "it" | "ar";

interface EgressCopy {
  askPrompt(method: string, host: string, path: string): string;
  askTunnelPrompt(host: string): string;
  denyOption: string;
  allowOnceOption: string;
  allowSessionOption: string;
  noticeApprovedOnce(targetSummary: string): string;
  noticeApprovedSession(host: string, targetSummary: string): string;
  noticeDenied(targetSummary: string): string;
  noticeCancelledOrTimeout(targetSummary: string): string;
  errorDomainAllowGuide(targetSummary: string, host: string): string;
  errorDeploymentDenied(targetSummary: string): string;
  errorPrivateNetwork(targetSummary: string, host: string): string;
  errorProtectedNetwork(targetSummary: string): string;
  errorInvalidTarget(host: string): string;
  errorUserDenied(targetSummary: string): string;
  errorApprovalTimeout(targetSummary: string): string;
}

function formatTargetSummary(target: { method: string; host: string; path: string }): string {
  const displayHost = target.host.includes(":") ? `[${target.host}]` : target.host;
  if (target.method === "CONNECT" && !target.path) {
    return `HTTPS ${displayHost}`;
  }
  const safePath = target.path || "/";
  return `${target.method} ${displayHost}${safePath}`;
}

const COPY: Record<SupportedLanguage, EgressCopy> = {
  "zh-CN": {
    askPrompt: (m, h, p) => `沙箱请求访问外部网络：\n- 方法：${m}\n- 目标：${h}\n- 路径：${p}\n\n是否允许本次出网请求？`,
    askTunnelPrompt: (h) => `沙箱请求建立 HTTPS 出网连接：\n- 目标：${h}\n\n是否允许本次出网连接？`,
    denyOption: "拒绝",
    allowOnceOption: "允许本次",
    allowSessionOption: "本次会话允许此域名",
    noticeApprovedOnce: (s) => `已允许本次出网请求：${s}`,
    noticeApprovedSession: (h, s) => `已允许本次会话访问 ${h}（触发请求：${s}）`,
    noticeDenied: (s) => `已拒绝出网请求：${s}`,
    noticeCancelledOrTimeout: (s) => `出网请求确认已超时或取消，未发出请求：${s}`,
    errorDomainAllowGuide: (s, h) => `出网请求被拒绝（${s}）。请域管理员前往「系统设置 → 连接 → 沙箱出网」放行 ${h}。`,
    errorDeploymentDenied: (s) => `出网请求被部署级出网策略拒绝（${s}）。请联系运维或安全管理员调整部署配置。`,
    errorPrivateNetwork: (s, h) => `出网请求被拒绝（${s}）：目标为私网地址。如需访问企业内网服务，请由部署管理员开启 allowPrivateNetworks 并放行 ${h}（部署自身容器网段、回环、链路本地与云元数据地址始终禁止）。`,
    errorProtectedNetwork: (s) => `出网请求被拒绝（${s}）：目标属于永久禁止访问的受保护网络（如部署自身容器网段、回环、链路本地或云元数据地址），不受 allowPrivateNetworks 或放行规则影响。`,
    errorInvalidTarget: (h) => `出网目标非法（${h}）：仅允许合法域名或受策略允许的 IP 地址，禁止单段内部服务名与非法目标。`,
    errorUserDenied: (s) => `发起人拒绝了本次出网请求（${s}）。`,
    errorApprovalTimeout: (s) => `等待发起人确认超时或已取消，未发出出网请求（${s}）。`,
  },
  "zh-TW": {
    askPrompt: (m, h, p) => `沙箱請求存取外部網路：\n- 方法：${m}\n- 目標：${h}\n- 路徑：${p}\n\n是否允許此次出網請求？`,
    askTunnelPrompt: (h) => `沙箱請求建立 HTTPS 出網連線：\n- 目標：${h}\n\n是否允許此次出網連線？`,
    denyOption: "拒絕",
    allowOnceOption: "允許此次",
    allowSessionOption: "此次工作階段允許此網域",
    noticeApprovedOnce: (s) => `已允許此次出網請求：${s}`,
    noticeApprovedSession: (h, s) => `已允許此次工作階段存取 ${h}（觸發請求：${s}）`,
    noticeDenied: (s) => `已拒絕出網請求：${s}`,
    noticeCancelledOrTimeout: (s) => `出網請求確認已逾時或取消，未送出請求：${s}`,
    errorDomainAllowGuide: (s, h) => `出網請求被拒絕（${s}）。請域管理員前往「系統設定 → 連線 → 沙箱出網」放行 ${h}。`,
    errorDeploymentDenied: (s) => `出網請求被部署級出網策略拒絕（${s}）。請聯絡維運或安全管理員調整部署設定。`,
    errorPrivateNetwork: (s, h) => `出網請求被拒絕（${s}）：目標為內網位址。如需存取企業內網服務，請由部署管理員開啟 allowPrivateNetworks 並放行 ${h}（部署自身容器網段、回環、連結本機與雲端中繼資料位址始終禁止）。`,
    errorProtectedNetwork: (s) => `出網請求被拒絕（${s}）：目標屬於永久禁止存取的受保護網路（如部署自身容器網段、回環、連結本機或雲端中繼資料位址），不受 allowPrivateNetworks 或放行規則影響。`,
    errorInvalidTarget: (h) => `出網目標無效（${h}）：僅允許合法網域或策略允許的 IP 位址，禁止單段內部服務名稱與無效目標。`,
    errorUserDenied: (s) => `發起人拒絕了此次出網請求（${s}）。`,
    errorApprovalTimeout: (s) => `等待發起人確認逾時或已取消，未送出出網請求（${s}）。`,
  },
  en: {
    askPrompt: (m, h, p) => `Sandbox requests outbound network access:\n- Method: ${m}\n- Target: ${h}\n- Path: ${p}\n\nAllow this outbound request?`,
    askTunnelPrompt: (h) => `Sandbox requests an HTTPS outbound connection:\n- Target: ${h}\n\nAllow this outbound connection?`,
    denyOption: "Deny",
    allowOnceOption: "Allow once",
    allowSessionOption: "Allow this domain for this session",
    noticeApprovedOnce: (s) => `Allowed outbound request once: ${s}`,
    noticeApprovedSession: (h, s) => `Allowed ${h} for this session (triggered by ${s})`,
    noticeDenied: (s) => `Denied outbound request: ${s}`,
    noticeCancelledOrTimeout: (s) => `Outbound request approval timed out or was cancelled; request not sent: ${s}`,
    errorDomainAllowGuide: (s, h) => `Outbound request denied (${s}). Ask a domain administrator to allow ${h} in System settings -> Connections -> Sandbox egress.`,
    errorDeploymentDenied: (s) => `Outbound request denied by deployment egress policy (${s}). Contact your deployment or security administrator.`,
    errorPrivateNetwork: (s, h) => `Outbound request denied (${s}): target is a private network address. To reach an internal enterprise service, enable allowPrivateNetworks in deployment egress policy and allow ${h} (deployment container subnets, loopback, link-local, and cloud metadata addresses remain permanently blocked).`,
    errorProtectedNetwork: (s) => `Outbound request denied (${s}): target is in a permanently protected network (such as the deployment container subnet, loopback, link-local, or cloud metadata) and cannot be allowed by allowPrivateNetworks or egress rules.`,
    errorInvalidTarget: (h) => `Invalid outbound target (${h}): single-label internal service names and malformed addresses are blocked.`,
    errorUserDenied: (s) => `Outbound request was denied by the initiator (${s}).`,
    errorApprovalTimeout: (s) => `Outbound request approval timed out or was cancelled (${s}).`,
  },
  ja: {
    askPrompt: (m, h, p) => `サンドボックスが外部ネットワークへのアクセスを要求しています：\n- メソッド：${m}\n- 接続先：${h}\n- パス：${p}\n\nこの外部通信を許可しますか？`,
    askTunnelPrompt: (h) => `サンドボックスが HTTPS 外部接続を要求しています：\n- 接続先：${h}\n\nこの接続を許可しますか？`,
    denyOption: "拒否",
    allowOnceOption: "今回のみ許可",
    allowSessionOption: "このセッション中はドメインを許可",
    noticeApprovedOnce: (s) => `今回のみ外部通信を許可しました：${s}`,
    noticeApprovedSession: (h, s) => `このセッション中の ${h} へのアクセスを許可しました（要求：${s}）`,
    noticeDenied: (s) => `外部通信を拒否しました：${s}`,
    noticeCancelledOrTimeout: (s) => `外部通信の確認がタイムアウトまたはキャンセルされたため送信しませんでした：${s}`,
    errorDomainAllowGuide: (s, h) => `外部通信が拒否されました（${s}）。ドメイン管理者に「システム設定 → 接続 → サンドボックス外部通信」で ${h} の許可を依頼してください。`,
    errorDeploymentDenied: (s) => `デプロイの外部通信ポリシーにより拒否されました（${s}）。運用またはセキュリティ管理者にお問い合わせください。`,
    errorPrivateNetwork: (s, h) => `外部通信が拒否されました（${s}）：接続先はプライベートアドレスです。社内サービスへアクセスするにはデプロイ設定で allowPrivateNetworks を有効化し、${h} を許可してください（デプロイ自身のコンテナサブネット、ループバック、リンクローカル、メタデータアドレスは常時禁止）。`,
    errorProtectedNetwork: (s) => `外部通信が拒否されました（${s}）：接続先は常時保護されたネットワーク（デプロイ自身のコンテナサブネット、ループバック、リンクローカル、メタデータアドレスなど）に該当するため、allowPrivateNetworks や許可ルールでは許可できません。`,
    errorInvalidTarget: (h) => `無効な外部通信先です（${h}）：単一ラベルの内部サービス名や不正なアドレスは禁止されています。`,
    errorUserDenied: (s) => `開始者により外部通信が拒否されました（${s}）。`,
    errorApprovalTimeout: (s) => `確認がタイムアウトまたはキャンセルされたため外部通信を中止しました（${s}）。`,
  },
  de: {
    askPrompt: (m, h, p) => `Die Sandbox fordert ausgehenden Netzwerkzugriff an:\n- Methode: ${m}\n- Ziel: ${h}\n- Pfad: ${p}\n\nDiese ausgehende Anfrage erlauben?`,
    askTunnelPrompt: (h) => `Die Sandbox fordert eine ausgehende HTTPS-Verbindung an:\n- Ziel: ${h}\n\nDiese Verbindung erlauben?`,
    denyOption: "Ablehnen",
    allowOnceOption: "Einmal erlauben",
    allowSessionOption: "Domain für diese Sitzung erlauben",
    noticeApprovedOnce: (s) => `Ausgehende Anfrage einmalig erlaubt: ${s}`,
    noticeApprovedSession: (h, s) => `Ziel ${h} für diese Sitzung erlaubt (ausgelöst durch ${s})`,
    noticeDenied: (s) => `Ausgehende Anfrage abgelehnt: ${s}`,
    noticeCancelledOrTimeout: (s) => `Genehmigung für ausgehende Anfrage abgelaufen oder abgebrochen; Anfrage nicht gesendet: ${s}`,
    errorDomainAllowGuide: (s, h) => `Ausgehende Anfrage abgelehnt (${s}). Bitten Sie einen Domain-Administrator, ${h} unter Systemeinstellungen → Verbindungen → Sandbox-Ausgang freizugeben.`,
    errorDeploymentDenied: (s) => `Ausgehende Anfrage durch Bereitstellungsrichtlinie abgelehnt (${s}). Wenden Sie sich an den Betriebs- oder Sicherheitsadministrator.`,
    errorPrivateNetwork: (s, h) => `Ausgehende Anfrage abgelehnt (${s}): Das Ziel ist eine private Netzwerkadresse. Aktivieren Sie allowPrivateNetworks in der Bereitstellungsrichtlinie und erlauben Sie ${h} (Container-Subnetze der Bereitstellung, Loopback-, Link-Local- und Metadatenadressen bleiben dauerhaft gesperrt).`,
    errorProtectedNetwork: (s) => `Ausgehende Anfrage abgelehnt (${s}): Das Ziel gehört zu einem dauerhaft geschützten Netz (z. B. Container-Subnetz der Bereitstellung, Loopback, Link-Local oder Cloud-Metadaten) und kann weder über allowPrivateNetworks noch über Regeln freigegeben werden.`,
    errorInvalidTarget: (h) => `Ungültiges Ziel (${h}): Interne Einzelnamen und ungültige Adressen sind blockiert.`,
    errorUserDenied: (s) => `Ausgehende Anfrage wurde vom Auslöser abgelehnt (${s}).`,
    errorApprovalTimeout: (s) => `Zeitüberschreitung oder Abbruch bei der Freigabe der ausgehenden Anfrage (${s}).`,
  },
  fr: {
    askPrompt: (m, h, p) => `Le bac à sable demande un accès réseau sortant :\n- Méthode : ${m}\n- Cible : ${h}\n- Chemin : ${p}\n\nAutoriser cette requête sortante ?`,
    askTunnelPrompt: (h) => `Le bac à sable demande une connexion HTTPS sortante :\n- Cible : ${h}\n\nAutoriser cette connexion ?`,
    denyOption: "Refuser",
    allowOnceOption: "Autoriser cette fois",
    allowSessionOption: "Autoriser ce domaine pour la session",
    noticeApprovedOnce: (s) => `Requête sortante autorisée une fois : ${s}`,
    noticeApprovedSession: (h, s) => `Cible ${h} autorisée pour cette session (requête : ${s})`,
    noticeDenied: (s) => `Requête sortante refusée : ${s}`,
    noticeCancelledOrTimeout: (s) => `Approbation de la requête sortante expirée ou annulée ; requête non envoyée : ${s}`,
    errorDomainAllowGuide: (s, h) => `Requête sortante refusée (${s}). Demandez à un administrateur de domaine d'autoriser ${h} dans Paramètres système → Connexions → Sortie sandbox.`,
    errorDeploymentDenied: (s) => `Requête sortante refusée par la politique de déploiement (${s}). Contactez votre administrateur.`,
    errorPrivateNetwork: (s, h) => `Requête sortante refusée (${s}) : la cible est une adresse de réseau privé. Activez allowPrivateNetworks au niveau du déploiement et autorisez ${h} (les sous-réseaux de conteneurs du déploiement, bouclage, lien local et métadonnées restent définitivement bloqués).`,
    errorProtectedNetwork: (s) => `Requête sortante refusée (${s}) : la cible appartient à un réseau protégé en permanence (sous-réseau de conteneurs du déploiement, bouclage, lien local ou métadonnées cloud) et ne peut être autorisée par allowPrivateNetworks ni par aucune règle.`,
    errorInvalidTarget: (h) => `Cible sortante invalide (${h}) : les noms de services internes simples et adresses invalides sont bloqués.`,
    errorUserDenied: (s) => `Requête sortante refusée par l'initiateur (${s}).`,
    errorApprovalTimeout: (s) => `Délai d'approbation dépassé ou annulé (${s}).`,
  },
  it: {
    askPrompt: (m, h, p) => `La sandbox richiede accesso alla rete in uscita:\n- Metodo: ${m}\n- Destinazione: ${h}\n- Percorso: ${p}\n\nConsentire questa richiesta in uscita?`,
    askTunnelPrompt: (h) => `La sandbox richiede una connessione HTTPS in uscita:\n- Destinazione: ${h}\n\nConsentire questa connessione?`,
    denyOption: "Rifiuta",
    allowOnceOption: "Consenti una volta",
    allowSessionOption: "Consenti questo dominio per la sessione",
    noticeApprovedOnce: (s) => `Richiesta in uscita consentita una volta: ${s}`,
    noticeApprovedSession: (h, s) => `Destinazione ${h} consentita per questa sessione (richiesta: ${s})`,
    noticeDenied: (s) => `Richiesta in uscita rifiutata: ${s}`,
    noticeCancelledOrTimeout: (s) => `Approvazione della richiesta in uscita scaduta o annullata; richiesta non inviata: ${s}`,
    errorDomainAllowGuide: (s, h) => `Richiesta in uscita rifiutata (${s}). Chiedi a un amministratore di dominio di consentire ${h} in Impostazioni di sistema → Connessioni → Uscita sandbox.`,
    errorDeploymentDenied: (s) => `Richiesta in uscita rifiutata dalla politica di distribuzione (${s}). Contatta l'amministratore.`,
    errorPrivateNetwork: (s, h) => `Richiesta in uscita rifiutata (${s}): la destinazione è un indirizzo di rete privata. Abilita allowPrivateNetworks nella distribuzione e consenti ${h} (le sottoreti container della distribuzione, loopback, link-local e metadati cloud restano bloccati permanentemente).`,
    errorProtectedNetwork: (s) => `Richiesta in uscita rifiutata (${s}): la destinazione appartiene a una rete protetta permanentemente (sottorete container della distribuzione, loopback, link-local o metadati cloud) e non può essere consentita da allowPrivateNetworks o da regole di uscita.`,
    errorInvalidTarget: (h) => `Destinazione in uscita non valida (${h}): i nomi di servizi interni singoli e gli indirizzi non validi sono bloccati.`,
    errorUserDenied: (s) => `Richiesta in uscita rifiutata dall'iniziatore (${s}).`,
    errorApprovalTimeout: (s) => `Approvazione della richiesta in uscita scaduta o annullata (${s}).`,
  },
  ar: {
    askPrompt: (m, h, p) => `تطلب البيئة المعزولة الوصول إلى الشبكة الخارجية:\n- الطريقة: ${m}\n- الهدف: ${h}\n- المسار: ${p}\n\nهل تسمح بهذا الطلب الصادر؟`,
    askTunnelPrompt: (h) => `تطلب البيئة المعزولة اتصال HTTPS صادرًا:\n- الهدف: ${h}\n\nهل تسمح بهذا الاتصال؟`,
    denyOption: "رفض",
    allowOnceOption: "السماح هذه المرة",
    allowSessionOption: "السماح لهذا النطاق في هذه الجلسة",
    noticeApprovedOnce: (s) => `تم السماح بالطلب الصادر هذه المرة: ${s}`,
    noticeApprovedSession: (h, s) => `تم السماح للهدف ${h} خلال هذه الجلسة (الطلب: ${s})`,
    noticeDenied: (s) => `تم رفض الطلب الصادر: ${s}`,
    noticeCancelledOrTimeout: (s) => `انتهت مهلة تأكيد الطلب الصادر أو تم إلغاؤه ولم يُرسل الطلب: ${s}`,
    errorDomainAllowGuide: (s, h) => `تم رفض الطلب الصادر (${s}). اطلب من مسؤول النطاق السماح للهدف ${h} في إعدادات النظام ← الاتصالات ← خروج البيئة المعزولة.`,
    errorDeploymentDenied: (s) => `تم رفض الطلب الصادر بموجب سياسة النشر (${s}). تواصل مع مسؤول التشغيل أو الأمان.`,
    errorPrivateNetwork: (s, h) => `تم رفض الطلب الصادر (${s}): الهدف عنوان شبكة خاصة. للوصول إلى خدمة داخلية، فعّل allowPrivateNetworks في سياسة النشر واسمح للهدف ${h} (تظل شبكات حاويات النشر وعناوين الاسترجاع والربط المحلي والبيانات الوصفية محظورة بشكل دائم).`,
    errorProtectedNetwork: (s) => `تم رفض الطلب الصادر (${s}): ينتمي الهدف إلى شبكة محمية بشكل دائم (مثل شبكة حاويات النشر أو عنوان الاسترجاع أو الربط المحلي أو البيانات الوصفية السحابية)، ولا يمكن السماح به عبر allowPrivateNetworks أو قواعد الخروج.`,
    errorInvalidTarget: (h) => `هدف صادر غير صالح (${h}): تُحظر أسماء الخدمات الداخلية المفردة والعناوين غير الصالحة.`,
    errorUserDenied: (s) => `رفض المُبادر الطلب الصادر (${s}).`,
    errorApprovalTimeout: (s) => `انتهت مهلة موافقة المُبادر أو تم الإلغاء (${s}).`,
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
  const message =
    target.method === "CONNECT" && !target.path
      ? copy.askTunnelPrompt(target.host)
      : copy.askPrompt(target.method, target.host, target.path || "/");
  return {
    message,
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
  const summary = formatTargetSummary(target);
  switch (outcome) {
    case "approved_once":
      return copy.noticeApprovedOnce(summary);
    case "approved_session":
      return copy.noticeApprovedSession(target.host, summary);
    case "denied":
      return copy.noticeDenied(summary);
    case "cancelled_or_timeout":
      return copy.noticeCancelledOrTimeout(summary);
  }
}

export function egressDenialMessage(
  language: string | undefined,
  source: EgressDecisionSource,
  target: { method: string; host: string; path: string },
  options?: { permanentlyBlocked?: boolean },
): string {
  const copy = COPY[normalizeLang(language)];
  const summary = formatTargetSummary(target);
  switch (source) {
    case "deployment_disabled":
    case "deployment_rule":
    case "deployment_locked_default":
      return copy.errorDeploymentDenied(summary);
    case "private_network_blocked":
      return options?.permanentlyBlocked
        ? copy.errorProtectedNetwork(summary)
        : copy.errorPrivateNetwork(summary, target.host);
    case "invalid_target":
      return copy.errorInvalidTarget(target.host);
    case "user_denied":
      return copy.errorUserDenied(summary);
    case "approval_timeout":
    case "approval_cancelled":
      return copy.errorApprovalTimeout(summary);
    case "domain_rule":
    case "default_policy":
    case "approval_unavailable":
    default:
      return copy.errorDomainAllowGuide(summary, target.host);
  }
}
