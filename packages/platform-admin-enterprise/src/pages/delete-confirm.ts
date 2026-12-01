/** 删域确认：手动输入的域名与目标域名一致才允许提交。 */
export function isDomainDeleteConfirmed(input: string, domainName: string): boolean {
  const target = domainName.trim();
  return target !== "" && input.trim() === target;
}
