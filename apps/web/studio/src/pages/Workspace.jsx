import { workflows, WorkflowCards } from "@/components/Workflows.jsx";
import React, { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  FolderGit2,
  HardDrive,
  Layers3,
  LayoutDashboard,
  MessageSquareText,
  Plus,
  ShieldCheck,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { links, workspacePaths } from "@/components/SiteHeader.jsx";
import {
  listWorkspaces,
  createWorkspace,
  updateWorkspace,
} from "@/lib/identity";
import { describeExecution } from "@/lib/publicConfig.js";
import { useWorkspaceState } from "@/lib/WorkspaceState.jsx";
import Journey, { emptyDraft } from "./Journey.jsx";
import PrivateChats from "./PrivateChats.jsx";
import Projects from "./Projects.jsx";
import "../workspace.css";

const primaryNavigation = [
  ["overview", LayoutDashboard, "Overview"],
  ...workflows.map(({ page, icon, title }) => [page, icon, title]),
];
const secondaryNavigation = [
  ["workspace", Layers3, "Settings"],
  ["projects", FolderGit2, "Projects"],
  ["chats", MessageSquareText, "Private chats"],
  ["activity", Activity, "Activity"],
];
/* Static member reads, so the bundler substitutes the values its build gate
   accepted. The hosted activity copy describes what this build can actually
   record; the self-hosted local engine keeps its own timeline either way. */
const cloudExecution = describeExecution({
  VITE_SUPABASE_URL: import.meta.env.VITE_SUPABASE_URL,
  VITE_SUPABASE_PUBLISHABLE_KEY: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
  VITE_ORYVETA_STAGE: import.meta.env.VITE_ORYVETA_STAGE,
  VITE_ORYVETA_EXECUTION_ENABLED: import.meta.env
    .VITE_ORYVETA_EXECUTION_ENABLED,
});

export default function Workspace({
  mobileNav,
  user,
  preview,
  onExit,
  stories,
  selfHosted = false,
  engine,
}) {
  const location = useLocation();
  const routerNavigate = useNavigate();
  const page = Object.keys(workspacePaths).find(
    (key) => workspacePaths[key] === location.pathname.replace(/\/+$/, ""),
  );
  const {
    spaces,
    setSpaces,
    selected,
    setSelected,
    drafts,
    setDrafts,
    settings,
    setSettings,
  } = useWorkspaceState();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  /* The workspace list, the selection and the settings drafts live in the
     provider above this route, so they outlive this page instance. One
     generation orders the read this page starts on mount against every read
     that follows a mutation, and `mounted` keeps an instance that has been left
     from writing to shared state a newer instance now owns. */
  const listRequest = useRef(0);
  const mounted = useRef(false);
  const active =
    selected === ""
      ? null
      : spaces.find((space) => space.id === selected) || spaces[0] || null;
  const settingsKey = active?.id || "new";
  const settingsDraft = settings[settingsKey] || {};
  const name = settingsDraft.name ?? active?.name ?? "";
  const slug = settingsDraft.slug ?? active?.slug ?? "";
  const description = settingsDraft.description ?? active?.description ?? "";
  function editSetting(field, value) {
    setSettings((current) => ({
      ...current,
      [settingsKey]: { ...current[settingsKey], [field]: value },
    }));
  }
  const setName = (value) => editSetting("name", value);
  const setSlug = (value) => editSetting("slug", value);
  const setDescription = (value) => editSetting("description", value);
  const kind = page === "new" ? "start-new" : "evolve";
  const draftKey = `${selfHosted ? "local" : active?.id || "guest"}:${kind}`;
  const storedDraft = drafts[draftKey] || emptyDraft();
  const ownsLocalSelection =
    !selfHosted || storedDraft.localOwnerId === engine.user?.id;
  const draft = ownsLocalSelection
    ? storedDraft
    : { ...storedDraft, projectId: null, jobId: null };

  async function refresh() {
    if (preview || selfHosted || !mounted.current) return;
    const request = ++listRequest.current;
    try {
      const values = await listWorkspaces();
      if (request !== listRequest.current || !mounted.current) return;
      setSpaces(values);
      setSelected((id) =>
        /* "" is the deliberate new-workspace selection; no list cancels it. */
        id === "" || values.some((space) => space.id === id)
          ? id
          : values[0]?.id || null,
      );
    } catch (problem) {
      if (request === listRequest.current && mounted.current) throw problem;
    }
  }
  useEffect(() => {
    if (preview || selfHosted) return;
    mounted.current = true;
    refresh().catch((problem) => {
      if (mounted.current) setError(problem.message);
    });
    return () => {
      mounted.current = false;
      listRequest.current++;
    };
  }, [preview, selfHosted]);
  function navigate(id) {
    setError("");
    setSuccess("");
    mobileNav.current?.close();
    routerNavigate(workspacePaths[id]);
  }
  async function save(event) {
    event.preventDefault();
    if (preview || selfHosted) return;
    const submitted = settings[settingsKey];
    setBusy(true);
    setError("");
    setSuccess("");
    try {
      if (active) {
        if (active.created_by !== user.id)
          throw new Error("Only workspace owner may edit these settings");
        await updateWorkspace(active.id, {
          name: name.trim(),
          description: description.trim(),
        });
        if (!mounted.current) return;
        setSuccess("Workspace settings saved");
      } else {
        const created = await createWorkspace(user, {
          name: name.trim(),
          slug: slug.trim().toLowerCase(),
          description: description.trim(),
        });
        if (!mounted.current) return;
        setSelected(created.id);
        setSuccess("Your private workspace is ready");
      }
      /* An acknowledgement consumes only its own draft, never newer input. */
      setSettings((current) => {
        if (current[settingsKey] !== submitted) return current;
        const next = { ...current };
        delete next[settingsKey];
        return next;
      });
      await refresh();
    } catch (error) {
      if (mounted.current) setError(error.message);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }
  function updateDraft(values) {
    const owner =
      selfHosted && ("projectId" in values || "jobId" in values)
        ? { localOwnerId: engine.user?.id }
        : {};
    setDrafts((current) => ({
      ...current,
      [draftKey]: {
        ...(current[draftKey] || emptyDraft()),
        ...values,
        ...owner,
      },
    }));
  }
  function navItems(items) {
    return items.map(([id, Icon, label]) => (
      <Link
        key={id}
        to={workspacePaths[id]}
        className={`workspace-nav-item ${page === id ? "active" : ""}`}
        aria-current={page === id ? "page" : undefined}
        onClick={() => mobileNav.current?.close()}
      >
        <Icon size={17} />
        {label}
      </Link>
    ));
  }
  function sidebar() {
    return (
      <>
        <Link
          className="workspace-sidebar-title"
          to="/workspace"
          onClick={() => mobileNav.current?.close()}
        >
          <span className="rail-mark" aria-hidden="true">
            <Layers3 size={17} />
          </span>
          <span className="rail-id">
            <strong>Workspace</strong>
            <span>
              {selfHosted
                ? engine.user?.display_name || engine.user?.login
                : active?.name || user?.email || "Your account"}
            </span>
          </span>
        </Link>
        <nav aria-label="Workspace navigation">
          <div className="nav-group-label">Factory</div>
          {navItems(primaryNavigation)}
          <div className="nav-group-label">Your space</div>
          {navItems(
            selfHosted
              ? secondaryNavigation.filter(([id]) => id === "activity")
              : secondaryNavigation,
          )}
        </nav>
        <div className="sidebar-base">
          <div className="sidebar-note">
            <ShieldCheck size={18} />
            <strong>
              {selfHosted ? "Local workspace" : "Private by default"}
            </strong>
            <p>
              {selfHosted
                ? "Projects stay on this server. Export your drafts before signing out."
                : "Private chats are shared only with people you invite."}
            </p>
          </div>
          <div className="mobile-public-links">
            {links.slice(1).map(([to, label]) => (
              <Link key={to} className="workspace-nav-item" to={to}>
                {label}
              </Link>
            ))}
          </div>
          <Link className="workspace-nav-item" to="/">
            <ArrowUpRight size={16} />
            Home
          </Link>
        </div>
      </>
    );
  }
  const locked = preview || selfHosted;
  const hasWorkspaceSwitch = !locked && spaces.length > 0;
  const openWork = workflows.flatMap((journey) => {
    const value =
      drafts[`${selfHosted ? "local" : active?.id || "guest"}:${journey.kind}`];
    if (!value || (!value.name && !value.brief && !value.projectId)) return [];
    const hasLocalProject =
      selfHosted && value.localOwnerId === engine.user?.id && value.projectId;
    return [
      { ...journey, draft: value, tab: hasLocalProject ? "local" : "brief" },
    ];
  });
  return (
    <div className="workspace-shell" data-page={page}>
      <aside className="workspace-sidebar" aria-label="Workspace menu">
        {sidebar()}
      </aside>
      <dialog
        className="mobile-workspace-nav"
        ref={mobileNav}
        aria-label="Workspace menu"
      >
        <Button
          size="icon"
          variant="ghost"
          className="mobile-nav-close"
          onClick={() => mobileNav.current.close()}
          aria-label="Close workspace menu"
        >
          <X size={20} />
        </Button>
        {sidebar()}
      </dialog>
      <div className="workspace-content">
        <div
          className={`workspace-controls ${hasWorkspaceSwitch ? "has-workspace-switch" : ""}`}
        >
          {hasWorkspaceSwitch && (
            <select
              className="workspace-switch"
              aria-label="Active workspace"
              value={active?.id || ""}
              onChange={(event) => setSelected(event.target.value)}
            >
              {spaces.map((space) => (
                <option key={space.id} value={space.id}>
                  {space.name}
                </option>
              ))}
            </select>
          )}
        </div>
        <main className="workspace-main" id="main-content" tabIndex={-1}>
          {error && (
            <p role="alert" className="alert-error">
              {error}
            </p>
          )}
          {success && (
            <p role="status" className="alert-success">
              {success}
            </p>
          )}
          {page === "overview" && (
            <>
              <div className="page-heading">
                <div className="section-label">
                  {active?.name || "Workspace"}
                </div>
                <h1>
                  {openWork.length
                    ? "Continue your work."
                    : "What will you work on?"}
                </h1>
                <p>
                  {openWork.length
                    ? "Reopen a planning draft or your selected local project."
                    : "Choose a workflow to create a brief. Export a copy to keep it."}
                </p>
              </div>
              {openWork.length > 0 && (
                <section className="open-work" aria-label="Continue your work">
                  <div className="section-label">Open in this workspace</div>
                  {openWork.map((work) => (
                    <div className="open-work-row" key={work.kind}>
                      <div className="open-work-icon">
                        <Layers3 size={20} />
                      </div>
                      <div className="open-work-copy">
                        <span>
                          {work.title} ·{" "}
                          {work.tab === "local"
                            ? "Local snapshot selected"
                            : "Planning draft"}
                        </span>
                        <h2>{work.draft.name || "Untitled brief"}</h2>
                        {work.draft.brief && <p>{work.draft.brief}</p>}
                      </div>
                      <Link
                        className="row-link"
                        to={`${workspacePaths[work.page]}?tab=${work.tab}`}
                      >
                        Continue <ArrowRight size={16} />
                      </Link>
                    </div>
                  ))}
                </section>
              )}
              <WorkflowCards workspace />
              <section className="overview-bottom">
                <div>
                  <span className="section-label">Demo Studio</span>
                  <h2>Write a product walkthrough.</h2>
                  <p>
                    Turn your brief into a sequence of scenes and export the
                    script as JSON.
                  </p>
                </div>
                <div className="demo-links">
                  {workflows.map(({ page, title, icon: Icon }) => (
                    <Link key={page} to={workspacePaths[page] + "?tab=demo"}>
                      <Icon size={17} />
                      {title}
                      <ArrowRight size={16} />
                    </Link>
                  ))}
                </div>
              </section>
            </>
          )}
          {(page === "new" || page === "evolve") && (
            <Journey
              key={draftKey}
              kind={kind}
              stories={stories}
              draft={draft}
              onChange={updateDraft}
              engine={engine}
              selfHosted={selfHosted}
              workspaceId={active?.id || null}
            />
          )}
          {page === "workspace" && (
            <>
              <div className="page-heading">
                <div className="section-label">Organization</div>
                <h1>Workspace settings</h1>
                <p>
                  Manage team membership and workspace details separately from
                  local engine access.
                </p>
              </div>
              {locked ? (
                <div className="surface-panel">
                  <ShieldCheck size={26} />
                  <h2>Workspace setup needs a hosted sign-in.</h2>
                  <p>
                    Manage team membership in the hosted edition. Your local
                    session is separate.
                  </p>
                </div>
              ) : (
                <div className="settings-layout">
                  <div className="choice-column">
                    <div className="section-label">
                      Your workspaces · {spaces.length}
                    </div>
                    {spaces.map((space) => (
                      <button
                        key={space.id}
                        type="button"
                        className={`space-choice ${active?.id === space.id ? "selected" : ""}`}
                        aria-pressed={active?.id === space.id}
                        onClick={() => setSelected(space.id)}
                      >
                        <strong>{space.name}</strong>
                        <span>
                          {space.slug} ·{" "}
                          {space.created_by === user.id ? "Owner" : "Member"}
                        </span>
                      </button>
                    ))}
                    {active && (
                      <Button variant="outline" onClick={() => setSelected("")}>
                        <Plus size={15} />
                        New workspace
                      </Button>
                    )}
                  </div>
                  <form className="surface-panel" onSubmit={save}>
                    <h2>
                      {active ? "Workspace details" : "Your first workspace"}
                    </h2>
                    <p>
                      {active
                        ? "Owners may edit these settings."
                        : "Private by default. Chat sharing uses explicit in-app invitations."}
                    </p>
                    <label className="field-label">
                      Workspace name
                      <Input
                        required
                        minLength={2}
                        maxLength={80}
                        value={name}
                        disabled={
                          busy || (!!active && active.created_by !== user.id)
                        }
                        onChange={(event) => {
                          setName(event.target.value);
                          if (!active)
                            setSlug(
                              event.target.value
                                .toLowerCase()
                                .replace(/[^a-z0-9]+/g, "-")
                                .replace(/^-|-$/g, "")
                                .slice(0, 40),
                            );
                        }}
                      />
                    </label>
                    <label className="field-label">
                      Identifier
                      <Input
                        required
                        pattern="[a-z][a-z0-9-]{2,39}"
                        maxLength={40}
                        value={slug}
                        disabled={busy || !!active}
                        onChange={(event) => setSlug(event.target.value)}
                      />
                    </label>
                    <label className="field-label">
                      What are you building?
                      <Textarea
                        maxLength={500}
                        value={description}
                        disabled={
                          busy || (!!active && active.created_by !== user.id)
                        }
                        onChange={(event) => setDescription(event.target.value)}
                      />
                    </label>
                    {(!active || active.created_by === user.id) && (
                      <Button type="submit" disabled={busy}>
                        {busy
                          ? "Saving…"
                          : active
                            ? "Save settings"
                            : "Create workspace"}
                      </Button>
                    )}
                  </form>
                </div>
              )}
            </>
          )}
          {page === "projects" &&
            (selfHosted ? (
              <>
                <div className="page-heading">
                  <div className="section-label">Separate identities</div>
                  <h1>Projects live in the hosted workspace.</h1>
                  <p>
                    This local engine session has no Supabase identity, so it
                    cannot read hosted projects or accept their invitations.
                  </p>
                </div>
                <div className="surface-panel">
                  <FolderGit2 size={26} />
                  <h2>Hosted projects keep their own membership.</h2>
                  <p>
                    Sign in to the hosted edition to create a project brief and
                    invite people explicitly. Your local cookie and repository
                    snapshots are never forwarded to that account.
                  </p>
                </div>
              </>
            ) : (
              <Projects user={user} preview={preview} onExit={onExit} />
            ))}
          {page === "chats" &&
            (selfHosted ? (
              <>
                <div className="page-heading">
                  <div className="section-label">Separate identities</div>
                  <h1>Private chats live in the hosted workspace.</h1>
                  <p>
                    This local engine session cannot read Supabase conversations
                    or accept their invitations. Local sign-in never grants
                    hosted chat access.
                  </p>
                </div>
                <div className="surface-panel">
                  <MessageSquareText size={26} />
                  <h2>Keep the right conversation private.</h2>
                  <p>
                    Use your hosted Supabase account for private human messages
                    and explicit sharing. Your local cookie and repository
                    snapshots are not forwarded to that account.
                  </p>
                </div>
              </>
            ) : (
              <PrivateChats
                user={user}
                preview={preview}
                workspaceId={active?.id || null}
                onExit={onExit}
              />
            ))}
          {page === "activity" && (
            <>
              <div className="page-heading">
                <div className="section-label">Activity</div>
                <h1>Run history</h1>
                <p>
                  {selfHosted
                    ? "Select a project in Local run to inspect its saved analysis events."
                    : cloudExecution.enabled
                      ? "Open a project's analysis panel to see attempts and events when a repository worker is configured."
                      : `${cloudExecution.reason} Open a project for its brief, access and conversations.`}
                </p>
              </div>
              <div className="surface-panel">
                <HardDrive size={25} />
                <h2>
                  {selfHosted
                    ? "Each analysis keeps its own timeline."
                    : cloudExecution.enabled
                      ? "Cloud analysis needs a running worker."
                      : "Hosted analysis is unavailable."}
                </h2>
                <p>
                  {selfHosted || cloudExecution.enabled
                    ? "The worker records queued, running, completed, failed and canceled analysis attempts. Writing or exporting a brief does not start an agent or execute code."
                    : "Projects, membership and private conversations are unaffected, and the self-hosted local engine is a separate path. Writing or exporting a brief does not start an agent or execute code."}
                </p>
                <Button
                  variant="outline"
                  onClick={() => navigate(selfHosted ? "evolve" : "projects")}
                >
                  {selfHosted ? "Modernize code" : "Open projects"}{" "}
                  <ArrowRight size={15} />
                </Button>
              </div>
              <div className="research-note">
                <strong>Agent learning is planned</strong>
                <p>
                  Internal evaluation tools compare submitted results for human
                  review. They do not automatically improve or deploy an agent.
                </p>
                <a
                  href="https://github.com/suhasaitham22/Oryveta/blob/main/docs/EVALUATION.md"
                  target="_blank"
                  rel="noreferrer"
                >
                  Read the evaluation protocol <ArrowUpRight size={14} />
                </a>
              </div>
            </>
          )}
        </main>
      </div>
    </div>
  );
}
