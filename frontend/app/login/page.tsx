"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

import { createClient } from "../../lib/supabase/client";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMessage("");
    setIsSubmitting(true);

    try {
      const supabase = createClient();
      const { error } = await supabase.auth.signInWithPassword({ email, password });

      if (error) {
        setErrorMessage(error.message);
        return;
      }

      router.replace("/workspace");
      router.refresh();
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "Sign-in could not be completed.",
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-story">
        <a className="wordmark" aria-label="CompanyBrain" href="/login">
          <span className="brand-symbol" aria-hidden="true">CB</span>
          <span>CompanyBrain</span>
        </a>
        <div className="auth-story-copy">
          <p className="section-eyebrow">KNOWLEDGE, WITH CONTEXT</p>
          <h1>Make your team’s knowledge work together.</h1>
          <p>
            One thoughtful place to find answers across the documents your organization trusts.
          </p>
        </div>
        <div className="auth-story-note">
          <span aria-hidden="true">01</span>
          <p>Useful answers, connected to the sources behind them.</p>
        </div>
        <p className="auth-story-footer">PRIVATE BY DESIGN · BUILT FOR YOUR ORGANIZATION</p>
      </section>

      <section className="auth-panel" aria-labelledby="login-title">
        <div className="auth-panel-header">
          <span>SECURE WORKSPACE</span>
          <span className="auth-panel-indicator"><i /> Supabase Auth</span>
        </div>
        <div className="auth-content">
          <div className="auth-copy">
            <p className="section-eyebrow">WELCOME BACK</p>
            <h2 id="login-title">Sign in to continue</h2>
            <p>Use your organization account to open your knowledge workspace.</p>
          </div>

          <form className="auth-form" onSubmit={handleSubmit}>
            <label htmlFor="email">Work email</label>
            <input
              id="email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />

            <label htmlFor="password">Password</label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />

            {errorMessage ? (
              <p className="form-error" role="alert">{errorMessage}</p>
            ) : null}

            <button className="primary-button" type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Signing in…" : "Sign in"}
            </button>
          </form>

          <p className="auth-note">
            Accounts are created or invited by your organization administrator.
          </p>
        </div>
        <footer className="auth-panel-footer">
          <span>CompanyBrain</span>
          <span>Organization knowledge, made useful.</span>
        </footer>
      </section>
    </main>
  );
}
