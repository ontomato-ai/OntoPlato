export interface RequestIdentity {
  userId: string;
  loginCode?: string;
  userName: string;
  roles: string[];
  domainId?: string;
  membershipId?: string;
  domainName?: string;
  interactiveLogin?: boolean;
}
