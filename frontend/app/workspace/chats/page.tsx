import { redirect } from "next/navigation";

import { createClient } from "../../../lib/supabase/server";
import { isOrganizationAdmin } from "../../../lib/supabase/authorization";
import { DocumentLibrary } from "../document-library";

interface WorkspaceChatsPageProps {
  searchParams: Promise<{ conversation?: string | string[] }>;
}

export const dynamic = "force-dynamic";

export default async function WorkspaceChatsPage({ searchParams }: WorkspaceChatsPageProps) {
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

  const { conversation } = await searchParams;
  const initialConversationId = typeof conversation === "string" ? conversation : undefined;
  const email = typeof claims.email === "string" ? claims.email : "your account";
  const isAdmin = await isOrganizationAdmin(supabase, claims.sub);

  return (
    <DocumentLibrary
      email={email}
      initialConversationId={initialConversationId}
      isOrganizationAdmin={isAdmin}
      userId={claims.sub}
      view="chats"
    />
  );
}
