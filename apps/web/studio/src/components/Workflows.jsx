import React from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Box, GitBranch } from "lucide-react";
import Factory from "./Factory.jsx";
import Reveal from "./Reveal.jsx";

export const workflows = [
  {
    page: "evolve",
    kind: "evolve",
    title: "Modernize code",
    icon: GitBranch,
    context: "Existing codebase",
    action: "Plan a change",
    text: "Scope an improvement, inspect your repository locally and review a patch with its checks.",
  },
  {
    page: "new",
    kind: "start-new",
    title: "Build from scratch",
    icon: Box,
    context: "New application",
    action: "Start a project",
    text: "Describe the app you need, export a brief and generate a starter repository with the local engine.",
  },
];

export function WorkflowActions() {
  return (
    <div className="launch-actions hero-rise hero-rise-4">
      {workflows.map(({ icon: Icon, page, title }) => (
        <Link key={page} to={"/workspace/" + page}>
          <Icon size={18} />
          {title}
          <ArrowRight size={16} />
        </Link>
      ))}
    </div>
  );
}

export function WorkflowCards({ workspace = false }) {
  return (
    <section
      aria-label="Factory workflows"
      className={
        workspace ? "streams workspace-streams" : "streams section-container"
      }
    >
      {workflows.map(
        ({ page, icon: Icon, title, text, context, action }, i) => (
          <Reveal key={page} delay={i * 80}>
            <Link to={"/workspace/" + page}>
              <span>
                <Icon size={18} />0{i + 1} / {context}
              </span>
              <Factory kind={page} />
              <h2>{title}</h2>
              <p>{text}</p>
              <b>
                {action}
                <ArrowRight size={17} />
              </b>
            </Link>
          </Reveal>
        ),
      )}
    </section>
  );
}
