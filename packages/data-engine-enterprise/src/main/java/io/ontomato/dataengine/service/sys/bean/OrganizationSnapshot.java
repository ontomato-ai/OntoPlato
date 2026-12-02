package io.ontomato.dataengine.service.sys.bean;

import java.util.List;

import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;

public record OrganizationSnapshot(
        List<SysOrgUnit> units,
        List<SysOrgMembership> memberships,
        List<SysOrgPosition> positions,
        List<SysOrgPositionAssignment> assignments,
        List<SysOrgRoleGrant> roleGrants,
        List<SysOrgGrantScope> grantScopes) {}
