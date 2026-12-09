import { redirect } from "next/navigation";

import { createClient } from "../../../lib/supabase/server";
import { DocumentLibrary } from "../document-library";

export const dynamic = "force-dynamic";

export default async function WorkspaceDocumentsPage() {
  if (
    !process.env.NEXT_PUBLIC_SUPABASE_URL ||
    !process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY
  ) {
    redirect("/login");
  }

  const supabase = await createClient();
  const { data, error } = await supabase.auth.getClaims();
  const claims = data?.claims;

  if (error || typeof claims?.sub !== "string") {
    redirect("/login");
  }

  const email = typeof claims.email === "string" ? claims.email : "your account";

  return <DocumentLibrary email={email} userId={claims.sub} view="documents" />;
}
