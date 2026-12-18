export interface RequestIdentity {
  userId: string;
  loginCode?: string;
  userName: string;
  roles: string[];
  domainId?: string;
  membershipId?: string;
  membershipSeq?: number;
  domainName?: string;
  interactiveLogin?: boolean;
}
