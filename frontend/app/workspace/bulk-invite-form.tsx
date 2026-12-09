"use client";

import { useRef, useState, type FormEvent } from "react";

import { createClient } from "../../lib/supabase/client";

const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000")
  .replace(/\/+$/, "");

interface InviteRowResult {
  row: number;
  email: string;
  status: "invited" | "failed";
  message: string;
}

interface BulkInviteResult {
  invited: number;
  failed: number;
  results: InviteRowResult[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseResult(value: unknown): BulkInviteResult {
  if (
    !isRecord(value)
    || typeof value.invited !== "number"
    || typeof value.failed !== "number"
    || !Array.isArray(value.results)
  ) {
    throw new Error("The invitation service returned an invalid result.");
  }
  const results = value.results.map((row): InviteRowResult => {
    if (
      !isRecord(row)
      || typeof row.row !== "number"
      || typeof row.email !== "string"
      || (row.status !== "invited" && row.status !== "failed")
      || typeof row.message !== "string"
    ) {
      throw new Error("The invitation service returned an invalid row result.");
    }
    return {
      row: row.row,
      email: row.email,
      status: row.status,
      message: row.message,
    };
  });
  return { invited: value.invited, failed: value.failed, results };
}

export function BulkInviteForm({
  organizationId,
  onInvited,
}: {
  organizationId: string;
  onInvited: () => Promise<void>;
}) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [result, setResult] = useState<BulkInviteResult | null>(null);

  async function submitInvitations(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || !confirmed || submitting) {
      return;
    }
    setSubmitting(true);
    setErrorMessage("");
    setResult(null);

    try {
      const supabase = createClient();
      const { data, error } = await supabase.auth.getSession();
      if (error) {
        throw new Error(error.message);
      }
      if (!data.session) {
        throw new Error("Your session has expired. Sign in again to invite employees.");
      }

      const response = await fetch(
        `${API_BASE_URL}/api/v1/organizations/${organizationId}/members/bulk-invites`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${data.session.access_token}`,
            "Content-Type": "text/csv",
          },
          body: await file.text(),
        },
      );
      let payload: unknown;
      try {
        payload = await response.json();
      } catch {
        throw new Error("The invitation service returned an invalid response.");
      }
      if (!response.ok) {
        const detail = isRecord(payload) && typeof payload.detail === "string"
          ? payload.detail
          : "The invitations could not be processed.";
        throw new Error(detail);
      }

      const nextResult = parseResult(payload);
      setResult(nextResult);
      if (nextResult.invited > 0) {
        await onInvited();
      }
      setFile(null);
      setConfirmed(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "The invitations could not be processed.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section aria-labelledby="admin-bulk-invite-title" className="admin-section">
      <div className="admin-section-heading">
        <div>
          <h3 id="admin-bulk-invite-title">Invite employees in bulk</h3>
          <p>
            Upload a CSV with an email column and optional name and active department columns.
            Up to 100 rows per batch.
          </p>
        </div>
      </div>
      <div className="bulk-invite-layout">
        <form className="bulk-invite-form" onSubmit={submitInvitations}>
          <label className="bulk-invite-file">
            <span>CSV file</span>
            <input
              accept=".csv,text/csv"
              onChange={(event) => {
                setFile(event.currentTarget.files?.[0] ?? null);
                setResult(null);
                setErrorMessage("");
              }}
              ref={fileInputRef}
              required
              type="file"
            />
          </label>
          <p className="bulk-invite-file-name">
            {file ? file.name : "No file selected"}
          </p>
          <label className="bulk-invite-confirm">
            <input
              checked={confirmed}
              onChange={(event) => setConfirmed(event.currentTarget.checked)}
              type="checkbox"
            />
            <span>
              I confirm these people should receive an invitation and join as employees.
            </span>
          </label>
          <button
            className="primary-button"
            disabled={!file || !confirmed || submitting}
            type="submit"
          >
            {submitting ? "Sending invitations…" : "Send invitations"}
          </button>
        </form>
        <div className="bulk-invite-guidance">
          <p>CSV format</p>
          <pre>
            {"email,name,department\njane@example.com,Jane Smith,Engineering\nsam@example.com,Sam Lee,Finance"}
          </pre>
          <p>
            Every successful invite gets the organization&apos;s <code>employee</code> role.
            Department names must match an active department. Existing accounts and row errors
            are reported individually.
          </p>
        </div>
      </div>
      {errorMessage ? <p className="document-message error" role="alert">{errorMessage}</p> : null}
      {result ? (
        <div aria-live="polite" className="bulk-invite-results" role="status">
          <p>
            {result.invited} invited · {result.failed} not completed
          </p>
          <ul>
            {result.results.map((row) => (
              <li className={row.status} key={`${row.row}-${row.email}`}>
                <span>{row.email || `CSV row ${row.row}`}</span>
                <span>{row.message}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
