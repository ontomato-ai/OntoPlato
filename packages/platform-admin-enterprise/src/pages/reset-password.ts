import { ElMessage, ElMessageBox } from "element-plus";
import { AUTH_KEY_EXPIRED } from "@enterprise/platform-auth-enterprise";
import type { EnterprisePlatformApi } from "../api";

type Translate = (key: string) => string;

/** 使用当前实例动态 RSA 公钥加密敏感口令并在服务重启换钥（AUTH_KEY_EXPIRED）时自动刷新重试一次。 */
export async function submitWithEncryptedPassword<T>(
  t: Translate,
  api: Pick<EnterprisePlatformApi, "getLoginPublicKey">,
  plaintext: string,
  submit: (encryptedPassword: string) => Promise<T>
): Promise<T> {
  const JSEncrypt = (await import("jsencrypt")).default;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const keyResponse = await api.getLoginPublicKey();
    const publicKey =
      typeof keyResponse?.data?.publicKey === "string" ? keyResponse.data.publicKey.trim() : "";
    if (!publicKey) throw new Error(t("user.encryptFailed"));

    const enc = new JSEncrypt();
    enc.setPublicKey(publicKey);
    const encrypted = enc.encrypt(plaintext);
    if (!encrypted) throw new Error(t("user.encryptFailed"));

    try {
      return await submit(encrypted);
    } catch (err: any) {
      if (attempt === 0 && err?.body?.data === AUTH_KEY_EXPIRED) {
        continue;
      }
      throw err;
    }
  }
  throw new Error(t("user.encryptFailed"));
}

/** 超管重置密码（自己的或任一普通账号的）：向当前实例动态取 RSA 公钥加密，遇重启换钥自动刷新重试一次。 */
export async function promptPasswordReset(
  t: Translate,
  api: EnterprisePlatformApi,
  userId: string,
  message: string,
  title: string
) {
  try {
    const { value } = await ElMessageBox.prompt(message, title, {
      inputType: "password",
      confirmButtonText: t("common.ok"),
      cancelButtonText: t("common.cancel"),
    });
    if (!value) return;

    await submitWithEncryptedPassword(t, api, value, (encrypted) =>
      api.resetUserPassword({ userId, newPasswd: encrypted })
    );
    ElMessage.success(t("hotData.passwordResetSuccess"));
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e.message || t("hotData.passwordResetFailed"));
  }
}
