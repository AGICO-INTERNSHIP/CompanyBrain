import { NextResponse } from "next/server";

import { createClient } from "../../../../../lib/supabase/server";

const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000")
  .replace(/\/+$/, "");

interface RouteContext {
  params: Promise<{ organizationId: string }>;
}

export async function POST(request: Request, context: RouteContext) {
  const supabase = await createClient();
  const { data: userData, error: userError } = await supabase.auth.getUser();
  if (userError || !userData.user) {
    return NextResponse.json(
      { detail: "Your session has expired. Sign in again to ask a question." },
      { status: 401 },
    );
  }

  const { data: sessionData, error: sessionError } = await supabase.auth.getSession();
  if (sessionError || !sessionData.session) {
    return NextResponse.json(
      { detail: "Your session has expired. Sign in again to ask a question." },
      { status: 401 },
    );
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Request body must be valid JSON." }, { status: 400 });
  }

  const { organizationId } = await context.params;
  const isStreaming = new URL(request.url).searchParams.get("stream") === "1";
  let response: Response;
  try {
    response = await fetch(
      `${API_BASE_URL}/api/v1/organizations/${encodeURIComponent(organizationId)}/ask${
        isStreaming ? "/stream" : ""
      }`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${sessionData.session.access_token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
        cache: "no-store",
        signal: request.signal,
      },
    );
  } catch (error) {
    console.error("Question API request failed:", error);
    return NextResponse.json(
      { detail: "The question service is unavailable. Try again shortly." },
      { status: 503 },
    );
  }

  if (isStreaming) {
    return new Response(response.body, {
      status: response.status,
      headers: {
        "Content-Type": response.headers.get("content-type") ?? "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
      },
    });
  }

  const responseBody = await response.text();
  return new Response(responseBody, {
    status: response.status,
    headers: {
      "Content-Type": response.headers.get("content-type") ?? "application/json",
      "Cache-Control": "no-store",
    },
  });
}
