import React, { useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { ArrowUpRight, ChevronRight, Menu, X } from "lucide-react";
import Brand from "./Brand.jsx";
import { Button } from "./ui/button";

export const workspacePaths = {
  overview: "/workspace",
  new: "/workspace/new",
  evolve: "/workspace/evolve",
  workspace: "/workspace/settings",
  projects: "/workspace/projects",
  chats: "/workspace/chats",
  activity: "/workspace/activity",
};
export const links = [
  ["/", "Home"],
  ["/what-we-do", "How it works"],
  ["/about", "About"],
  ["/pricing", "Pricing"],
];

export default function SiteHeader({ user, onSignOut, workspaceMenu, restoring }) {
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const trigger = useRef(null);
  const menu = useRef(null);
  useEffect(() => {
    if (!open) return;
    function close(event) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
      if (
        event.type === "pointerdown" &&
        !menu.current?.contains(event.target) &&
        !trigger.current?.contains(event.target)
      )
        setOpen(false);
    }
    document.addEventListener("keydown", close);
    document.addEventListener("pointerdown", close);
    return () => {
      document.removeEventListener("keydown", close);
      document.removeEventListener("pointerdown", close);
    };
  }, [open]);
  const inWorkspace = Object.values(workspacePaths).includes(
    location.pathname.replace(/\/$/, ""),
  );
  return (
    <>
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      <header className="site-header">
        <div className="site-header-inner">
          <Link className="site-brand" to="/" aria-label="Oryveta Home">
            <Brand />
          </Link>
          <nav className="site-links" aria-label="Primary navigation">
            {links.map(([to, label]) => (
              <NavLink key={to} to={to} end={to === "/"}>
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="site-account">
            {user && (
              <Button variant="ghost" size="sm" onClick={onSignOut}>
                Sign out
              </Button>
            )}
            {restoring && !user && !inWorkspace && location.pathname !== "/sign-in" && (
              <span className="account-pending" role="status" aria-label="Checking session" />
            )}
            {(!restoring || user) && !inWorkspace && location.pathname !== "/sign-in" && (
              <Link
                className="enter-studio"
                to={user ? "/workspace" : "/sign-in"}
              >
                {user ? "Workspace" : "Sign in"} <ArrowUpRight size={16} />
              </Link>
            )}
            {inWorkspace && (
              <Button
                variant="ghost"
                size="icon"
                className="mobile-menu-trigger"
                aria-label="Open workspace menu"
                aria-haspopup="dialog"
                onClick={() => workspaceMenu.current?.showModal()}
              >
                <Menu size={20} />
              </Button>
            )}
            <Button
              ref={trigger}
              className={
                inWorkspace
                  ? "site-menu-trigger outside-studio"
                  : "site-menu-trigger"
              }
              variant="ghost"
              size="icon"
              aria-label={open ? "Close navigation" : "Open navigation"}
              aria-expanded={open}
              aria-controls="site-mobile-menu"
              onClick={() => setOpen((value) => !value)}
            >
              {open ? <X size={20} /> : <Menu size={20} />}
            </Button>
          </div>
        </div>
        {open && (
          <nav
            ref={menu}
            id="site-mobile-menu"
            className="site-mobile-menu"
            aria-label="Mobile primary navigation"
          >
            {links.map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
                onClick={() => setOpen(false)}
              >
                {label}
                <ChevronRight size={15} aria-hidden="true" />
              </NavLink>
            ))}
          </nav>
        )}
        <div className="reading-progress" aria-hidden="true" />
      </header>
    </>
  );
}
