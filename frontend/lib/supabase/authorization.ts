import { createClient } from "./server";

type SupabaseServerClient = Awaited<ReturnType<typeof createClient>>;

export async function isOrganizationAdmin(
  supabase: SupabaseServerClient,
  userId: string,
): Promise<boolean> {
  const { data: memberships, error: membershipsError } = await supabase
    .from("organization_memberships")
    .select("id")
    .eq("user_id", userId)
    .eq("status", "active");

  if (membershipsError) {
    throw new Error(
      `Could not check organization administrator membership: ${membershipsError.message}`,
    );
  }
  if (!memberships?.length) {
    return false;
  }

  const { data: assignments, error: assignmentsError } = await supabase
    .from("membership_roles")
    .select("role_id")
    .in("membership_id", memberships.map((membership) => membership.id));

  if (assignmentsError) {
    throw new Error(
      `Could not check organization administrator roles: ${assignmentsError.message}`,
    );
  }
  if (!assignments?.length) {
    return false;
  }

  const roleIds = [...new Set(assignments.map((assignment) => assignment.role_id))];
  const { data: roles, error: rolesError } = await supabase
    .from("roles")
    .select("id")
    .in("id", roleIds)
    .eq("role_key", "org_admin")
    .eq("is_system", true);

  if (rolesError) {
    throw new Error(`Could not check organization administrator roles: ${rolesError.message}`);
  }

  return Boolean(roles?.length);
}
