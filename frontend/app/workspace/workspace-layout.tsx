"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import Image from "next/image";

import { SignOutButton } from "./sign-out-button";
import { WorkspaceIcon } from "./workspace-icon";

type ActiveWorkspacePage = "ask" | "chats" | "documents" | "admin";

interface WorkspaceLayoutProps {
  activePage: ActiveWorkspacePage;
  userEmail: string;
  isOrganizationAdmin: boolean;
  children: ReactNode;
  sidebarContent?: ReactNode;
  onNewConversation?: () => void;
  newConversationDisabled?: boolean;
}

export function WorkspaceLayout({
  activePage,
  userEmail,
  isOrganizationAdmin,
  children,
  sidebarContent,
  onNewConversation,
  newConversationDisabled = false,
}: WorkspaceLayoutProps) {
  const initials = userEmail
    .split("@")[0]
    .split(/[._-]/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("") || "CB";

  return (
    <div className="workspace-frame">
      <aside className="workspace-sidebar" aria-label="Workspace sidebar">
        <Link className="wordmark sidebar-wordmark" href="/workspace">
          <Image
            src="/sidebar_logo.svg"
            alt="CompanyBrain"
            width={360}
            height={60}
            style={{ 
              width: 220, 
              height: 60,
              objectFit: "contain",
            }}
          />
        </Link>

        {onNewConversation ? (
          <button
            className="sidebar-new-chat"
            disabled={newConversationDisabled}
            onClick={onNewConversation}
            type="button"
          >
            <WorkspaceIcon name="plus" size={17} />
            <span>New conversation</span>
          </button>
        ) : (
          <Link className="sidebar-new-chat" href="/workspace">
            <WorkspaceIcon name="plus" size={17} />
            <span>Ask your workspace</span>
            <WorkspaceIcon className="new-chat-arrow" name="arrow-up-right" size={15} />
          </Link>
        )}

        <nav className="sidebar-navigation" aria-label="Main workspace">
          <Link
            aria-current={activePage === "ask" ? "page" : undefined}
            className="sidebar-nav-link"
            href="/workspace"
          >
            <WorkspaceIcon name="message" size={17} />
            <span>Ask documents</span>
          </Link>
          <Link
            aria-current={activePage === "chats" ? "page" : undefined}
            className="sidebar-nav-link"
            href="/workspace/chats"
          >
            <WorkspaceIcon name="history" size={17} />
            <span>My chats</span>
          </Link>
        </nav>

        <div className="workspace-sidebar-scroll">
          {isOrganizationAdmin ? (
            <section className="sidebar-tools-section" aria-labelledby="sidebar-tools-title">
              <p className="sidebar-section-label" id="sidebar-tools-title">WORKSPACE TOOLS</p>
              <nav className="sidebar-secondary-navigation" aria-label="Workspace tools">
                <Link
                  aria-current={activePage === "documents" ? "page" : undefined}
                  className="sidebar-nav-link"
                  href="/workspace/documents"
                >
                  <WorkspaceIcon name="files" size={17} />
                  <span>Document library</span>
                </Link>
                <Link
                  aria-current={activePage === "admin" ? "page" : undefined}
                  className="sidebar-nav-link"
                  href="/workspace/admin"
                >
                  <WorkspaceIcon name="settings" size={17} />
                  <span>Administration</span>
                </Link>
              </nav>
            </section>
          ) : null}

          {sidebarContent ? (
            <div className="workspace-sidebar-content">{sidebarContent}</div>
          ) : (
            <div className="sidebar-admin-note">
              <div className="sidebar-note-icon">
                <WorkspaceIcon name="shield" size={17} />
              </div>
              <p>Access, indexing, and organization activity in one place.</p>
            </div>
          )}
        </div>

        <footer className="sidebar-account">
          <span aria-hidden="true" className="account-avatar">{initials}</span>
          <span className="sidebar-account-copy">
            <strong title={userEmail}>{userEmail}</strong>
            <span>Organization member</span>
          </span>
          <SignOutButton />
        </footer>
      </aside>

      <main className="workspace-main">
        <header className="workspace-topbar">
          <div className="workspace-breadcrumb">
            <span>WORKSPACE</span>
            <span aria-hidden="true">/</span>
            <strong>
              {activePage === "admin"
                ? "Administration"
                : activePage === "documents"
                  ? "Document library"
                  : activePage === "chats"
                    ? "My chats"
                    : "Knowledge assistant"}
            </strong>
          </div>
          <div className="workspace-privacy-badge">
            <WorkspaceIcon name="shield" size={15} />
            <span>Private by design</span>
          </div>
        </header>
        <div className="workspace-main-content">{children}</div>
      </main>
    </div>
  );
}
