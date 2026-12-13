import RoutePresentation from "./components/RoutePresentation.jsx";
import React, { lazy, Suspense, useEffect, useState } from "react";
import {
  BrowserRouter,
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { workspaceDestination, takeDestination } from "./lib/signInDestination";
import SiteHeader, { workspacePaths } from "@/components/SiteHeader.jsx";
import { WorkspaceState } from "@/lib/WorkspaceState.jsx";
import { describeSupabaseTarget } from "@/lib/publicConfig.js";
import { useLocalEngine } from "@/lib/localEngine";
import Footer from "./components/SiteFooter.jsx";
import { Home, About, WhatWeDo, NotFound } from "./pages/PublicPages.jsx";
import Pricing from "./pages/Pricing.jsx";

const Workspace = lazy(() => import("./pages/Workspace.jsx"));
const SignIn = lazy(() => import("./pages/SignIn.jsx"));
const selfHosted = import.meta.env.BASE_URL === "/studio/";
const hostedAuth =
  !selfHosted &&
  describeSupabaseTarget({
    VITE_SUPABASE_URL: import.meta.env.VITE_SUPABASE_URL,
    VITE_SUPABASE_PUBLISHABLE_KEY: import.meta.env
      .VITE_SUPABASE_PUBLISHABLE_KEY,
  }).state === "configured";

export default function App() {
  return (
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <Application />
    </BrowserRouter>
  );
}
function Application() {
  const workspaceMenu = React.useRef(null);
  const [leaving, setLeaving] = useState(false);
  const [user, setUser] = useState(null);
  const [checking, setChecking] = useState(hostedAuth);
  const callbackError = React.useRef(
    hostedAuth &&
      (new URLSearchParams(window.location.search).has("error") ||
        new URLSearchParams(window.location.hash.slice(1)).has("error")),
  );
  const callback = React.useRef(
    new URLSearchParams(window.location.search).has("code") ||
      (selfHosted && window.location.search === "?studio-login=1"),
  );
  const [stories, setStories] = useState([]);
  const [toast, setToast] = useState("");
  const engine = useLocalEngine(selfHosted);
  const location = useLocation();
  const navigate = useNavigate();
  const inWorkspace = location.pathname.startsWith("/workspace");
  const account = selfHosted ? engine.user : user;
  const restoring = selfHosted ? engine.status === "checking" : checking;
  const requested = workspaceDestination(
    new URLSearchParams(location.search).get("next"),
  );
  const next = workspaceDestination(
    location.pathname.replace(/\/$/, "") + location.search,
  );
  const signInPath = leaving
    ? "/"
    : "/sign-in?next=" + encodeURIComponent(next);
  useEffect(() => {
    if (
      restoring ||
      location.pathname !== "/" ||
      (!callback.current && !callbackError.current)
    )
      return;
    const failed = callbackError.current || !account;
    callback.current = false;
    callbackError.current = false;
    const destination = takeDestination();
    if (failed) {
      setToast(
        "Sign-in did not finish. Try again in the same browser where you started.",
      );
      navigate("/sign-in?next=" + encodeURIComponent(destination), {
        replace: true,
      });
    } else {
      navigate(destination, { replace: true });
    }
  }, [account, restoring, location.pathname, navigate]);
  useEffect(() => {
    if (!account || !inWorkspace || stories.length) return;
    const controller = new AbortController();
    fetch(`${import.meta.env.BASE_URL}demo-stories.json`, {
      signal: controller.signal,
    })
      .then((response) =>
        response.ok
          ? response.json()
          : Promise.reject(new Error("Story manifest unavailable")),
      )
      .then((value) => {
        if (!controller.signal.aborted && Array.isArray(value))
          setStories(value);
      })
      .catch((error) => {
        if (error.name !== "AbortError") setStories([]);
      });
    return () => controller.abort();
  }, [account, inWorkspace, stories.length]);
  useEffect(() => {
    if (!hostedAuth) return;
    let live = true,
      revision = 0,
      timer,
      subscription,
      identity;
    async function verify() {
      const request = ++revision;
      try {
        const value = await identity.verifiedUser();
        if (live && request === revision) setUser(value);
      } catch {
        if (live && request === revision) {
          setUser(null);
          setToast(
            "We couldn't complete sign-in or restore your session. Request a new link in this browser.",
          );
        }
      } finally {
        if (live && request === revision) setChecking(false);
      }
    }
    async function connectIdentity() {
      identity = await import("./lib/identity");
      if (!live) return;
      verify();
      const { data } = identity
        .client()
        .auth.onAuthStateChange((event, session) => {
          if (!live) return;
          clearTimeout(timer);
          if (session) {
            revision++;
            setUser((current) =>
              current?.id === session.user.id ? current : null,
            );
            if (event === "SIGNED_IN") setChecking(true);
            timer = setTimeout(verify, 0);
          } else if (event === "SIGNED_OUT") {
            revision++;
            setUser(null);
            setChecking(false);
          }
        });
      subscription = data.subscription;
    }
    connectIdentity().catch(() => {
      if (!live) return;
      setChecking(false);
      setToast("Sign-in could not load. Refresh the page to reconnect.");
    });
    return () => {
      live = false;
      revision++;
      clearTimeout(timer);
      subscription?.unsubscribe();
    };
  }, []);
  useEffect(() => {
    if (leaving && !account && !inWorkspace) setLeaving(false);
  }, [leaving, inWorkspace, account]);
  async function signOut() {
    setLeaving(true);
    try {
      if (selfHosted) await engine.signOut();
      else {
        const { client } = await import("./lib/identity");
        const { error } = await client().auth.signOut();
        if (error) throw error;
        setUser(null);
      }
      navigate("/", { replace: true });
    } catch (error) {
      setLeaving(false);
      setToast(error.message);
    }
  }
  const owner = selfHosted
    ? `local:${engine.ownerRevision}`
    : user?.id || "guest";
  const workspace = (
    <Workspace
      mobileNav={workspaceMenu}
      user={user}
      preview={false}
      onExit={() => navigate("/sign-in")}
      stories={stories}
      selfHosted={selfHosted}
      engine={engine}
    />
  );
  return (
    <>
      <SiteHeader
        key={location.pathname}
        user={account}
        restoring={restoring}
        workspaceMenu={workspaceMenu}
        onSignOut={signOut}
      />
      <WorkspaceState key={owner}>
        <Suspense
          fallback={
            <main
              id="main-content"
              tabIndex={-1}
              className="route-loading"
              role="status"
            >
              Opening page…
            </main>
          }
        >
          <Routes>
            <Route path="/" element={<Home signedIn={!!account} />} />
            <Route path="/about" element={<About />} />
            <Route
              path="/what-we-do"
              element={<WhatWeDo signedIn={!!account} />}
            />
            <Route path="/pricing" element={<Pricing signedIn={!!account} />} />
            <Route
              path="/sign-in"
              element={
                restoring ? (
                  <main className="route-loading" role="status">
                    Checking your session...
                  </main>
                ) : account ? (
                  <Navigate to={requested} replace />
                ) : (
                  <SignIn
                    destination={requested}
                    authConfigured={hostedAuth}
                    engine={selfHosted ? engine : null}
                  />
                )
              }
            />
            {Object.values(workspacePaths).map((path) => (
              <Route
                key={path}
                path={path}
                element={
                  restoring ? (
                    <main
                      id="main-content"
                      tabIndex={-1}
                      className="route-loading"
                      role="status"
                    >
                      Restoring your session…
                    </main>
                  ) : account ? (
                    workspace
                  ) : (
                    <Navigate to={signInPath} replace />
                  )
                }
              />
            ))}
            <Route path="*" element={<NotFound signedIn={!!account} />} />
          </Routes>
          <RoutePresentation checking={restoring} />
        </Suspense>
      </WorkspaceState>
      {!inWorkspace && <Footer signedIn={!!account} />}
      {toast && (
        <div role="alert" className="toast">
          {toast}
          <button
            onClick={() => setToast("")}
            aria-label="Dismiss notification"
          >
            Dismiss
          </button>
        </div>
      )}
    </>
  );
}
