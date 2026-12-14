import { redirect } from "next/navigation";

import { createClient } from "../../../lib/supabase/server";
import { isOrganizationAdmin } from "../../../lib/supabase/authorization";
import { AdminPanel } from "../admin-panel";
import { WorkspaceLayout } from "../workspace-layout";

export const dynamic = "force-dynamic";

export default async function WorkspaceAdminPage() {
  if (
    !process.env.NEXT_PUBLIC_SUPABASE_URL
    || !process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY
  ) {
    redirect("/login");
  }

  const supabase = await createClient();
  const { data, error } = await supabase.auth.getClaims();
  const claims = data?.claims;
  if (error || typeof claims?.sub !== "string") {
    redirect("/login");
  }
  const isAdmin = await isOrganizationAdmin(supabase, claims.sub);
  if (!isAdmin) {
    redirect("/workspace");
  }
  const email = typeof claims.email === "string" ? claims.email : "your account";

  return (
    <WorkspaceLayout activePage="admin" isOrganizationAdmin={isAdmin} userEmail={email}>
      <section aria-labelledby="workspace-admin-title" className="admin-page-content">
        <div className="page-intro">
          <p className="section-eyebrow">ORGANIZATION SETTINGS</p>
          <h1 id="workspace-admin-title">Administration</h1>
          <p>
            Manage organization access, monitor document indexing, and review recorded changes.
          </p>
        </div>
        <AdminPanel userId={claims.sub} />
      </section>
    </WorkspaceLayout>
  );
}
