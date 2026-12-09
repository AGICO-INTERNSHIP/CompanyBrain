"use client";

import { useEffect, useRef, useState } from "react";

import { createClient } from "../../lib/supabase/client";
import { BulkInviteForm } from "./bulk-invite-form";

interface OrganizationOption {
  id: string;
  name: string;
}

interface PermissionSet {
  usersRead: boolean;
  usersManage: boolean;
  rolesRead: boolean;
  rolesAssign: boolean;
  documentsRead: boolean;
  documentsManage: boolean;
  auditRead: boolean;
}

interface OrganizationRole {
  id: string;
  roleKey: string;
  name: string;
  isSystem: boolean;
}

interface OrganizationMember {
  id: string;
  userId: string;
  displayName: string | null;
  status: string;
  createdAt: string;
  roleIds: string[];
}

interface ProcessingJob {
  id: string;
  documentId: string;
  versionId: string;
  status: string;
  stage: string;
  chunkCount: number;
  errorSummary: string | null;
  createdAt: string;
  startedAt: string | null;
  completedAt: string | null;
}

interface AuditEvent {
  id: number;
  actorId: string | null;
  action: string;
  entityType: string;
  entityId: string | null;
  createdAt: string;
}

interface JobCounts {
  queued: number;
  processing: number;
  failed: number;
}

const EMPTY_PERMISSIONS: PermissionSet = {
  usersRead: false,
  usersManage: false,
  rolesRead: false,
  rolesAssign: false,
  documentsRead: false,
  documentsManage: false,
  auditRead: false,
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseOrganizations(value: unknown): OrganizationOption[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned an invalid organization list.");
  }
  return value.map((row) => {
    if (!isRecord(row) || typeof row.organization_id !== "string") {
      throw new Error("Supabase returned invalid membership information.");
    }
    const related = Array.isArray(row.organizations) ? row.organizations[0] : row.organizations;
    if (!isRecord(related) || typeof related.name !== "string") {
      throw new Error("Supabase returned invalid organization information.");
    }
    return { id: row.organization_id, name: related.name };
  });
}

function parseRoles(value: unknown): OrganizationRole[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned an invalid role list.");
  }
  return value.map((row) => {
    if (
      !isRecord(row)
      || typeof row.id !== "string"
      || typeof row.role_key !== "string"
      || typeof row.name !== "string"
      || typeof row.is_system !== "boolean"
    ) {
      throw new Error("Supabase returned invalid role information.");
    }
    return {
      id: row.id,
      roleKey: row.role_key,
      name: row.name,
      isSystem: row.is_system,
    };
  });
}

function parseMembers(
  membershipData: unknown,
  profilesData: unknown,
  assignmentData: unknown,
): OrganizationMember[] {
  if (!Array.isArray(membershipData) || !Array.isArray(profilesData) || !Array.isArray(assignmentData)) {
    throw new Error("Supabase returned invalid organization directory data.");
  }

  const names = new Map<string, string | null>();
  for (const profile of profilesData) {
    if (
      !isRecord(profile)
      || typeof profile.id !== "string"
      || (profile.display_name !== null && typeof profile.display_name !== "string")
    ) {
      throw new Error("Supabase returned invalid profile information.");
    }
    names.set(profile.id, profile.display_name);
  }

  const rolesByMembership = new Map<string, string[]>();
  for (const assignment of assignmentData) {
    if (
      !isRecord(assignment)
      || typeof assignment.membership_id !== "string"
      || typeof assignment.role_id !== "string"
    ) {
      throw new Error("Supabase returned invalid role assignments.");
    }
    const assigned = rolesByMembership.get(assignment.membership_id) ?? [];
    assigned.push(assignment.role_id);
    rolesByMembership.set(assignment.membership_id, assigned);
  }

  return membershipData.map((membership) => {
    if (
      !isRecord(membership)
      || typeof membership.id !== "string"
      || typeof membership.user_id !== "string"
      || typeof membership.status !== "string"
      || typeof membership.created_at !== "string"
    ) {
      throw new Error("Supabase returned invalid membership information.");
    }
    return {
      id: membership.id,
      userId: membership.user_id,
      displayName: names.get(membership.user_id) ?? null,
      status: membership.status,
      createdAt: membership.created_at,
      roleIds: rolesByMembership.get(membership.id) ?? [],
    };
  });
}

function parseJobs(value: unknown): ProcessingJob[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned an invalid indexing history.");
  }
  return value.map((row) => {
    if (
      !isRecord(row)
      || typeof row.id !== "string"
      || typeof row.document_id !== "string"
      || typeof row.version_id !== "string"
      || typeof row.status !== "string"
      || typeof row.stage !== "string"
      || typeof row.chunk_count !== "number"
      || (row.error_summary !== null && typeof row.error_summary !== "string")
      || typeof row.created_at !== "string"
      || (row.started_at !== null && typeof row.started_at !== "string")
      || (row.completed_at !== null && typeof row.completed_at !== "string")
    ) {
      throw new Error("Supabase returned invalid indexing-job information.");
    }
    return {
      id: row.id,
      documentId: row.document_id,
      versionId: row.version_id,
      status: row.status,
      stage: row.stage,
      chunkCount: row.chunk_count,
      errorSummary: row.error_summary,
      createdAt: row.created_at,
      startedAt: row.started_at,
      completedAt: row.completed_at,
    };
  });
}

function parseAuditEvents(value: unknown): AuditEvent[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned invalid audit history.");
  }
  return value.map((row) => {
    if (
      !isRecord(row)
      || typeof row.id !== "number"
      || (row.actor_id !== null && typeof row.actor_id !== "string")
      || typeof row.action !== "string"
      || typeof row.entity_type !== "string"
      || (row.entity_id !== null && typeof row.entity_id !== "string")
      || typeof row.created_at !== "string"
    ) {
      throw new Error("Supabase returned invalid audit-event information.");
    }
    return {
      id: row.id,
      actorId: row.actor_id,
      action: row.action,
      entityType: row.entity_type,
      entityId: row.entity_id,
      createdAt: row.created_at,
    };
  });
}

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

function formatJobStage(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

export function AdminPanel({ userId }: { userId: string }) {
  const [organizations, setOrganizations] = useState<OrganizationOption[]>([]);
  const [selectedOrganizationId, setSelectedOrganizationId] = useState("");
  const [permissions, setPermissions] = useState(EMPTY_PERMISSIONS);
  const [members, setMembers] = useState<OrganizationMember[]>([]);
  const [memberCount, setMemberCount] = useState(0);
  const [roles, setRoles] = useState<OrganizationRole[]>([]);
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [jobCounts, setJobCounts] = useState<JobCounts>({ queued: 0, processing: 0, failed: 0 });
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [loadingOrganizations, setLoadingOrganizations] = useState(true);
  const [loadingDashboard, setLoadingDashboard] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [statusMessage, setStatusMessage] = useState("");
  const [memberActionId, setMemberActionId] = useState("");
  const [roleActionId, setRoleActionId] = useState("");
  const [roleSelections, setRoleSelections] = useState<Record<string, string>>({});
  const requestIdRef = useRef(0);

  const selectedOrganization = organizations.find(
    (organization) => organization.id === selectedOrganizationId,
  );
  const rolesById = new Map(roles.map((role) => [role.id, role]));
  const canSeeAnySection = permissions.usersRead
    || permissions.usersManage
    || permissions.documentsRead
    || permissions.documentsManage
    || permissions.auditRead
    || permissions.rolesRead;

  async function loadOrganizations() {
    setLoadingOrganizations(true);
    setErrorMessage("");
    try {
      const supabase = createClient();
      const { data, error } = await supabase
        .from("organization_memberships")
        .select("organization_id, organizations!inner(id, name)")
        .eq("user_id", userId)
        .eq("status", "active")
        .order("created_at", { ascending: true });
      if (error) {
        throw new Error(error.message);
      }
      const nextOrganizations = parseOrganizations(data);
      setOrganizations(nextOrganizations);
      setSelectedOrganizationId((current) => (
        nextOrganizations.some((organization) => organization.id === current)
          ? current
          : nextOrganizations[0]?.id ?? ""
      ));
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "Organizations could not be loaded.",
      );
    } finally {
      setLoadingOrganizations(false);
    }
  }

  async function loadDashboard(organizationId: string) {
    const requestId = ++requestIdRef.current;
    setLoadingDashboard(true);
    setErrorMessage("");
    setStatusMessage("");

    try {
      const supabase = createClient();
      const permissionKeys = [
        "users.read",
        "users.manage",
        "roles.read",
        "roles.assign",
        "documents.read",
        "documents.manage",
        "audit.read",
      ] as const;
      const permissionResults = await Promise.all(
        permissionKeys.map((permissionKey) => supabase.rpc("has_org_permission", {
          p_organization_id: organizationId,
          p_permission_key: permissionKey,
        })),
      );
      if (requestId !== requestIdRef.current) {
        return;
      }
      const failedPermission = permissionResults.find((result) => result.error);
      if (failedPermission?.error) {
        throw new Error(failedPermission.error.message);
      }
      if (permissionResults.some((result) => typeof result.data !== "boolean")) {
        throw new Error("Supabase returned invalid organization permissions.");
      }
      const allowed = permissionResults.map((result) => result.data as boolean);
      const nextPermissions: PermissionSet = {
        usersRead: allowed[0],
        usersManage: allowed[1],
        rolesRead: allowed[2],
        rolesAssign: allowed[3],
        documentsRead: allowed[4],
        documentsManage: allowed[5],
        auditRead: allowed[6],
      };

      let nextMembers: OrganizationMember[] = [];
      let nextMemberCount = 0;
      let nextRoles: OrganizationRole[] = [];
      let nextJobs: ProcessingJob[] = [];
      let nextJobCounts: JobCounts = { queued: 0, processing: 0, failed: 0 };
      let nextAuditEvents: AuditEvent[] = [];

      if (nextPermissions.usersRead) {
        const [membershipResult, rolesResult] = await Promise.all([
          supabase
            .from("organization_memberships")
            .select("id, user_id, status, created_at", { count: "exact" })
            .eq("organization_id", organizationId)
            .order("created_at", { ascending: true })
            .limit(200),
          nextPermissions.rolesRead || nextPermissions.rolesAssign
            ? supabase
              .from("roles")
              .select("id, role_key, name, is_system")
              .eq("organization_id", organizationId)
              .order("name", { ascending: true })
            : Promise.resolve({ data: [], error: null }),
        ]);
        if (membershipResult.error || rolesResult.error) {
          throw new Error(membershipResult.error?.message ?? rolesResult.error?.message);
        }
        nextMemberCount = membershipResult.count ?? 0;
        nextRoles = parseRoles(rolesResult.data);

        if (!Array.isArray(membershipResult.data)) {
          throw new Error("Supabase returned invalid organization memberships.");
        }
        const memberIds = membershipResult.data.flatMap((row) => (
          isRecord(row) && typeof row.user_id === "string" ? [row.user_id] : []
        ));
        const membershipIds = membershipResult.data.flatMap((row) => (
          isRecord(row) && typeof row.id === "string" ? [row.id] : []
        ));
        const [profilesResult, assignmentsResult] = await Promise.all([
          memberIds.length > 0
            ? supabase.from("profiles").select("id, display_name").in("id", memberIds)
            : Promise.resolve({ data: [], error: null }),
          membershipIds.length > 0
            ? supabase
              .from("membership_roles")
              .select("membership_id, role_id")
              .eq("organization_id", organizationId)
              .in("membership_id", membershipIds)
            : Promise.resolve({ data: [], error: null }),
        ]);
        if (profilesResult.error || assignmentsResult.error) {
          throw new Error(profilesResult.error?.message ?? assignmentsResult.error?.message);
        }
        nextMembers = parseMembers(
          membershipResult.data,
          profilesResult.data,
          assignmentsResult.data,
        );
      }

      if (nextPermissions.documentsRead || nextPermissions.documentsManage) {
        const [jobsResult, queuedResult, processingResult, failedResult] = await Promise.all([
          supabase
            .from("processing_jobs")
            .select(
              "id, document_id, version_id, status, stage, chunk_count, error_summary, created_at, started_at, completed_at",
            )
            .eq("organization_id", organizationId)
            .order("created_at", { ascending: false })
            .limit(10),
          supabase
            .from("processing_jobs")
            .select("id", { count: "exact", head: true })
            .eq("organization_id", organizationId)
            .eq("status", "queued"),
          supabase
            .from("processing_jobs")
            .select("id", { count: "exact", head: true })
            .eq("organization_id", organizationId)
            .eq("status", "processing"),
          supabase
            .from("processing_jobs")
            .select("id", { count: "exact", head: true })
            .eq("organization_id", organizationId)
            .eq("status", "failed"),
        ]);
        if (jobsResult.error || queuedResult.error || processingResult.error || failedResult.error) {
          throw new Error(
            jobsResult.error?.message
            ?? queuedResult.error?.message
            ?? processingResult.error?.message
            ?? failedResult.error?.message,
          );
        }
        nextJobs = parseJobs(jobsResult.data);
        nextJobCounts = {
          queued: queuedResult.count ?? 0,
          processing: processingResult.count ?? 0,
          failed: failedResult.count ?? 0,
        };
      }

      if (nextPermissions.auditRead) {
        const { data, error } = await supabase
          .from("audit_logs")
          .select("id, actor_id, action, entity_type, entity_id, created_at")
          .eq("organization_id", organizationId)
          .order("created_at", { ascending: false })
          .order("id", { ascending: false })
          .limit(20);
        if (error) {
          throw new Error(error.message);
        }
        nextAuditEvents = parseAuditEvents(data);
      }

      if (requestId !== requestIdRef.current) {
        return;
      }
      setPermissions(nextPermissions);
      setMembers(nextMembers);
      setMemberCount(nextMemberCount);
      setRoles(nextRoles);
      setJobs(nextJobs);
      setJobCounts(nextJobCounts);
      setAuditEvents(nextAuditEvents);
    } catch (error) {
      if (requestId === requestIdRef.current) {
        setErrorMessage(
          error instanceof Error ? error.message : "The organization dashboard could not be loaded.",
        );
        setPermissions(EMPTY_PERMISSIONS);
        setMembers([]);
        setMemberCount(0);
        setRoles([]);
        setJobs([]);
        setJobCounts({ queued: 0, processing: 0, failed: 0 });
        setAuditEvents([]);
      }
    } finally {
      if (requestId === requestIdRef.current) {
        setLoadingDashboard(false);
      }
    }
  }

  useEffect(() => {
    void loadOrganizations();
  }, [userId]);

  useEffect(() => {
    if (selectedOrganizationId) {
      void loadDashboard(selectedOrganizationId);
      return;
    }
    requestIdRef.current += 1;
    setPermissions(EMPTY_PERMISSIONS);
    setMembers([]);
    setRoles([]);
    setJobs([]);
    setAuditEvents([]);
    setLoadingDashboard(false);
  }, [selectedOrganizationId]);

  async function updateMemberStatus(member: OrganizationMember, nextStatus: string) {
    if (!permissions.usersManage || member.userId === userId || !selectedOrganizationId) {
      return;
    }
    setMemberActionId(member.id);
    setErrorMessage("");
    setStatusMessage("");
    try {
      const supabase = createClient();
      const { error } = await supabase.rpc("set_organization_membership_status", {
        p_organization_id: selectedOrganizationId,
        p_membership_id: member.id,
        p_status: nextStatus,
      });
      if (error) {
        throw new Error(error.message);
      }
      setStatusMessage(`Membership status changed to ${nextStatus}.`);
      await loadDashboard(selectedOrganizationId);
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "The membership status could not be changed.",
      );
    } finally {
      setMemberActionId("");
    }
  }

  async function assignRole(member: OrganizationMember) {
    const roleId = roleSelections[member.id];
    if (
      !permissions.rolesAssign
      || !roleId
      || member.userId === userId
      || member.status !== "active"
      || !selectedOrganizationId
    ) {
      return;
    }
    setRoleActionId(member.id);
    setErrorMessage("");
    setStatusMessage("");
    try {
      const supabase = createClient();
      const { error } = await supabase.from("membership_roles").insert({
        organization_id: selectedOrganizationId,
        membership_id: member.id,
        role_id: roleId,
        assigned_by: userId,
      });
      if (error) {
        throw new Error(error.message);
      }
      setRoleSelections((current) => ({ ...current, [member.id]: "" }));
      setStatusMessage("Role assigned.");
      await loadDashboard(selectedOrganizationId);
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "The role could not be assigned.");
    } finally {
      setRoleActionId("");
    }
  }

  async function removeRole(member: OrganizationMember, roleId: string) {
    if (!permissions.rolesAssign || member.userId === userId || !selectedOrganizationId) {
      return;
    }
    setRoleActionId(member.id);
    setErrorMessage("");
    setStatusMessage("");
    try {
      const supabase = createClient();
      const { error } = await supabase
        .from("membership_roles")
        .delete()
        .eq("organization_id", selectedOrganizationId)
        .eq("membership_id", member.id)
        .eq("role_id", roleId);
      if (error) {
        throw new Error(error.message);
      }
      setStatusMessage("Role removed.");
      await loadDashboard(selectedOrganizationId);
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "The role could not be removed.");
    } finally {
      setRoleActionId("");
    }
  }

  return (
    <section className="admin-panel" data-ui aria-labelledby="admin-panel-title">
      <header className="admin-panel-heading">
        <div>
          <h2 id="admin-panel-title">Organization overview</h2>
          <p>
            {selectedOrganization
              ? `People, document indexing, and recorded changes for ${selectedOrganization.name}.`
              : "Select an organization to review its people and activity."}
          </p>
        </div>
        <label className="organization-picker">
          <span>Organization</span>
          <select
            disabled={loadingOrganizations || organizations.length === 0}
            onChange={(event) => setSelectedOrganizationId(event.currentTarget.value)}
            value={selectedOrganizationId}
          >
            {organizations.length === 0 ? <option value="">No organizations</option> : null}
            {organizations.map((organization) => (
              <option key={organization.id} value={organization.id}>{organization.name}</option>
            ))}
          </select>
        </label>
      </header>

      {errorMessage ? <p className="document-message error" role="alert">{errorMessage}</p> : null}
      {statusMessage ? <p className="document-message success" role="status">{statusMessage}</p> : null}
      {loadingOrganizations || loadingDashboard ? (
        <p className="document-empty" role="status">Loading organization data…</p>
      ) : !selectedOrganization ? (
        <p className="document-empty">An active organization membership is required.</p>
      ) : !canSeeAnySection ? (
        <p className="document-empty">
          Your organization has not granted you administration, document, or audit access.
        </p>
      ) : (
        <>
          <div className="admin-metrics" aria-label="Organization totals">
            {permissions.usersRead ? (
              <article className="admin-metric">
                <h3>Members</h3>
                <strong>{memberCount.toLocaleString()}</strong>
                <p>{members.length < memberCount ? "First 200 shown below" : "Organization directory"}</p>
              </article>
            ) : null}
            {permissions.documentsRead || permissions.documentsManage ? (
              <article className="admin-metric">
                <h3>Indexing queue</h3>
                <strong>{(jobCounts.queued + jobCounts.processing).toLocaleString()}</strong>
                <p>
                  {jobCounts.queued} queued · {jobCounts.processing} processing · {jobCounts.failed} failed
                </p>
              </article>
            ) : null}
            {permissions.auditRead ? (
              <article className="admin-metric">
                <h3>Recent recorded changes</h3>
                <strong>{auditEvents.length.toLocaleString()}</strong>
                <p>Latest organization events available to your role</p>
              </article>
            ) : null}
          </div>

          {permissions.usersManage ? (
            <BulkInviteForm
              onInvited={() => loadDashboard(selectedOrganizationId)}
              organizationId={selectedOrganizationId}
            />
          ) : null}

          {permissions.usersRead ? (
            <section className="admin-section" aria-labelledby="admin-members-title">
              <div className="admin-section-heading">
                <div>
                  <h3 id="admin-members-title">People and roles</h3>
                  <p>Membership changes and role assignments are checked again by Supabase.</p>
                </div>
                {permissions.rolesRead ? <span>{roles.length} roles</span> : null}
              </div>
              {members.length === 0 ? (
                <p className="document-empty">No organization members are visible.</p>
              ) : (
                <div className="admin-table-scroll">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th scope="col">Member</th>
                        <th scope="col">Status</th>
                        <th scope="col">Assigned roles</th>
                        {permissions.usersManage || permissions.rolesAssign
                          ? <th scope="col">Actions</th>
                          : null}
                      </tr>
                    </thead>
                    <tbody>
                      {members.map((member) => {
                        const memberRoles = member.roleIds
                          .map((roleId) => rolesById.get(roleId))
                          .filter((role): role is OrganizationRole => role !== undefined);
                        const protectedAdmin = memberRoles.some((role) => role.roleKey === "org_admin");
                        const isSelf = member.userId === userId;
                        const availableRoles = roles.filter((role) => (
                          role.roleKey !== "org_admin" && !member.roleIds.includes(role.id)
                        ));
                        return (
                          <tr key={member.id}>
                            <td>
                              <strong>{member.displayName || "Unnamed member"}</strong>
                              <span className="admin-subline">
                                {member.userId}
                                {isSelf ? " · You" : ""}
                              </span>
                            </td>
                            <td><span className={`admin-status ${member.status}`}>{member.status}</span></td>
                            <td>
                              {memberRoles.length > 0 ? (
                                <ul className="admin-role-list">
                                  {memberRoles.map((role) => (
                                    <li key={role.id}>
                                      <span>{role.name}</span>
                                      {permissions.rolesAssign && !isSelf && role.roleKey !== "org_admin" ? (
                                        <button
                                          className="text-button"
                                          disabled={roleActionId === member.id}
                                          onClick={() => void removeRole(member, role.id)}
                                          type="button"
                                        >
                                          Remove
                                        </button>
                                      ) : null}
                                    </li>
                                  ))}
                                </ul>
                              ) : <span className="admin-subline">No role assigned</span>}
                            </td>
                            {permissions.usersManage || permissions.rolesAssign ? (
                              <td>
                                <div className="admin-actions">
                                  {permissions.usersManage && !isSelf && !protectedAdmin ? (
                                    <div className="admin-action-buttons">
                                      {member.status === "active" ? (
                                        <button
                                          className="text-button"
                                          disabled={memberActionId === member.id}
                                          onClick={() => void updateMemberStatus(member, "suspended")}
                                          type="button"
                                        >
                                          Suspend
                                        </button>
                                      ) : member.status === "suspended" ? (
                                        <button
                                          className="text-button"
                                          disabled={memberActionId === member.id}
                                          onClick={() => void updateMemberStatus(member, "active")}
                                          type="button"
                                        >
                                          Reinstate
                                        </button>
                                      ) : null}
                                      {member.status !== "revoked" ? (
                                        <button
                                          className="text-button destructive-text"
                                          disabled={memberActionId === member.id}
                                          onClick={() => void updateMemberStatus(member, "revoked")}
                                          type="button"
                                        >
                                          Revoke
                                        </button>
                                      ) : null}
                                    </div>
                                  ) : null}
                                  {permissions.rolesAssign && !isSelf && member.status === "active" ? (
                                    <div className="admin-role-assignment">
                                      <select
                                        aria-label={`Role to assign to ${member.displayName || member.userId}`}
                                        disabled={availableRoles.length === 0}
                                        onChange={(event) => setRoleSelections((current) => ({
                                          ...current,
                                          [member.id]: event.currentTarget.value,
                                        }))}
                                        value={roleSelections[member.id] ?? ""}
                                      >
                                        <option value="">Assign role</option>
                                        {availableRoles.map((role) => (
                                          <option key={role.id} value={role.id}>{role.name}</option>
                                        ))}
                                      </select>
                                      <button
                                        className="text-button"
                                        disabled={
                                          roleActionId === member.id
                                          || !roleSelections[member.id]
                                        }
                                        onClick={() => void assignRole(member)}
                                        type="button"
                                      >
                                        Add
                                      </button>
                                    </div>
                                  ) : null}
                                  {protectedAdmin ? (
                                    <span className="admin-subline">Administrator access is protected</span>
                                  ) : null}
                                </div>
                              </td>
                            ) : null}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          ) : null}

          {permissions.documentsRead || permissions.documentsManage ? (
            <section className="admin-section" aria-labelledby="admin-jobs-title">
              <div className="admin-section-heading">
                <div>
                  <h3 id="admin-jobs-title">Document indexing</h3>
                  <p>Jobs are stored in Supabase and retried after a worker lease expires.</p>
                </div>
              </div>
              {jobs.length === 0 ? (
                <p className="document-empty">No indexing jobs have been recorded.</p>
              ) : (
                <div className="admin-table-scroll">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th scope="col">Document</th>
                        <th scope="col">Stage</th>
                        <th scope="col">Chunks</th>
                        <th scope="col">Last activity</th>
                      </tr>
                    </thead>
                    <tbody>
                      {jobs.map((job) => (
                        <tr key={job.id}>
                          <td>
                            <strong>{job.documentId}</strong>
                            <span className="admin-subline">Version {job.versionId}</span>
                          </td>
                          <td>
                            <span className={`admin-status ${job.status}`}>{job.status}</span>
                            <span className="admin-subline">{formatJobStage(job.stage)}</span>
                            {job.errorSummary ? (
                              <span className="admin-job-error">{job.errorSummary}</span>
                            ) : null}
                          </td>
                          <td className="admin-number">{job.chunkCount.toLocaleString()}</td>
                          <td>{formatDate(job.completedAt ?? job.startedAt ?? job.createdAt)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          ) : null}

          {permissions.auditRead ? (
            <section className="admin-section" aria-labelledby="admin-audit-title">
              <div className="admin-section-heading">
                <div>
                  <h3 id="admin-audit-title">Audit history</h3>
                  <p>Records contain event metadata only, not document text or conversation content.</p>
                </div>
              </div>
              {auditEvents.length === 0 ? (
                <p className="document-empty">No audited changes are available yet.</p>
              ) : (
                <ol className="admin-audit-list">
                  {auditEvents.map((event) => (
                    <li key={event.id}>
                      <div>
                        <strong>
                          {event.action} {event.entityType.replaceAll("_", " ")}
                        </strong>
                        <span className="admin-subline">
                          {event.actorId ? `Actor ${event.actorId}` : "System worker"}
                          {event.entityId ? ` · Record ${event.entityId}` : ""}
                        </span>
                      </div>
                      <time dateTime={event.createdAt}>{formatDate(event.createdAt)}</time>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          ) : null}
        </>
      )}
    </section>
  );
}
