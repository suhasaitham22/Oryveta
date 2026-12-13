import React, { useEffect, useState } from "react";
import { site_origin as hostedOrigin } from "../../production.json";
import { rememberDestination } from "@/lib/signInDestination";
import { ArrowRight, Github, LockKeyhole, Mail } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { sendEmailLink, signInWithGitHub, authProviders } from "@/lib/identity";

export default SignIn;

function SignIn({ destination, authConfigured, engine }) {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const cloudLogin = new URL("/sign-in", hostedOrigin);
  cloudLogin.searchParams.set("next", destination);
  const offerHosted = !authConfigured && location.origin !== cloudLogin.origin;
  /* Provider availability comes from the project's own auth settings. Until it is
     confirmed, or if it cannot be confirmed, OAuth stays disabled and says why. */
  const [providers, setProviders] = useState({ state: "checking" });
  useEffect(() => {
    if (!authConfigured) return;
    let live = true;
    setProviders({ state: "checking" });
    authProviders()
      .then((external) => {
        if (live) setProviders({ state: "known", external });
      })
      .catch((problem) => {
        if (live)
          setProviders({ state: "unconfirmed", message: problem.message });
      });
    return () => {
      live = false;
    };
  }, [authConfigured, attempt]);
  const githubEnabled =
    providers.state === "known" && providers.external.github === true;
  const emailDisabled =
    providers.state === "known" && providers.external.email === false;
  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setSent(false);
    try {
      rememberDestination(destination);
      await sendEmailLink(email);
      setSent(true);
    } catch (error) {
      setError(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="signin-page section-container"
    >
      <section className="auth-panel">
        <span className="section-label">
          <LockKeyhole size={16} />
          Workspace
        </span>
        <h1>Sign in to Oryveta</h1>
        <p>
          {destination.startsWith("/workspace/new")
            ? "Sign in to start building a new app."
            : destination.startsWith("/workspace/evolve")
              ? "Sign in to modernize your codebase."
              : "Open your workspace to modernize code or build a new app."}
        </p>
        {offerHosted && (
          <div className="local-login">
            <Button asChild className="w-full">
              <a href={cloudLogin.href}>
                Sign in with GitHub or email <ArrowRight size={16} />
              </a>
            </Button>
            <p className="fine-print">
              Opens your account at {cloudLogin.hostname}. Your projects and
              chats stay there.
            </p>
          </div>
        )}
        {engine ? (
          <div className="local-login">
            {engine.config?.github_auth_enabled && (
              <Button asChild>
                <a
                  href="/auth/github?studio=1"
                  onClick={() => rememberDestination(destination)}
                >
                  <Github size={16} />
                  Continue with GitHub
                </a>
              </Button>
            )}
            {engine.config?.local_demo_enabled && (
              <>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    setError("");
                    try {
                      await engine.signIn();
                    } catch (e) {
                      setError(e.message);
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  {busy ? "Signing in..." : "Sign in to local demo"}
                  <ArrowRight size={16} />
                </Button>
                <p className="fine-print">
                  The local demo uses a shared account on this computer.
                </p>
              </>
            )}
            {!engine.config?.local_demo_enabled &&
              !engine.config?.github_auth_enabled && (
                <p role="status">
                  {engine.error ||
                    "No sign-in provider is enabled on this server."}
                </p>
              )}
            {error && (
              <p role="alert" className="alert-error">
                {error}
              </p>
            )}
          </div>
        ) : !authConfigured ? (
          <div className="local-login">
            {import.meta.env.DEV &&
            ["localhost", "127.0.0.1"].includes(location.hostname) ? (
              <Button asChild variant="outline">
                <a
                  href={
                    "http://127.0.0.1:8000/studio/sign-in?next=" +
                    encodeURIComponent(destination)
                  }
                >
                  Continue to local sign-in <ArrowRight size={16} />
                </a>
              </Button>
            ) : offerHosted ? null : (
              <p role="status">
                Account sign-in is unavailable on this installation. Connect an
                authentication provider to enable workspace access.
              </p>
            )}
          </div>
        ) : (
          <>
            <form onSubmit={submit}>
              <label className="field-label" htmlFor="login-email">
                Your work email
                <Input
                  id="login-email"
                  type="email"
                  required
                  maxLength={254}
                  autoComplete="email"
                  placeholder="you@company.com"
                  value={email}
                  onChange={(event) => {
                    setEmail(event.target.value);
                    setError("");
                    setSent(false);
                  }}
                />
              </label>
              <Button
                type="submit"
                className="w-full"
                disabled={busy || emailDisabled}
              >
                <Mail size={16} />
                {busy ? "Requesting secure link…" : "Continue with email"}
                <ArrowRight size={15} />
              </Button>
              {emailDisabled && (
                <p role="status" className="notice">
                  Email sign-in is unavailable. Choose another option below.
                </p>
              )}
              {sent && (
                <p role="status" className="notice">
                  Check your inbox for a one-time link. Open it in this browser
                  to continue.
                </p>
              )}
              {error && (
                <p role="alert" className="alert-error">
                  {error}
                </p>
              )}
            </form>
            {githubEnabled && (
              <Button
                className="w-full mt-3"
                variant="outline"
                disabled={!githubEnabled || busy}
                onClick={async () => {
                  try {
                    setBusy(true);
                    setError("");
                    rememberDestination(destination);
                    await signInWithGitHub();
                  } catch (error) {
                    setError(error.message);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                <Github size={16} />
                Continue with GitHub
              </Button>
            )}
            {providers.state === "checking" && (
              <p role="status" className="fine-print">
                Checking sign-in options...
              </p>
            )}
            {providers.state === "unconfirmed" && (
              <div role="status" className="fine-print">
                GitHub sign-in could not load.{" "}
                <button
                  type="button"
                  className="text-link"
                  onClick={() => setAttempt((n) => n + 1)}
                >
                  Try again
                </button>
              </div>
            )}
            <p className="auth-footnote">
              After sign-in, you will return to your workspace.
            </p>
          </>
        )}
      </section>
    </main>
  );
}
