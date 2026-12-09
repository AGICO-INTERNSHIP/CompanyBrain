"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { createClient } from "../../lib/supabase/client";

export function SignOutButton() {
  const router = useRouter();
  const [errorMessage, setErrorMessage] = useState("");

  async function signOut() {
    setErrorMessage("");
    try {
      const supabase = createClient();
      const { error } = await supabase.auth.signOut();
      if (error) {
        setErrorMessage(error.message);
        return;
      }
      router.replace("/login");
      router.refresh();
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : "Sign-out could not be completed.",
      );
    }
  }

  return (
    <div className="sign-out-control">
      {errorMessage ? <span className="form-error" role="alert">{errorMessage}</span> : null}
      <button className="secondary-button" type="button" onClick={signOut}>
        Sign out
      </button>
    </div>
  );
}
