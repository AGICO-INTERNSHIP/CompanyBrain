"use client";

import {
  ChangeEvent,
  FormEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { createClient } from "../../lib/supabase/client";
import { WorkspaceIcon } from "./workspace-icon";
import { WorkspaceLayout } from "./workspace-layout";

const DOCUMENT_BUCKET = "companybrain-documents";
const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");
const MAX_FILE_SIZE = 50 * 1024 * 1024;
const FILE_TYPES: Record<string, string> = {
  csv: "text/csv",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  md: "text/markdown",
  pdf: "application/pdf",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  txt: "text/plain",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
};
const ACCEPTED_FILE_TYPES = Object.keys(FILE_TYPES)
  .map((extension) => `.${extension}`)
  .join(",");

interface OrganizationOption {
  id: string;
  name: string;
}

function getActiveJobLabel(job: ActiveProcessingJob | undefined): string | null {
  if (!job) {
    return null;
  }
  if (job.status === "queued") {
    return "Queued for indexing";
  }
  const stage = job.stage.charAt(0).toUpperCase() + job.stage.slice(1);
  return `Indexing · ${stage}`;
}

function isPreviewable(version: DocumentVersion): boolean {
  return [
    "application/pdf",
    "text/plain",
    "text/markdown",
    "text/csv",
  ].includes(version.content_type);
}

interface DocumentRecord {
  id: string;
  organization_id: string;
  title: string;
  description: string | null;
  created_at: string;
  updated_at: string;
  deletion_started_at: string | null;
}

interface DocumentVersion {
  id: string;
  organization_id: string;
  document_id: string;
  version_number: number;
  storage_path: string;
  file_name: string;
  content_type: string;
  byte_size: number;
  created_at: string;
  processing_status: "pending" | "processing" | "ready" | "failed";
  processing_error: string | null;
}

interface ActiveProcessingJob {
  status: "queued" | "processing";
  stage: string;
}

interface DocumentCitation {
  source_id: string;
  chunk_id: string | null;
  document_id: string;
  version_id: string;
  title: string;
  file_name: string;
  version_number: number;
  chunk_index: number;
  location: Record<string, string | number>;
  excerpt: string;
}

interface DocumentAnswer {
  conversation_id: string;
  answer: string;
  citations: DocumentCitation[];
  evidence_status: "grounded" | "limited" | "personalized" | "insufficient";
  follow_up_questions: string[];
}

interface ConversationRecord {
  id: string;
  organization_id: string;
  title: string;
  last_message_at: string;
}

interface ConversationMessage {
  id: string;
  position: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  citations: DocumentCitation[];
}

const UNVERIFIED_ANSWER_ERRORS = [
  "Google Gemini returned an answer without evidence citations.",
  "Google Gemini returned a citation that does not match retrieved evidence.",
];

type ProcessingStatus = DocumentVersion["processing_status"];

function AskErrorNotice({ message }: { message: string }) {
  const needsSourceGuidance = UNVERIFIED_ANSWER_ERRORS.includes(message);

  return (
    <div className="ask-error-notice" role="alert">
      <WorkspaceIcon className="ask-error-icon" name="shield" size={19} />
      <div className="ask-error-copy">
        <h2>{needsSourceGuidance ? "No source-backed answer this time" : "We couldn’t complete your request"}</h2>
        {needsSourceGuidance ? (
          <>
            <p>
              I couldn’t verify an answer in your organization’s documents, so I haven’t shown an
              unsupported response. Try rephrasing your question or check that relevant files are
              indexed.
            </p>
            <Link href="/workspace/documents">
              Review indexed documents
              <WorkspaceIcon name="arrow-up-right" size={14} />
            </Link>
          </>
        ) : (
          <p>{message}</p>
        )}
      </div>
    </div>
  );
}

function isProcessingStatus(value: unknown): value is ProcessingStatus {
  return value === "pending"
    || value === "processing"
    || value === "ready"
    || value === "failed";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseOrganizations(value: unknown): OrganizationOption[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned an invalid organization list.");
  }

  return value.map((membership) => {
    if (!isRecord(membership) || typeof membership.organization_id !== "string") {
      throw new Error("Supabase returned an invalid organization membership.");
    }

    const related = Array.isArray(membership.organizations)
      ? membership.organizations[0]
      : membership.organizations;
    if (!isRecord(related) || typeof related.name !== "string") {
      throw new Error("Supabase returned an invalid organization record.");
    }

    return { id: membership.organization_id, name: related.name };
  });
}

function parseDocuments(value: unknown): DocumentRecord[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned an invalid document list.");
  }

  return value.map((document) => {
    if (
      !isRecord(document)
      || typeof document.id !== "string"
      || typeof document.organization_id !== "string"
      || typeof document.title !== "string"
      || (document.description !== null && typeof document.description !== "string")
      || typeof document.created_at !== "string"
      || typeof document.updated_at !== "string"
      || (
        document.deletion_started_at !== null
        && typeof document.deletion_started_at !== "string"
      )
    ) {
      throw new Error("Supabase returned invalid document metadata.");
    }

    return {
      id: document.id,
      organization_id: document.organization_id,
      title: document.title,
      description: document.description,
      created_at: document.created_at,
      updated_at: document.updated_at,
      deletion_started_at: document.deletion_started_at,
    };
  });
}

function parseVersions(value: unknown): DocumentVersion[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned an invalid document version list.");
  }

  return value.map((version) => {
    if (
      !isRecord(version)
      || typeof version.id !== "string"
      || typeof version.organization_id !== "string"
      || typeof version.document_id !== "string"
      || typeof version.version_number !== "number"
      || typeof version.storage_path !== "string"
      || typeof version.file_name !== "string"
      || typeof version.content_type !== "string"
      || typeof version.byte_size !== "number"
      || typeof version.created_at !== "string"
      || !isProcessingStatus(version.processing_status)
      || (
        version.processing_error !== null
        && typeof version.processing_error !== "string"
      )
    ) {
      throw new Error("Supabase returned invalid document version metadata.");
    }

    return {
      id: version.id,
      organization_id: version.organization_id,
      document_id: version.document_id,
      version_number: version.version_number,
      storage_path: version.storage_path,
      file_name: version.file_name,
      content_type: version.content_type,
      byte_size: version.byte_size,
      created_at: version.created_at,
      processing_status: version.processing_status,
      processing_error: version.processing_error,
    };
  });
}

function parseDocumentAnswer(value: unknown): DocumentAnswer {
  if (
    !isRecord(value)
    || typeof value.conversation_id !== "string"
    || typeof value.answer !== "string"
    || !Array.isArray(value.citations)
    || (
      value.evidence_status !== "grounded"
      && value.evidence_status !== "limited"
      && value.evidence_status !== "personalized"
      && value.evidence_status !== "insufficient"
    )
    || !Array.isArray(value.follow_up_questions)
  ) {
    throw new Error("The retrieval service returned an invalid answer.");
  }

  const citations = value.citations.map((citation) => {
    if (
      !isRecord(citation)
      || typeof citation.source_id !== "string"
      || typeof citation.chunk_id !== "string"
      || typeof citation.document_id !== "string"
      || typeof citation.version_id !== "string"
      || typeof citation.title !== "string"
      || typeof citation.file_name !== "string"
      || typeof citation.version_number !== "number"
      || typeof citation.chunk_index !== "number"
      || !isRecord(citation.location)
      || typeof citation.excerpt !== "string"
    ) {
      throw new Error("The retrieval service returned invalid citation data.");
    }

    const location: Record<string, string | number> = {};
    for (const [key, detail] of Object.entries(citation.location)) {
      if (typeof detail === "string" || typeof detail === "number") {
        location[key] = detail;
      } else {
        throw new Error("The retrieval service returned invalid citation data.");
      }
    }

    return {
      source_id: citation.source_id,
      chunk_id: citation.chunk_id,
      document_id: citation.document_id,
      version_id: citation.version_id,
      title: citation.title,
      file_name: citation.file_name,
      version_number: citation.version_number,
      chunk_index: citation.chunk_index,
      location,
      excerpt: citation.excerpt,
    };
  });
  const followUpQuestions = value.follow_up_questions.map((suggestion) => {
    if (typeof suggestion !== "string") {
      throw new Error("The retrieval service returned invalid follow-up suggestions.");
    }
    return suggestion;
  });

  return {
    conversation_id: value.conversation_id,
    answer: value.answer,
    citations,
    evidence_status: value.evidence_status,
    follow_up_questions: followUpQuestions,
  };
}

async function readAnswerStream(
  response: Response,
  onDelta: (text: string) => void,
  onProgress: (stage: string) => void,
  onSaved: (conversationId: string) => void,
): Promise<unknown> {
  if (!response.body) {
    throw new Error("The retrieval service did not open an answer stream.");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: unknown;

  function processEvent(block: string) {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of block.split(/\r?\n/)) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length === 0) {
      return;
    }
    let data: unknown;
    try {
      data = JSON.parse(dataLines.join("\n")) as unknown;
    } catch {
      throw new Error("The retrieval service returned an invalid answer event.");
    }
    if (eventName === "progress" && isRecord(data) && typeof data.stage === "string") {
      onProgress(data.stage);
    } else if (eventName === "delta" && isRecord(data) && typeof data.text === "string") {
      onDelta(data.text);
    } else if (
      eventName === "saved"
      && isRecord(data)
      && typeof data.conversation_id === "string"
    ) {
      onSaved(data.conversation_id);
    } else if (eventName === "done") {
      result = data;
    } else if (eventName === "error") {
      const message = isRecord(data) && typeof data.detail === "string"
        ? data.detail
        : "The answer stream could not be completed.";
      throw new Error(message);
    }
  }

  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      processEvent(block);
    }
    if (done) {
      break;
    }
  }
  if (buffer.trim()) {
    processEvent(buffer);
  }
  if (result === undefined) {
    throw new Error("The answer stream ended before completion.");
  }
  return result;
}

function parseConversations(value: unknown): ConversationRecord[] {
  if (!Array.isArray(value)) {
    throw new Error("Supabase returned an invalid conversation list.");
  }
  return value.map((conversation) => {
    if (
      !isRecord(conversation)
      || typeof conversation.id !== "string"
      || typeof conversation.organization_id !== "string"
      || typeof conversation.title !== "string"
      || typeof conversation.last_message_at !== "string"
    ) {
      throw new Error("Supabase returned invalid conversation metadata.");
    }
    return {
      id: conversation.id,
      organization_id: conversation.organization_id,
      title: conversation.title,
      last_message_at: conversation.last_message_at,
    };
  });
}

function parseConversationMessages(
  messageData: unknown,
  citationData: unknown,
): ConversationMessage[] {
  if (!Array.isArray(messageData) || !Array.isArray(citationData)) {
    throw new Error("Supabase returned invalid conversation messages.");
  }

  const citationsByMessage = new Map<string, DocumentCitation[]>();
  for (const citation of citationData) {
    if (
      !isRecord(citation)
      || typeof citation.message_id !== "string"
      || typeof citation.source_id !== "string"
      || (citation.chunk_id !== null && typeof citation.chunk_id !== "string")
      || typeof citation.document_id !== "string"
      || typeof citation.version_id !== "string"
      || typeof citation.title !== "string"
      || typeof citation.file_name !== "string"
      || typeof citation.version_number !== "number"
      || typeof citation.chunk_index !== "number"
      || !isRecord(citation.location)
      || typeof citation.excerpt !== "string"
    ) {
      throw new Error("Supabase returned invalid citation data.");
    }

    const location: Record<string, string | number> = {};
    for (const [key, detail] of Object.entries(citation.location)) {
      if (typeof detail !== "string" && typeof detail !== "number") {
        throw new Error("Supabase returned invalid citation data.");
      }
      location[key] = detail;
    }

    const messageCitations = citationsByMessage.get(citation.message_id) ?? [];
    messageCitations.push({
      source_id: citation.source_id,
      chunk_id: citation.chunk_id,
      document_id: citation.document_id,
      version_id: citation.version_id,
      title: citation.title,
      file_name: citation.file_name,
      version_number: citation.version_number,
      chunk_index: citation.chunk_index,
      location,
      excerpt: citation.excerpt,
    });
    citationsByMessage.set(citation.message_id, messageCitations);
  }

  return messageData.map((message) => {
    if (
      !isRecord(message)
      || typeof message.id !== "string"
      || typeof message.position !== "number"
      || (message.role !== "user" && message.role !== "assistant")
      || typeof message.content !== "string"
      || typeof message.created_at !== "string"
    ) {
      throw new Error("Supabase returned invalid conversation messages.");
    }
    return {
      id: message.id,
      position: message.position,
      role: message.role,
      content: message.content,
      created_at: message.created_at,
      citations: citationsByMessage.get(message.id) ?? [],
    };
  });
}

function formatCitationLocation(location: Record<string, string | number>): string {
  const labels = [
    ["page", "Page"],
    ["heading", "Section"],
    ["sheet", "Sheet"],
    ["slide", "Slide"],
    ["section", "Section"],
  ] as const;
  return labels
    .filter(([key]) => location[key] !== undefined)
    .map(([key, label]) => `${label} ${location[key]}`)
    .join(" · ");
}

function renderAnswerContent(
  content: string,
  messageId: string,
  citations: DocumentCitation[],
): ReactNode[] {
  const citationIds = new Set(citations.map((citation) => citation.source_id));
  const blocks: ReactNode[] = [];
  const lines = content.split(/\r?\n/);
  let paragraph: string[] = [];
  let listItems: string[] = [];

  function renderInline(text: string, keyPrefix: string): ReactNode[] {
    const parts = text.split(/(\*\*[^*\n]+\*\*|\[S\d+\])/g);
    return parts.map((part, index) => {
      const key = `${keyPrefix}-${index}`;
      const citationMatch = /^\[(S\d+)\]$/.exec(part);
      if (citationMatch && citationIds.has(citationMatch[1])) {
        return (
          <a
            className="answer-citation-link"
            href={`#citation-${messageId}-${citationMatch[1]}`}
            key={key}
            aria-label={`Jump to source ${citationMatch[1]}`}
          >
            {part}
          </a>
        );
      }
      if (part.startsWith("**") && part.endsWith("**")) {
        return <strong key={key}>{part.slice(2, -2)}</strong>;
      }
      return part;
    });
  }

  function flushParagraph() {
    if (paragraph.length) {
      blocks.push(
        <p key={`paragraph-${blocks.length}`}>
          {renderInline(paragraph.join(" "), `paragraph-${blocks.length}`)}
        </p>,
      );
      paragraph = [];
    }
  }

  function flushList() {
    if (listItems.length) {
      blocks.push(
        <ul key={`list-${blocks.length}`}>
          {listItems.map((item, index) => (
            <li key={`list-${blocks.length}-${index}`}>
              {renderInline(item, `list-${blocks.length}-${index}`)}
            </li>
          ))}
        </ul>,
      );
      listItems = [];
    }
  }

  lines.forEach((line) => {
    const bullet = /^\s*[-*]\s+(.+)$/.exec(line);
    if (bullet) {
      flushParagraph();
      listItems.push(bullet[1]);
    } else if (line.trim()) {
      flushList();
      paragraph.push(line.trim());
    } else {
      flushParagraph();
      flushList();
    }
  });
  flushParagraph();
  flushList();

  return blocks;
}

function getProcessingLabel(status: DocumentVersion["processing_status"]): string {
  switch (status) {
    case "ready":
      return "Indexed";
    case "processing":
      return "Indexing";
    case "failed":
      return "Indexing failed";
    default:
      return "Not indexed";
  }
}

function formatFileSize(byteSize: number): string {
  if (byteSize < 1024 * 1024) {
    return `${Math.max(1, Math.round(byteSize / 1024))} KB`;
  }
  return `${(byteSize / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

function getFileContentType(file: File): string {
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  return FILE_TYPES[extension] ?? "";
}

function getSafeStorageFileName(fileName: string): string {
  const safeName = fileName
    .normalize("NFKD")
    .replace(/[^\w.-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 180);

  if (!safeName || safeName === "." || safeName === "..") {
    throw new Error("The file name is not supported.");
  }
  return safeName;
}

export function DocumentLibrary({
  userId,
  email,
  isOrganizationAdmin,
  view,
  initialConversationId,
}: {
  userId: string;
  email: string;
  isOrganizationAdmin: boolean;
  view: "ask" | "chats" | "documents";
  initialConversationId?: string;
}) {
  const [organizations, setOrganizations] = useState<OrganizationOption[]>([]);
  const [selectedOrganizationId, setSelectedOrganizationId] = useState("");
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [versions, setVersions] = useState<DocumentVersion[]>([]);
  const [activeJobsByVersion, setActiveJobsByVersion] = useState<
    Map<string, ActiveProcessingJob>
  >(new Map());
  const [canManageDocuments, setCanManageDocuments] = useState(false);
  const [hasDocumentAccess, setHasDocumentAccess] = useState(false);
  const [organizationsLoading, setOrganizationsLoading] = useState(true);
  const [libraryLoading, setLibraryLoading] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [processingVersionId, setProcessingVersionId] = useState("");
  const [deletingDocumentId, setDeletingDocumentId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [errorMessage, setErrorMessage] = useState("");
  const [statusMessage, setStatusMessage] = useState("");
  const [question, setQuestion] = useState("");
  const [isAsking, setIsAsking] = useState(false);
  const [askError, setAskError] = useState("");
  const [askStatus, setAskStatus] = useState("");
  const [streamingAnswer, setStreamingAnswer] = useState("");
  const [followUpSuggestions, setFollowUpSuggestions] = useState<string[]>([]);
  const [conversations, setConversations] = useState<ConversationRecord[]>([]);
  const [selectedConversationId, setSelectedConversationId] = useState(
    initialConversationId ?? "",
  );
  const [conversationTitleDraft, setConversationTitleDraft] = useState("");
  const [conversationMessages, setConversationMessages] = useState<ConversationMessage[]>([]);
  const [feedbackByMessage, setFeedbackByMessage] = useState<Map<string, string>>(new Map());
  const [feedbackSavingMessageId, setFeedbackSavingMessageId] = useState("");
  const [regenerateMessageId, setRegenerateMessageId] = useState("");
  const [conversationsLoading, setConversationsLoading] = useState(false);
  const [messagesLoading, setMessagesLoading] = useState(false);
  const [conversationError, setConversationError] = useState("");
  const [preview, setPreview] = useState<{
    version: DocumentVersion;
    url: string;
  } | null>(null);
  const [deletionTarget, setDeletionTarget] = useState<DocumentRecord | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const previewDialogRef = useRef<HTMLDialogElement>(null);
  const deletionDialogRef = useRef<HTMLDialogElement>(null);
  const chatFormRef = useRef<HTMLFormElement>(null);
  const libraryRequestRef = useRef(0);
  const askRequestRef = useRef(0);
  const askAbortControllerRef = useRef<AbortController | null>(null);
  const pendingRequestRef = useRef<{
    question: string;
    conversationId: string;
    requestId: string;
    savedConversationId: string | null;
  } | null>(null);
  const conversationsRequestRef = useRef(0);
  const messagesRequestRef = useRef(0);
  const router = useRouter();

  const selectedOrganization = organizations.find(
    (organization) => organization.id === selectedOrganizationId,
  );
  const selectedConversation = conversations.find(
    (conversation) => conversation.id === selectedConversationId,
  );
  useEffect(() => {
    setConversationTitleDraft(selectedConversation?.title ?? "");
  }, [selectedConversation?.id, selectedConversation?.title]);
  const versionsByDocument = useMemo(() => {
    const grouped = new Map<string, DocumentVersion[]>();
    for (const version of versions) {
      const current = grouped.get(version.document_id) ?? [];
      current.push(version);
      grouped.set(version.document_id, current);
    }
    return grouped;
  }, [versions]);
  const orderedDocuments = useMemo(
    () => [...documents].sort((left, right) => {
      const leftDate = versionsByDocument.get(left.id)?.[0]?.created_at ?? left.updated_at;
      const rightDate = versionsByDocument.get(right.id)?.[0]?.created_at ?? right.updated_at;
      return rightDate.localeCompare(leftDate);
    }),
    [documents, versionsByDocument],
  );

  function startNewConversation() {
    if (isAsking) {
      return;
    }
    messagesRequestRef.current += 1;
    setSelectedConversationId("");
    pendingRequestRef.current = null;
    setConversationMessages([]);
    setMessagesLoading(false);
    setQuestion("");
    setAskError("");
    setAskStatus("");
    setFollowUpSuggestions([]);
    setRegenerateMessageId("");
  }

  async function loadOrganizations() {
    setOrganizationsLoading(true);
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
      setOrganizationsLoading(false);
    }
  }

  async function loadLibrary(organizationId: string) {
    const requestId = ++libraryRequestRef.current;
    setLibraryLoading(true);
    setErrorMessage("");
    setStatusMessage("");
    setDocuments([]);
    setVersions([]);
    setActiveJobsByVersion(new Map());
    setHasDocumentAccess(false);
    setCanManageDocuments(false);

    try {
      const supabase = createClient();
      const [readResult, manageResult] = await Promise.all([
        supabase.rpc("has_org_permission", {
          p_organization_id: organizationId,
          p_permission_key: "documents.read",
        }),
        supabase.rpc("has_org_permission", {
          p_organization_id: organizationId,
          p_permission_key: "documents.manage",
        }),
      ]);
      if (requestId !== libraryRequestRef.current) {
        return;
      }

      if (readResult.error || manageResult.error) {
        throw new Error(
          readResult.error?.message
          ?? manageResult.error?.message
          ?? "Document permissions could not be checked.",
        );
      }
      if (typeof readResult.data !== "boolean" || typeof manageResult.data !== "boolean") {
        throw new Error("Supabase returned invalid document permissions.");
      }

      const hasAccess = readResult.data || manageResult.data;
      setHasDocumentAccess(hasAccess);
      setCanManageDocuments(manageResult.data);
      if (!hasAccess) {
        return;
      }

      const [documentsResult, versionsResult, jobsResult] = await Promise.all([
        supabase
          .from("documents")
          .select(
            "id, organization_id, title, description, created_at, updated_at, deletion_started_at",
          )
          .eq("organization_id", organizationId)
          .order("updated_at", { ascending: false }),
        supabase
          .from("document_versions")
          .select(
            "id, organization_id, document_id, version_number, storage_path, file_name, content_type, byte_size, created_at, processing_status, processing_error",
          )
          .eq("organization_id", organizationId)
          .order("version_number", { ascending: false }),
        supabase
          .from("processing_jobs")
          .select("version_id, status, stage")
          .eq("organization_id", organizationId)
          .in("status", ["queued", "processing"])
          .order("created_at", { ascending: false }),
      ]);
      if (requestId !== libraryRequestRef.current) {
        return;
      }

      if (documentsResult.error || versionsResult.error || jobsResult.error) {
        throw new Error(
          documentsResult.error?.message
          ?? versionsResult.error?.message
          ?? jobsResult.error?.message
          ?? "The document library could not be loaded.",
        );
      }

      const jobsByVersion = new Map<string, ActiveProcessingJob>();
      for (const job of jobsResult.data) {
        if (
          typeof job.version_id !== "string"
          || (job.status !== "queued" && job.status !== "processing")
          || typeof job.stage !== "string"
        ) {
          throw new Error("Supabase returned invalid indexing-job data.");
        }
        jobsByVersion.set(job.version_id, { status: job.status, stage: job.stage });
      }
      setDocuments(parseDocuments(documentsResult.data));
      setVersions(parseVersions(versionsResult.data));
      setActiveJobsByVersion(jobsByVersion);
    } catch (error) {
      if (requestId === libraryRequestRef.current) {
        setErrorMessage(
          error instanceof Error ? error.message : "The document library could not be loaded.",
        );
      }
    } finally {
      if (requestId === libraryRequestRef.current) {
        setLibraryLoading(false);
      }
    }
  }

  async function loadConversations(organizationId: string) {
    const requestId = ++conversationsRequestRef.current;
    setConversationsLoading(true);
    setConversationError("");

    try {
      const supabase = createClient();
      const { data, error } = await supabase
        .from("conversations")
        .select("id, organization_id, title, last_message_at")
        .eq("organization_id", organizationId)
        .order("last_message_at", { ascending: false });

      if (requestId !== conversationsRequestRef.current) {
        return;
      }
      if (error) {
        throw new Error(error.message);
      }

      const nextConversations = parseConversations(data);
      setConversations(nextConversations);
      setSelectedConversationId((current) => {
        if (view === "ask") {
          return "";
        }
        if (
          initialConversationId
          && nextConversations.some((conversation) => conversation.id === initialConversationId)
        ) {
          return initialConversationId;
        }
        return nextConversations.some((conversation) => conversation.id === current)
          ? current
          : view === "chats"
            ? nextConversations[0]?.id ?? ""
            : "";
      });
    } catch (error) {
      if (requestId === conversationsRequestRef.current) {
        setConversationError(
          error instanceof Error ? error.message : "Conversation history could not be loaded.",
        );
      }
    } finally {
      if (requestId === conversationsRequestRef.current) {
        setConversationsLoading(false);
      }
    }
  }

  async function loadConversationMessages(organizationId: string, conversationId: string) {
    const requestId = ++messagesRequestRef.current;
    setMessagesLoading(true);
    setConversationError("");
    setConversationMessages([]);

    try {
      const supabase = createClient();
      const { data: messageData, error: messageError } = await supabase
        .from("messages")
        .select("id, position, role, content, created_at")
        .eq("organization_id", organizationId)
        .eq("conversation_id", conversationId)
        .order("position", { ascending: true });

      if (requestId !== messagesRequestRef.current) {
        return;
      }
      if (messageError) {
        throw new Error(messageError.message);
      }

      const validMessages = parseConversationMessages(messageData, []);
      const messageIds = validMessages.map((message) => message.id);
      let citationData: unknown[] = [];
      let feedbackData: unknown[] = [];
      if (messageIds.length > 0) {
        const { data, error } = await supabase
          .from("message_citations")
          .select(
            "message_id, source_id, chunk_id, document_id, version_id, title, file_name, version_number, chunk_index, location, excerpt",
          )
          .eq("organization_id", organizationId)
          .in("message_id", messageIds)
          .order("source_id", { ascending: true });
        if (requestId !== messagesRequestRef.current) {
          return;
        }
        if (error) {
          throw new Error(error.message);
        }
        citationData = data;

        const { data: savedFeedback, error: feedbackError } = await supabase
          .from("message_feedback")
          .select("message_id, rating")
          .eq("organization_id", organizationId)
          .in("message_id", messageIds);
        if (requestId !== messagesRequestRef.current) {
          return;
        }
        if (feedbackError) {
          throw new Error(feedbackError.message);
        }
        feedbackData = savedFeedback;
      }

      const feedback = new Map<string, string>();
      for (const entry of feedbackData) {
        if (
          !isRecord(entry)
          || typeof entry.message_id !== "string"
          || (entry.rating !== "helpful" && entry.rating !== "not_helpful")
        ) {
          throw new Error("Supabase returned invalid saved message feedback.");
        }
        feedback.set(entry.message_id, entry.rating);
      }
      setFeedbackByMessage(feedback);
      setConversationMessages(parseConversationMessages(messageData, citationData));
    } catch (error) {
      if (requestId === messagesRequestRef.current) {
        setConversationError(
          error instanceof Error ? error.message : "Conversation messages could not be loaded.",
        );
      }
    } finally {
      if (requestId === messagesRequestRef.current) {
        setMessagesLoading(false);
      }
    }
  }

  useEffect(() => {
    void loadOrganizations();
  }, [userId]);

  useEffect(() => {
    if (selectedOrganizationId) {
      void loadLibrary(selectedOrganizationId);
    } else {
      libraryRequestRef.current += 1;
      setLibraryLoading(false);
      setDocuments([]);
      setVersions([]);
      setActiveJobsByVersion(new Map());
      setHasDocumentAccess(false);
      setCanManageDocuments(false);
    }
  }, [selectedOrganizationId]);

  useEffect(() => {
    if (
      (view === "ask" || view === "chats")
      && selectedOrganizationId
      && hasDocumentAccess
      && !libraryLoading
    ) {
      void loadConversations(selectedOrganizationId);
      return;
    }
    conversationsRequestRef.current += 1;
    setConversations([]);
    setSelectedConversationId("");
    setConversationsLoading(false);
  }, [
    view,
    initialConversationId,
    selectedOrganizationId,
    hasDocumentAccess,
    libraryLoading,
  ]);

  useEffect(() => {
    if (view === "chats" && initialConversationId) {
      messagesRequestRef.current += 1;
      setSelectedConversationId(initialConversationId);
      setConversationMessages([]);
      setMessagesLoading(false);
    } else if (view === "ask") {
      messagesRequestRef.current += 1;
      setSelectedConversationId("");
      setConversationMessages([]);
      setMessagesLoading(false);
    }
  }, [view, initialConversationId]);

  useEffect(() => {
    if (
      selectedOrganizationId
      && view === "chats"
      && hasDocumentAccess
      && !libraryLoading
      && selectedConversationId
    ) {
      void loadConversationMessages(selectedOrganizationId, selectedConversationId);
      return;
    }
    messagesRequestRef.current += 1;
    setConversationMessages([]);
    setMessagesLoading(false);
  }, [
    selectedOrganizationId,
    view,
    hasDocumentAccess,
    libraryLoading,
    selectedConversationId,
  ]);

  useEffect(() => {
    const dialog = previewDialogRef.current;
    if (!dialog) {
      return;
    }
    if (preview && !dialog.open) {
      dialog.showModal();
    } else if (!preview && dialog.open) {
      dialog.close();
    }
  }, [preview]);

  useEffect(() => {
    const dialog = deletionDialogRef.current;
    if (!dialog) {
      return;
    }
    if (deletionTarget && !dialog.open) {
      dialog.showModal();
    } else if (!deletionTarget && dialog.open) {
      dialog.close();
    }
  }, [deletionTarget]);

  useEffect(() => {
    askRequestRef.current += 1;
    conversationsRequestRef.current += 1;
    messagesRequestRef.current += 1;
    setConversations([]);
    setSelectedConversationId("");
    setConversationMessages([]);
    setConversationError("");
    setAskError("");
    setAskStatus("");
    setIsAsking(false);
    setPreview(null);
  }, [selectedOrganizationId]);

  function validateFile(file: File): string {
    if (!getFileContentType(file)) {
      return "Choose a PDF, Word, Excel, PowerPoint, CSV, Markdown, or text file.";
    }
    if (file.name.trim().length > 255) {
      return "Choose a file with a name shorter than 256 characters.";
    }
    if (file.size < 1 || file.size > MAX_FILE_SIZE) {
      return "Choose a non-empty file no larger than 50 MB.";
    }
    return "";
  }

  async function cleanUpEmptyDocument(
    supabase: ReturnType<typeof createClient>,
    organizationId: string,
    documentId: string,
  ): Promise<string> {
    const { error } = await supabase
      .from("documents")
      .delete()
      .eq("organization_id", organizationId)
      .eq("id", documentId);
    return error ? ` Empty document cleanup also failed: ${error.message}` : "";
  }

  async function uploadVersion(
    file: File,
    existingDocument?: DocumentRecord,
  ): Promise<void> {
    if (!selectedOrganization || !canManageDocuments) {
      setErrorMessage("You do not have permission to upload documents to this organization.");
      return;
    }

    const fileError = validateFile(file);
    if (fileError) {
      setErrorMessage(fileError);
      return;
    }

    setIsUploading(true);
    setErrorMessage("");
    setStatusMessage("");
    const supabase = createClient();
    let documentId = existingDocument?.id;
    let createdDocument = false;
    let storagePath = "";

    try {
      if (!documentId) {
        const { data, error } = await supabase
          .from("documents")
          .insert({
            organization_id: selectedOrganization.id,
            title: title.trim(),
            description: description.trim() || null,
            created_by: userId,
          })
          .select("id")
          .single();

        if (error) {
          throw new Error(error.message);
        }
        if (!data || typeof data.id !== "string") {
          throw new Error("Supabase did not return the new document identifier.");
        }
        documentId = data.id;
        createdDocument = true;
      }

      const versionId = crypto.randomUUID();
      storagePath = [
        selectedOrganization.id,
        documentId,
        versionId,
        getSafeStorageFileName(file.name),
      ].join("/");

      const { error: uploadError } = await supabase.storage
        .from(DOCUMENT_BUCKET)
        .upload(storagePath, file, {
          cacheControl: "3600",
          contentType: getFileContentType(file),
          upsert: false,
        });

      if (uploadError) {
        const cleanupMessage = createdDocument
          ? await cleanUpEmptyDocument(supabase, selectedOrganization.id, documentId)
          : "";
        throw new Error(`${uploadError.message}.${cleanupMessage}`);
      }

      const { error: versionError } = await supabase
        .from("document_versions")
        .insert({
          id: versionId,
          organization_id: selectedOrganization.id,
          document_id: documentId,
          storage_path: storagePath,
          file_name: file.name,
          content_type: getFileContentType(file),
          byte_size: file.size,
          created_by: userId,
        });

      if (versionError) {
        const { error: storageCleanupError } = await supabase.storage
          .from(DOCUMENT_BUCKET)
          .remove([storagePath]);
        const storageCleanupMessage = storageCleanupError
          ? ` Uploaded file cleanup also failed at ${storagePath}: ${storageCleanupError.message}.`
          : "";
        const documentCleanupMessage = createdDocument
          ? await cleanUpEmptyDocument(supabase, selectedOrganization.id, documentId)
          : "";
        throw new Error(
          `${versionError.message}.${storageCleanupMessage}${documentCleanupMessage}`,
        );
      }

      setTitle("");
      setDescription("");
      setSelectedFile(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      await loadLibrary(selectedOrganization.id);
      setStatusMessage(
        existingDocument ? "A new document version was uploaded." : "Document uploaded.",
      );
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "The document could not be uploaded.",
      );
    } finally {
      setIsUploading(false);
    }
  }

  async function handleNewDocumentSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedFile) {
      setErrorMessage("Choose a file to upload.");
      return;
    }
    if (!title.trim()) {
      setErrorMessage("Enter a document title.");
      return;
    }
    await uploadVersion(selectedFile);
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0] ?? null;
    setSelectedFile(file);
    setErrorMessage(file ? validateFile(file) : "");
  }

  async function downloadVersion(version: DocumentVersion) {
    setErrorMessage("");
    try {
      const supabase = createClient();
      const { data, error } = await supabase.storage
        .from(DOCUMENT_BUCKET)
        .createSignedUrl(version.storage_path, 60, { download: version.file_name });

      if (error) {
        setErrorMessage(error.message);
        return;
      }

      if (!data?.signedUrl) {
        setErrorMessage("Supabase did not return a document download link.");
        return;
      }
      window.location.assign(data.signedUrl);
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "The document download could not be started.",
      );
    }
  }

  async function previewVersion(version: DocumentVersion) {
    if (!isPreviewable(version)) {
      setErrorMessage("Preview is available for PDF, CSV, Markdown, and plain-text files.");
      return;
    }

    setErrorMessage("");
    try {
      const supabase = createClient();
      const { data, error } = await supabase.storage
        .from(DOCUMENT_BUCKET)
        .createSignedUrl(version.storage_path, 60);
      if (error) {
        throw new Error(error.message);
      }
      if (!data?.signedUrl) {
        throw new Error("Supabase did not return a document preview link.");
      }
      setPreview({ version, url: data.signedUrl });
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "The document preview could not be opened.",
      );
    }
  }

  async function processVersion(version: DocumentVersion) {
    setProcessingVersionId(version.id);
    setErrorMessage("");
    setStatusMessage("");

    try {
      const supabase = createClient();
      const { data, error } = await supabase.auth.getSession();
      if (error) {
        throw new Error(error.message);
      }
      if (!data.session || data.session.user.id !== userId) {
        throw new Error("Your session has expired. Sign in again to index documents.");
      }

      const response = await fetch(
        `${API_BASE_URL}/api/v1/organizations/${version.organization_id}`
          + `/documents/${version.document_id}/versions/${version.id}/process`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${data.session.access_token}` },
        },
      );
      let payload: unknown;
      try {
        payload = await response.json();
      } catch {
        throw new Error("The indexing service returned an invalid response.");
      }
      if (!response.ok) {
        const detail = isRecord(payload) && typeof payload.detail === "string"
          ? payload.detail
          : "The document could not be indexed.";
        throw new Error(detail);
      }
      if (
        !isRecord(payload)
        || payload.status !== "queued"
        || payload.chunk_count !== 0
      ) {
        throw new Error("The indexing service returned an invalid result.");
      }

      await loadLibrary(version.organization_id);
      setStatusMessage(
        `Indexing was queued for ${version.file_name}. The worker will update its status when complete.`,
      );
    } catch (error) {
      await loadLibrary(version.organization_id);
      setErrorMessage(
        error instanceof Error ? error.message : "The document could not be indexed.",
      );
    } finally {
      setProcessingVersionId("");
    }
  }

  async function deleteDocument(document: DocumentRecord) {
    if (!canManageDocuments) {
      setErrorMessage("You do not have permission to delete documents in this organization.");
      return;
    }

    setDeletingDocumentId(document.id);
    setErrorMessage("");
    setStatusMessage("");
    let deletionStarted = document.deletion_started_at !== null;

    try {
      const supabase = createClient();
      const { data: beginData, error: beginError } = await supabase.rpc(
        "begin_document_deletion",
        {
          p_organization_id: document.organization_id,
          p_document_id: document.id,
        },
      );
      if (beginError) {
        throw new Error(beginError.message);
      }
      deletionStarted = true;
      if (
        !isRecord(beginData)
        || beginData.document_id !== document.id
        || !Array.isArray(beginData.storage_paths)
      ) {
        throw new Error("Supabase returned invalid document cleanup information.");
      }

      const pathPrefix = `${document.organization_id}/${document.id}/`;
      const validatedPaths: string[] = [];
      for (const path of beginData.storage_paths) {
        if (typeof path !== "string") {
          throw new Error("Supabase returned an invalid Storage path.");
        }
        if (!path.startsWith(pathPrefix)) {
          throw new Error("Supabase returned a Storage path outside this document.");
        }
        validatedPaths.push(path);
      }
      const storagePaths = [...new Set(validatedPaths)];

      for (let offset = 0; offset < storagePaths.length; offset += 100) {
        const { error: storageError } = await supabase.storage
          .from(DOCUMENT_BUCKET)
          .remove(storagePaths.slice(offset, offset + 100));
        if (storageError) {
          throw new Error(storageError.message);
        }
      }

      const { data: finishData, error: finishError } = await supabase.rpc(
        "finish_document_deletion",
        {
          p_organization_id: document.organization_id,
          p_document_id: document.id,
        },
      );
      if (finishError) {
        const { data: canStillManage, error: permissionError } = await supabase.rpc(
          "has_org_permission",
          {
            p_organization_id: document.organization_id,
            p_permission_key: "documents.manage",
          },
        );
        if (permissionError || canStillManage !== true) {
          throw new Error(
            `${finishError.message} The deletion result could not be verified; retry removal.`,
          );
        }
        const { data: remainingDocument, error: checkError } = await supabase
          .from("documents")
          .select("id")
          .eq("organization_id", document.organization_id)
          .eq("id", document.id)
          .maybeSingle();
        if (checkError) {
          throw new Error(
            `${finishError.message} The deletion result could not be verified; retry removal.`,
          );
        }
        if (remainingDocument) {
          throw new Error(finishError.message);
        }
      } else if (
        !isRecord(finishData)
        || finishData.deleted !== true
        || typeof finishData.removed_conversations !== "number"
      ) {
        throw new Error("Supabase returned an invalid document deletion result.");
      }

      if (preview?.version.document_id === document.id) {
        setPreview(null);
      }
      await Promise.all([
        loadLibrary(document.organization_id),
        loadConversations(document.organization_id),
      ]);
      const removedConversations = (
        isRecord(finishData) && typeof finishData.removed_conversations === "number"
      )
        ? finishData.removed_conversations
        : null;
      setStatusMessage(
        `“${document.title}” and all of its stored versions, indexed content, and citations `
        + "have been permanently removed."
        + (removedConversations
          ? ` ${removedConversations} conversation${removedConversations === 1 ? " was" : "s were"} also removed.`
          : ""),
      );
    } catch (error) {
      await loadLibrary(document.organization_id);
      setErrorMessage(
        deletionStarted
          ? `Document removal is incomplete. It is excluded from AI search; retry removal to finish cleanup. ${
            error instanceof Error ? error.message : "The cleanup request failed."
          }`
          : error instanceof Error
            ? error.message
            : "The document could not be deleted.",
      );
    } finally {
      setDeletingDocumentId("");
    }
  }

  async function askDocuments(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const currentQuestion = question.trim();
    if (!selectedOrganizationId || !hasDocumentAccess || !currentQuestion) {
      setAskError("Choose an organization and enter a question.");
      return;
    }

    const requestId = ++askRequestRef.current;
    const organizationId = selectedOrganizationId;
    let requestIdentity: {
      question: string;
      conversationId: string;
      requestId: string;
      savedConversationId: string | null;
    } | null = null;
    if (!regenerateMessageId) {
      const previousRequest = pendingRequestRef.current;
      requestIdentity = (
        previousRequest
        && previousRequest.question === currentQuestion
        && (
          previousRequest.conversationId === selectedConversationId
          || previousRequest.savedConversationId === selectedConversationId
        )
      )
        ? previousRequest
        : {
          question: currentQuestion,
          conversationId: selectedConversationId,
          requestId: crypto.randomUUID(),
          savedConversationId: null,
        };
      pendingRequestRef.current = requestIdentity;
    }
    const abortController = new AbortController();
    askAbortControllerRef.current = abortController;
    setIsAsking(true);
    setAskError("");
    setAskStatus("");
    setStreamingAnswer("");
    setFollowUpSuggestions([]);

    try {
      const supabase = createClient();
      const { data, error } = await supabase.auth.getSession();
      if (error) {
        throw new Error(error.message);
      }
      if (!data.session || data.session.user.id !== userId) {
        throw new Error("Your session has expired. Sign in again to ask a question.");
      }

      const response = await fetch(
        `/api/organizations/${organizationId}/ask?stream=1`,
        {
          method: "POST",
          headers: {
            Authorization: `******`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            question: currentQuestion,
            conversation_id: selectedConversationId || null,
            request_id: requestIdentity?.requestId,
            regenerate_message_id: regenerateMessageId || null,
          }),
          signal: abortController.signal,
        },
      );
      if (!response.ok) {
        let payload: unknown;
        try {
          payload = await response.json();
        } catch {
          throw new Error("The retrieval service returned an invalid response.");
        }
        const detail = isRecord(payload) && typeof payload.detail === "string"
          ? payload.detail
          : "The question could not be answered.";
        throw new Error(detail);
      }

      const payload = await readAnswerStream(
        response,
        (delta) => setStreamingAnswer((current) => current + delta),
        (stage) => setAskStatus(
          stage === "checking_access" ? "Checking access…"
            : stage === "searching_documents" ? "Searching documents…"
              : stage === "refining_search" ? "Refining the search…"
                : stage === "checking_evidence" ? "Checking source evidence…"
                  : stage === "saving_answer" ? "Saving the grounded answer…"
                    : "Preparing your answer…",
        ),
        (conversationId) => {
          setSelectedConversationId(conversationId);
          if (requestIdentity) {
            requestIdentity.savedConversationId = conversationId;
          }
          void loadConversations(organizationId);
          void loadConversationMessages(organizationId, conversationId);
        },
      );
      const answer = parseDocumentAnswer(payload);
      if (requestId !== askRequestRef.current) {
        return;
      }
      setSelectedConversationId(answer.conversation_id);
      setQuestion("");
      setStreamingAnswer("");
      setFollowUpSuggestions(answer.follow_up_questions);
      setRegenerateMessageId("");
      if (requestIdentity && pendingRequestRef.current === requestIdentity) {
        pendingRequestRef.current = null;
      }
      await loadConversations(organizationId);
      if (requestId !== askRequestRef.current) {
        return;
      }
      if (view === "chats") {
        await loadConversationMessages(organizationId, answer.conversation_id);
        setAskStatus(
          answer.evidence_status === "personalized"
            ? "Personalized calculation based on your employee profile; no handbook passage was cited."
            : answer.citations.length
            ? `Answer grounded in ${answer.citations.length} document passage${answer.citations.length === 1 ? "" : "s"}.`
            : "No relevant indexed passages were found.",
        );
      } else {
        router.push(`/workspace/chats?conversation=${encodeURIComponent(answer.conversation_id)}`);
      }
    } catch (error) {
      if (requestId === askRequestRef.current) {
        if (error instanceof DOMException && error.name === "AbortError") {
          setAskStatus("Stopped. Any answer already saved remains in the conversation.");
        } else {
          setAskError(
            error instanceof Error ? error.message : "The question could not be answered.",
          );
        }
      }
    } finally {
      if (requestId === askRequestRef.current) {
        setIsAsking(false);
        askAbortControllerRef.current = null;
      }
    }
  }

  function regenerateAnswer(userMessage: ConversationMessage) {
    if (isAsking) {
      return;
    }
    setQuestion(userMessage.content);
    setRegenerateMessageId(userMessage.id);
    window.setTimeout(() => chatFormRef.current?.requestSubmit(), 0);
  }

  async function renameConversation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const newTitle = conversationTitleDraft.trim();
    if (!selectedConversationId || !selectedOrganizationId || !newTitle) {
      setConversationError("Enter a conversation title.");
      return;
    }
    try {
      const supabase = createClient();
      const { data, error } = await supabase
        .from("conversations")
        .update({ title: newTitle })
        .eq("organization_id", selectedOrganizationId)
        .eq("id", selectedConversationId)
        .select("id");
      if (error) {
        throw new Error(error.message);
      }
      if (!data || data.length !== 1) {
        throw new Error("The conversation was not found or you no longer have permission to rename it.");
      }
      setConversations((current) => current.map((conversation) => (
        conversation.id === selectedConversationId
          ? { ...conversation, title: newTitle }
          : conversation
      )));
      setConversationError("");
    } catch (error) {
      setConversationError(
        error instanceof Error ? error.message : "The conversation title could not be updated.",
      );
    }
  }

  async function saveMessageFeedback(messageId: string, rating: "helpful" | "not_helpful") {
    if (!selectedOrganizationId) {
      return;
    }
    setFeedbackSavingMessageId(messageId);
    try {
      const supabase = createClient();
      const { error } = await supabase
        .from("message_feedback")
        .upsert(
          {
            organization_id: selectedOrganizationId,
            message_id: messageId,
            rating,
          },
          { onConflict: "organization_id,message_id,user_id" },
        );
      if (error) {
        throw new Error(error.message);
      }
      setFeedbackByMessage((current) => new Map(current).set(messageId, rating));
    } catch (error) {
      setConversationError(
        error instanceof Error ? error.message : "Your feedback could not be saved.",
      );
    } finally {
      setFeedbackSavingMessageId("");
    }
  }

  async function copyAnswer(content: string) {
    try {
      await navigator.clipboard.writeText(content);
      setAskStatus("Answer copied.");
    } catch (error) {
      setConversationError(
        error instanceof Error ? error.message : "The answer could not be copied.",
      );
    }
  }

  function handleVersionFileChange(
    event: ChangeEvent<HTMLInputElement>,
    document: DocumentRecord,
  ) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (file) {
      void uploadVersion(file, document);
    }
  }

  return (
    <WorkspaceLayout
      activePage={view}
      isOrganizationAdmin={isOrganizationAdmin}
      newConversationDisabled={isAsking}
      onNewConversation={view === "ask" ? startNewConversation : undefined}
      userEmail={email}
      sidebarContent={
        <>
          <section className="sidebar-organization">
            <p className="sidebar-section-label">
              <WorkspaceIcon name="building" size={14} />
              <span>YOUR WORKSPACE</span>
            </p>
            <label className="organization-picker">
              <span className="visually-hidden">Organization</span>
              <select
                aria-label="Organization"
                disabled={organizationsLoading || organizations.length === 0}
                value={selectedOrganizationId}
                onChange={(event) => setSelectedOrganizationId(event.currentTarget.value)}
              >
                {organizations.length === 0 ? <option value="">No organizations</option> : null}
                {organizations.map((organization) => (
                  <option key={organization.id} value={organization.id}>
                    {organization.name}
                  </option>
                ))}
              </select>
            </label>
          </section>

          {view === "ask" || view === "chats" ? (
            <section className="sidebar-conversations" aria-labelledby="sidebar-recent-title">
            <div className="sidebar-section-heading">
              <h2 id="sidebar-recent-title">Recent conversations</h2>
              {conversations.length > 0 ? <span>{conversations.length}</span> : null}
            </div>
            {conversationsLoading ? (
              <p className="sidebar-empty" role="status">Loading conversations…</p>
            ) : conversations.length === 0 ? (
              <p className="sidebar-empty">Your saved questions will appear here.</p>
            ) : (
              <ul>
                {conversations.map((conversation) => (
                  <li key={conversation.id}>
                    <Link
                      aria-current={conversation.id === selectedConversationId ? "page" : undefined}
                      aria-disabled={isAsking || undefined}
                      className="conversation-select"
                      href={`/workspace/chats?conversation=${encodeURIComponent(conversation.id)}`}
                      onClick={(event) => {
                        if (isAsking) {
                          event.preventDefault();
                        }
                      }}
                    >
                      <span>{conversation.title}</span>
                      <time dateTime={conversation.last_message_at}>
                        {formatDate(conversation.last_message_at)}
                      </time>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
            {conversationError ? (
              <p className="sidebar-error" role="alert">{conversationError}</p>
            ) : null}
            </section>
          ) : null}
        </>
      }
    >
      <div className="document-library" data-ui>
        {errorMessage ? <p className="document-message error" role="alert">{errorMessage}</p> : null}
        {statusMessage ? (
          <p className="document-message success" role="status">{statusMessage}</p>
        ) : null}

        {organizationsLoading ? (
          <div className="workspace-empty-state" role="status">
            <span className="empty-state-icon"><WorkspaceIcon name="sparkles" size={20} /></span>
            <h1>Loading your workspace</h1>
            <p>Getting your organization and documents ready.</p>
          </div>
        ) : organizations.length === 0 ? (
          <div className="workspace-empty-state">
            <span className="empty-state-icon"><WorkspaceIcon name="building" size={20} /></span>
            <h1>Your workspace is almost ready</h1>
            <p>
              You do not have an active organization membership yet. Ask an organization
              administrator to add your account.
            </p>
          </div>
        ) : libraryLoading ? (
          <div className="workspace-empty-state" role="status">
            <span className="empty-state-icon"><WorkspaceIcon name="file" size={20} /></span>
            <h1>Loading organization documents</h1>
            <p>Your private knowledge library will be ready in a moment.</p>
          </div>
        ) : !hasDocumentAccess ? (
          <div className="workspace-empty-state">
            <span className="empty-state-icon"><WorkspaceIcon name="shield" size={20} /></span>
            <h1>Access is permission-based</h1>
            <p>
              Your organization has not granted you document access. Ask an administrator to
              assign documents.read or documents.manage.
            </p>
          </div>
        ) : (
          <>
            {view === "ask" ? (
              <section className="document-ask" aria-labelledby="document-ask-title">
                <div className="document-ask-heading">
                  <p className="section-eyebrow">YOUR ORGANIZATION KNOWLEDGE</p>
                  <h1 id="document-ask-title">Ready when you are.</h1>
                  <p>Ask a question and get a clear answer grounded in your team’s documents.</p>
                </div>

                <form className="document-ask-form" onSubmit={askDocuments}>
                  <label className="visually-hidden" htmlFor="document-question">Ask a question</label>
                  <textarea
                    id="document-question"
                    maxLength={2000}
                    onChange={(event) => setQuestion(event.currentTarget.value)}
                    placeholder="Ask anything about your organization…"
                    required
                    rows={2}
                    value={question}
                  />
                  <div className="ask-composer-footer">
                    <span className="ask-data-note">
                      <WorkspaceIcon name="shield" size={15} />
                      <span>Answers include links back to their sources.</span>
                    </span>
                    {isAsking ? (
                      <button
                        className="secondary-button"
                        onClick={() => askAbortControllerRef.current?.abort()}
                        type="button"
                      >
                        Stop
                      </button>
                    ) : (
                      <button
                        className="primary-button document-ask-button"
                        disabled={!question.trim()}
                        type="submit"
                      >
                        <span>Ask</span>
                        <WorkspaceIcon name="arrow-up" size={16} />
                      </button>
                    )}
                  </div>
                </form>
                {isAsking && streamingAnswer ? (
                  <div className="conversation-answer streaming-answer" aria-live="polite">
                    <p>{streamingAnswer}</p>
                  </div>
                ) : null}
                {askStatus ? <p className="document-message success" role="status">{askStatus}</p> : null}
                {followUpSuggestions.length > 0 ? (
                  <div className="prompt-suggestions" aria-label="Grounded follow-up questions">
                    <span>Explore this answer</span>
                    {followUpSuggestions.map((suggestion) => (
                      <button key={suggestion} onClick={() => setQuestion(suggestion)} type="button">
                        {suggestion}
                      </button>
                    ))}
                  </div>
                ) : null}

                {askError ? <AskErrorNotice message={askError} /> : null}
              </section>
            ) : null}

            {view === "chats" ? (
              <section className="my-chats-page" aria-labelledby="my-chats-title">
                <header className="my-chats-heading">
                  <p className="section-eyebrow">YOUR SAVED CONVERSATIONS</p>
                  <h1 id="my-chats-title">My chats</h1>
                  <p>Questions and answers from your workspace, kept together with their sources.</p>
                  {selectedConversationId && selectedConversation ? (
                    <form className="conversation-title-form" onSubmit={renameConversation}>
                      <label htmlFor="conversation-title">Conversation title</label>
                      <input
                        id="conversation-title"
                        maxLength={200}
                        onChange={(event) => setConversationTitleDraft(event.currentTarget.value)}
                        value={conversationTitleDraft}
                      />
                      <button className="secondary-button" type="submit">Save title</button>
                    </form>
                  ) : null}
                </header>

                {conversationError ? (
                  <p className="document-message error" role="alert">{conversationError}</p>
                ) : null}

                {selectedConversationId || messagesLoading ? (
                  <section className="conversation-thread" aria-live="polite">
                    {messagesLoading ? (
                      <p className="document-empty" role="status">Loading this conversation…</p>
                    ) : conversationMessages.length === 0 ? (
                      <p className="document-empty">This conversation has no messages yet.</p>
                    ) : (
                      <ol className="conversation-messages">
                        {conversationMessages.map((message, index) => (
                          <li className={`conversation-message ${message.role}`} key={message.id}>
                            <div className="conversation-message-heading">
                              <strong>{message.role === "user" ? "You" : "CompanyBrain"}</strong>
                              <time dateTime={message.created_at}>{formatDate(message.created_at)}</time>
                            </div>
                            {message.role === "assistant" ? (
                              <div className="conversation-answer">
                                {renderAnswerContent(message.content, message.id, message.citations)}
                              </div>
                            ) : (
                              <p>{message.content}</p>
                            )}
                            {message.citations.length > 0 ? (
                              <section className="document-citations" aria-label="Answer sources">
                                <h5>Sources</h5>
                                {message.citations.map((citation) => (
                                  <details
                                    className="document-citation"
                                    id={`citation-${message.id}-${citation.source_id}`}
                                    key={`${citation.source_id}-${citation.version_id}-${citation.chunk_index}`}
                                  >
                                    <summary>
                                      <span className="citation-source-id">{citation.source_id}</span>
                                      <span className="document-citation-copy">
                                        <strong>{citation.title}</strong>
                                        <span>
                                          Version {citation.version_number} · {citation.file_name}
                                          {formatCitationLocation(citation.location)
                                            ? ` · ${formatCitationLocation(citation.location)}`
                                            : ""}
                                        </span>
                                      </span>
                                    </summary>
                                    <p>{citation.excerpt}</p>
                                  </details>
                                ))}
                              </section>
                            ) : null}
                            {message.role === "assistant" ? (
                              <div className="conversation-actions" aria-label="Answer actions">
                                <button
                                  onClick={() => void copyAnswer(message.content)}
                                  type="button"
                                >
                                  Copy
                                </button>
                                <button
                                  aria-pressed={feedbackByMessage.get(message.id) === "helpful"}
                                  disabled={feedbackSavingMessageId === message.id}
                                  onClick={() => void saveMessageFeedback(message.id, "helpful")}
                                  type="button"
                                >
                                  Helpful
                                </button>
                                <button
                                  aria-pressed={feedbackByMessage.get(message.id) === "not_helpful"}
                                  disabled={feedbackSavingMessageId === message.id}
                                  onClick={() => void saveMessageFeedback(message.id, "not_helpful")}
                                  type="button"
                                >
                                  Not helpful
                                </button>
                                {conversationMessages[index - 1]?.role === "user" ? (
                                  <button
                                    disabled={isAsking}
                                    onClick={() => {
                                      const precedingMessage = conversationMessages[index - 1];
                                      if (precedingMessage?.role === "user") {
                                        regenerateAnswer(precedingMessage);
                                      }
                                    }}
                                    type="button"
                                  >
                                    Regenerate
                                  </button>
                                ) : null}
                              </div>
                            ) : null}
                          </li>
                        ))}
                      </ol>
                    )}
                  </section>
                ) : conversationsLoading ? (
                  <p className="document-empty" role="status">Loading your chats…</p>
                ) : (
                  <p className="document-empty">Your saved conversations will appear here.</p>
                )}

                {askError ? <AskErrorNotice message={askError} /> : null}
                {askStatus ? <p className="document-message success" role="status">{askStatus}</p> : null}
                {followUpSuggestions.length > 0 ? (
                  <div className="prompt-suggestions" aria-label="Grounded follow-up questions">
                    <span>Explore this answer</span>
                    {followUpSuggestions.map((suggestion) => (
                      <button key={suggestion} onClick={() => setQuestion(suggestion)} type="button">
                        {suggestion}
                      </button>
                    ))}
                  </div>
                ) : null}

                <form
                  className="document-ask-form chat-follow-up-form"
                  onSubmit={askDocuments}
                  ref={chatFormRef}
                >
                  <label className="visually-hidden" htmlFor="document-question">Ask a follow-up question</label>
                  <textarea
                    id="document-question"
                    maxLength={2000}
                    onChange={(event) => setQuestion(event.currentTarget.value)}
                    placeholder={selectedConversationId ? "Ask a follow-up…" : "Ask a question to start a conversation…"}
                    required
                    rows={2}
                    value={question}
                  />
                  <div className="ask-composer-footer">
                    <span className="ask-data-note">
                      <WorkspaceIcon name="shield" size={15} />
                      <span>Answers include links back to their sources.</span>
                    </span>
                    {isAsking ? (
                      <button
                        className="secondary-button"
                        onClick={() => askAbortControllerRef.current?.abort()}
                        type="button"
                      >
                        Stop
                      </button>
                    ) : (
                      <button
                        className="primary-button document-ask-button"
                        disabled={!question.trim()}
                        type="submit"
                      >
                        <span>Ask</span>
                        <WorkspaceIcon name="arrow-up" size={16} />
                      </button>
                    )}
                  </div>
                </form>
                {isAsking && streamingAnswer ? (
                  <div className="conversation-answer streaming-answer" aria-live="polite">
                    <p>{streamingAnswer}</p>
                  </div>
                ) : null}
              </section>
            ) : null}

            {view === "documents" ? (
              <section
                aria-labelledby="document-library-title"
                className="library-section library-standalone"
                id="organization-library"
              >
              <header className="library-section-heading">
                <div>
                  <p className="section-eyebrow">SOURCE MATERIAL</p>
                  <h2 id="document-library-title">Organization library</h2>
                  <p>Private files, ready to explore and grounded in their original sources.</p>
                </div>
                <span className="library-count">
                  {documents.length} {documents.length === 1 ? "document" : "documents"}
                </span>
              </header>

              {canManageDocuments ? (
                <form className="document-upload-form" onSubmit={handleNewDocumentSubmit}>
                  <div className="upload-heading">
                    <span className="upload-icon"><WorkspaceIcon name="file" size={18} /></span>
                    <div>
                      <h3>Add to your knowledge base</h3>
                      <p>Upload a new document to make it searchable for your organization.</p>
                    </div>
                  </div>
                  <div className="document-form-fields">
                    <label>
                      Document title
                      <input
                        autoComplete="off"
                        maxLength={200}
                        onChange={(event) => setTitle(event.currentTarget.value)}
                        required
                        value={title}
                      />
                    </label>
                    <label>
                      Description <span className="optional-field">(optional)</span>
                      <textarea
                        maxLength={2000}
                        onChange={(event) => setDescription(event.currentTarget.value)}
                        rows={2}
                        value={description}
                      />
                    </label>
                    <label className="document-file-picker">
                      <span>{selectedFile ? selectedFile.name : "Choose a document file"}</span>
                      <input
                        accept={ACCEPTED_FILE_TYPES}
                        aria-label="Choose a document file"
                        aria-describedby="document-file-constraints"
                        onChange={handleFileChange}
                        ref={fileInputRef}
                        type="file"
                      />
                    </label>
                  </div>
                  <div className="upload-footer">
                    <p className="document-upload-note" id="document-file-constraints">
                      PDF, DOCX, XLSX, PPTX, CSV, Markdown or text; up to 50 MB.
                    </p>
                    <button
                      className="primary-button document-upload-button"
                      disabled={isUploading || !selectedFile || !title.trim()}
                      type="submit"
                    >
                      {isUploading ? "Uploading…" : "Upload document"}
                    </button>
                  </div>
                </form>
              ) : null}

              <div className="document-list-heading">
                <h3>All documents</h3>
                <span>{documents.length} total</span>
              </div>
              {documents.length === 0 ? (
                <p className="document-empty">
                  No documents are available in {selectedOrganization?.name ?? "this organization"}.
                </p>
              ) : (
                <ul className="document-list">
                  {orderedDocuments.map((document) => {
                    const documentVersions = versionsByDocument.get(document.id) ?? [];
                    const latestVersion = documentVersions[0];

                    return (
                      <li className="document-row" key={document.id}>
                        <article>
                          <div className="document-row-main">
                            <div className="document-row-copy">
                              <h4>{document.title}</h4>
                              {document.description ? <p>{document.description}</p> : null}
                              {latestVersion ? (
                                <>
                                  <p className="document-version-summary">
                                    Version {latestVersion.version_number} · {latestVersion.file_name} ·{" "}
                                    {formatFileSize(latestVersion.byte_size)} ·{" "}
                                    {formatDate(latestVersion.created_at)}
                                  </p>
                                  {!document.deletion_started_at ? (
                                    <p className="document-index-status">
                                      {getProcessingLabel(latestVersion.processing_status)}
                                      {latestVersion.processing_error
                                        ? `: ${latestVersion.processing_error}`
                                        : ""}
                                    </p>
                                  ) : null}
                                </>
                              ) : (
                                <p className="document-version-summary">No uploaded versions</p>
                              )}
                              {document.deletion_started_at ? (
                                <p className="document-deletion-notice" role="status">
                                  Removal is incomplete. This document is already excluded from AI search.
                                </p>
                              ) : null}
                            </div>
                            <div className="document-row-actions">
                              {!document.deletion_started_at && latestVersion ? (
                                <>
                                  {isPreviewable(latestVersion) ? (
                                    <button
                                      className="secondary-button"
                                      onClick={() => void previewVersion(latestVersion)}
                                      type="button"
                                    >
                                      Preview
                                    </button>
                                  ) : null}
                                  <button
                                    className="secondary-button"
                                    onClick={() => void downloadVersion(latestVersion)}
                                    type="button"
                                  >
                                    Download
                                  </button>
                                  {canManageDocuments ? (
                                    (() => {
                                      const activeJob = activeJobsByVersion.get(latestVersion.id);
                                      return (
                                        <button
                                          className="secondary-button"
                                          disabled={processingVersionId === latestVersion.id
                                            || Boolean(activeJob)}
                                          onClick={() => void processVersion(latestVersion)}
                                          type="button"
                                        >
                                          {processingVersionId === latestVersion.id
                                            ? "Queueing…"
                                            : activeJob?.status === "queued"
                                              ? "Queued"
                                              : activeJob?.status === "processing"
                                                ? "Indexing…"
                                                : latestVersion.processing_status === "ready"
                                                  ? "Reindex"
                                                  : latestVersion.processing_status === "failed"
                                                    ? "Retry indexing"
                                                    : "Index"}
                                        </button>
                                      );
                                    })()
                                  ) : null}
                                </>
                              ) : null}
                              {canManageDocuments && !document.deletion_started_at ? (
                                <label className="secondary-button document-version-picker">
                                  <span>{isUploading ? "Uploading…" : "Add version"}</span>
                                  <input
                                    accept={ACCEPTED_FILE_TYPES}
                                    aria-label={`Add a version of ${document.title}`}
                                    aria-describedby="document-file-constraints"
                                    disabled={isUploading}
                                    onChange={(event) => handleVersionFileChange(event, document)}
                                    type="file"
                                  />
                                </label>
                              ) : null}
                              {canManageDocuments ? (
                                <button
                                  className="danger-button"
                                  disabled={isUploading || deletingDocumentId === document.id}
                                  onClick={() => setDeletionTarget(document)}
                                  type="button"
                                >
                                  {deletingDocumentId === document.id
                                    ? "Removing…"
                                    : document.deletion_started_at
                                      ? "Retry removal"
                                      : "Delete document"}
                                </button>
                              ) : null}
                            </div>
                          </div>

                          {!document.deletion_started_at && documentVersions.length > 1 ? (
                            <details className="document-version-history">
                              <summary>Version history ({documentVersions.length})</summary>
                              <ul>
                                {documentVersions.map((version) => (
                                  <li key={version.id}>
                                    <span>
                                      Version {version.version_number} · {version.file_name} ·{" "}
                                      {formatFileSize(version.byte_size)} · {formatDate(version.created_at)}
                                      <span className="document-index-status">
                                        {getActiveJobLabel(activeJobsByVersion.get(version.id))
                                          ?? getProcessingLabel(version.processing_status)}
                                        {version.processing_error ? `: ${version.processing_error}` : ""}
                                      </span>
                                    </span>
                                    <span className="document-version-actions">
                                      {canManageDocuments ? (
                                        (() => {
                                          const activeJob = activeJobsByVersion.get(version.id);
                                          return (
                                            <button
                                              className="text-button"
                                              disabled={processingVersionId === version.id
                                                || Boolean(activeJob)}
                                              onClick={() => void processVersion(version)}
                                              type="button"
                                            >
                                              {processingVersionId === version.id
                                                ? "Queueing…"
                                                : activeJob?.status === "queued"
                                                  ? "Queued"
                                                  : activeJob?.status === "processing"
                                                    ? "Indexing…"
                                                    : version.processing_status === "ready"
                                                      ? "Reindex"
                                                      : version.processing_status === "failed"
                                                        ? "Retry indexing"
                                                        : "Index"}
                                            </button>
                                          );
                                        })()
                                      ) : null}
                                      {isPreviewable(version) ? (
                                        <button
                                          className="text-button"
                                          onClick={() => void previewVersion(version)}
                                          type="button"
                                        >
                                          Preview
                                        </button>
                                      ) : null}
                                      <button
                                        className="text-button"
                                        onClick={() => void downloadVersion(version)}
                                        type="button"
                                      >
                                        Download
                                      </button>
                                    </span>
                                  </li>
                                ))}
                              </ul>
                            </details>
                          ) : null}
                        </article>
                      </li>
                    );
                  })}
                </ul>
              )}
              </section>
            ) : null}
          </>
        )}

        <dialog
          aria-labelledby="document-preview-title"
          className="document-preview-dialog"
          onCancel={(event) => {
            event.preventDefault();
            setPreview(null);
          }}
          onClose={() => setPreview(null)}
          ref={previewDialogRef}
        >
          {preview ? (
            <>
              <header className="document-preview-heading">
                <div>
                  <h2 id="document-preview-title">{preview.version.file_name}</h2>
                  <p>Secure preview link expires after one minute.</p>
                </div>
                <button
                  aria-label="Close document preview"
                  className="secondary-button"
                  onClick={() => setPreview(null)}
                  type="button"
                >
                  Close
                </button>
              </header>
              <iframe
                referrerPolicy="no-referrer"
                src={preview.url}
                title={`Preview of ${preview.version.file_name}`}
              />
            </>
          ) : null}
        </dialog>

        <dialog
          aria-labelledby="document-delete-title"
          aria-describedby="document-delete-description"
          className="document-delete-dialog"
          onCancel={(event) => {
            event.preventDefault();
            setDeletionTarget(null);
          }}
          onClose={() => setDeletionTarget(null)}
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              setDeletionTarget(null);
            }
          }}
          ref={deletionDialogRef}
        >
          {deletionTarget ? (
            <section className="document-delete-content">
              <h2 id="document-delete-title">Delete this document?</h2>
              <p className="document-delete-name">{deletionTarget.title}</p>
              <p id="document-delete-description">
                This permanently removes every stored version, indexed chunk, processing job,
                and conversation that cites this document. This action cannot be undone.
              </p>
              <div className="document-delete-actions">
                <button
                  className="secondary-button"
                  onClick={() => setDeletionTarget(null)}
                  type="button"
                >
                  Cancel
                </button>
                <button
                  className="danger-button"
                  onClick={() => {
                    const document = deletionTarget;
                    setDeletionTarget(null);
                    void deleteDocument(document);
                  }}
                  type="button"
                >
                  Delete permanently
                </button>
              </div>
            </section>
          ) : null}
        </dialog>
      </div>
    </WorkspaceLayout>
  );
}
