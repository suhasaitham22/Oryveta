import React from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  ArrowUpRight,
  Code2,
  Box,
  Github,
  Pause,
  Play,
  GitBranch,
  Terminal,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import ProductScene, { ArtifactDocument } from "@/components/ProductScene.jsx";
import Reveal from "@/components/Reveal.jsx";
import {
  LocalExampleReceipt,
  LocalExampleRecord,
} from "@/components/LocalExample.jsx";
import { PrincipleMark } from "@/components/SiteArt.jsx";
import { productArtifacts } from "@/components/productArtifacts";
import { SOURCE_URL } from "@/lib/plans";

import Factory from "@/components/Factory.jsx";

import { WorkflowCards, WorkflowActions } from "@/components/Workflows.jsx";

const principles = [
  {
    title: "Open and self-hostable.",
    text: "Apache-2.0 source. Read the implementation, run it yourself, and contribute improvements. Third-party licenses remain their own.",
  },
  {
    title: "Private by default.",
    text: "Choose who can join a project and who can read a conversation. Project membership does not automatically share private chats.",
  },
  {
    title: "Results you can inspect.",
    text: "A change arrives as a patch with the checks that ran against it, the model that produced it and the hashes of what it read. Each result says what it does not prove.",
  },
];

export function Home({ signedIn }) {
  const [paused, setPaused] = React.useState(false);
  const production = React.useRef(null);
  React.useEffect(() => {
    if (!window.IntersectionObserver) return;
    const observer = new IntersectionObserver(([entry]) => {
      entry.target.toggleAttribute("data-away", !entry.isIntersecting);
    });
    observer.observe(production.current);
    return () => observer.disconnect();
  }, []);
  return (
    <main className="foundry" id="main-content" tabIndex={-1}>
      <section className="launch">
        <div className="launch-copy">
          <a className="source-label hero-rise" href={SOURCE_URL}>
            <Github size={15} /> Open source on GitHub{" "}
            <ArrowUpRight size={14} />
          </a>
          <h1 className="hero-rise hero-rise-2">
            The software factory<span>.</span>
          </h1>
          <p className="hero-rise hero-rise-3">
            Upgrade an existing codebase or start a new app. Plan in your
            browser and run code on your machine.
          </p>
          <WorkflowActions />
          {!signedIn && (
            <small className="access-hint">
              Sign in to continue to your workspace.
            </small>
          )}
        </div>
        <div ref={production} className="production" data-paused={paused}>
          <Factory />
          <button
            type="button"
            onClick={() => setPaused(!paused)}
            aria-label={paused ? "Play animation" : "Pause animation"}
          >
            {paused ? <Play size={14} /> : <Pause size={14} />}
          </button>
        </div>
      </section>
      <section className="workflow-story" id="workflows" tabIndex={-1}>
        <Reveal className="band-head">
          <span className="section-label">01 / Workflows</span>
          <h2>Choose your starting point.</h2>
        </Reveal>
        <WorkflowCards />
      </section>
      <section
        className="home-stage section-container"
        id="outputs"
        tabIndex={-1}
      >
        <Reveal className="band-head">
          <span className="section-label">02 / Sample outputs</span>
          <h2>Preview the output.</h2>
          <p>Explore example briefs, source reviews and demo scripts.</p>
        </Reveal>
        <ProductScene />
      </section>
      <Reveal className="home-example section-container">
        <LocalExampleRecord />
      </Reveal>
      <section className="finish section-container">
        <Reveal>
          <h2>Ready to start?</h2>
          <Button asChild size="lg">
            <Link to={signedIn ? "/workspace" : "/sign-in"}>
              {signedIn ? "Open workspace" : "Sign in to start"}{" "}
              <ArrowRight size={17} />
            </Link>
          </Button>
        </Reveal>
      </section>
    </main>
  );
}

export function About() {
  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="public-page editorial-page"
    >
      <header className="page-hero section-container">
        <span className="section-label hero-rise">About Oryveta</span>
        <h1 className="hero-rise hero-rise-2">Software you can inspect.</h1>
        <p className="page-deck hero-rise hero-rise-3">
          Oryveta is an open-source software factory. Teams plan together, run
          tools locally and decide which changes to keep.
        </p>
        <Factory kind="about" />
      </header>
      <section className="editorial-split section-container">
        <Reveal>
          <h2>From a brief to a code review.</h2>
        </Reveal>
        <Reveal delay={80}>
          <p>
            Start with an idea or an existing repository. Write down what
            success looks like, then generate a starter project or inspect a
            snapshot on your own machine.
          </p>
          <p>
            For a focused Python fix, the repair tool edits a disposable copy
            and runs your checks. You get a patch to review. Nothing is pushed
            or deployed automatically.
          </p>
          <Link className="text-link" to="/#local-example">
            Inspect a recorded repair <ArrowRight size={16} />
          </Link>
        </Reveal>
      </section>
      <section
        className="principle-grid section-container"
        aria-label="Open source principles"
      >
        {principles.map(({ title, text }, index) => (
          <Reveal key={title} delay={index * 100}>
            <PrincipleMark index={index} />
            <h2>{title}</h2>
            <p>{text}</p>
          </Reveal>
        ))}
      </section>
      <section className="section-container">
        <Reveal className="stage-note">
          <span className="section-label">Available today</span>
          <h2>
            Plan together.
            <br />
            Repair locally.
          </h2>
          <p>
            The hosted preview supports briefs, invitations and private chats.
            Run analysis and repairs with your own infrastructure. Hosted agent
            runs and billing are still in development.
          </p>
          <div className="home-actions">
            <a
              className="text-link"
              href={SOURCE_URL}
              target="_blank"
              rel="noreferrer"
            >
              Explore the source <ArrowUpRight size={17} aria-hidden="true" />
            </a>
            <Link className="text-link" to="/pricing">
              See what it costs <ArrowRight size={17} aria-hidden="true" />
            </Link>
          </div>
        </Reveal>
      </section>
    </main>
  );
}

export function WhatWeDo({ signedIn }) {
  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="public-page editorial-page"
    >
      <header className="page-hero section-container">
        <span className="section-label hero-rise">How it works</span>
        <h1 className="hero-rise hero-rise-2">Two ways to start.</h1>
        <p className="page-deck hero-rise hero-rise-3">
          Modernize code or build from scratch. Both start with a brief you can
          export.
        </p>
        <Factory kind="evolve" />
      </header>

      <section className="journey-detail section-container">
        <Reveal className="journey-detail-main">
          <span className="section-label">
            <GitBranch size={17} aria-hidden="true" />
            01 / Modernize code
          </span>
          <h2>Inspect your code.</h2>
          <p>
            Choose an improvement and inspect an authorized snapshot. Read-only
            analysis flags possible issues without changing your code.
          </p>
          <Button asChild>
            <Link to="/workspace/evolve">
              Plan a change <ArrowRight size={16} aria-hidden="true" />
            </Link>
          </Button>
          <ol>
            <li>
              <strong>Set a change goal</strong>
              <p>
                Describe the current behavior, the improvement you need and the
                regressions to avoid.
              </p>
            </li>
            <li>
              <strong>Inspect the snapshot locally</strong>
              <p>
                Import a ZIP. Start or cancel static analysis, then read
                persisted run events and findings. Imported code is never
                executed.
              </p>
            </li>
            <li>
              <strong>Review findings, then choose a target</strong>
              <p>
                Use the reported files, lines and limitations to pick one scoped
                repair for the local tool below. Starting that repair from the
                hosted workspace, and opening pull requests, are still planned.
              </p>
            </li>
          </ol>
        </Reveal>
        <Reveal className="journey-detail-art" delay={120}>
          <ArtifactDocument artifact={productArtifacts[1]} />
          <p className="art-caption">
            Illustrative review · read-only analysis, no code changes
          </p>
        </Reveal>
      </section>

      <section className="journey-detail section-container">
        <Reveal className="journey-detail-main">
          <span className="section-label">
            <Box size={17} aria-hidden="true" />
            02 / Build from scratch
          </span>
          <h2>Define your app.</h2>
          <p>
            Describe who the app is for, what it should do and how you will
            check it. Export the brief, then use the self-hosted engine if you
            want a starter repository.
          </p>
          <Button asChild>
            <Link to="/workspace/new">
              Start a project <ArrowRight size={16} aria-hidden="true" />
            </Link>
          </Button>
          <ol>
            <li>
              <strong>Define the application</strong>
              <p>
                Record users, features, constraints and acceptance criteria.
                Download the requirements as a project brief.
              </p>
            </li>
            <li>
              <strong>Prepare starter code locally</strong>
              <p>
                Choose a template in the self-hosted engine and download its
                source ZIP. It is a starting point, not an AI-built custom app.
              </p>
            </li>
            <li>
              <strong>Write a demo script</strong>
              <p>
                Use Demo Studio to describe the intended user experience. Export
                editable scenes as JSON; video rendering is separate.
              </p>
            </li>
          </ol>
        </Reveal>
        <Reveal className="journey-detail-art" delay={120}>
          <ArtifactDocument artifact={productArtifacts[0]} />
          <p className="art-caption">
            Illustrative brief · authored by you, not generated
          </p>
        </Reveal>
      </section>

      <section className="journey-detail journey-detail-local section-container">
        <Reveal className="journey-detail-main">
          <span className="section-label">
            <Terminal size={17} aria-hidden="true" />
            Optional / Checked repair · your machine
          </span>
          <h2>Review a local repair.</h2>
          <p>
            This part is a command-line tool from the open-source repository,
            not a button in this website. It needs Docker and your own Ollama
            model. It never publishes code: a run ends with a patch marked
            needs-review.
          </p>
          <div className="home-actions">
            <Button asChild variant="outline">
              <Link to="/#local-example">
                See a recorded run <ArrowRight size={16} aria-hidden="true" />
              </Link>
            </Button>
            <a
              className="text-link"
              href={SOURCE_URL}
              target="_blank"
              rel="noreferrer"
            >
              Get the tool <ArrowUpRight size={16} aria-hidden="true" />
            </a>
          </div>
          <ol>
            <li>
              <strong>Point it at one scoped target</strong>
              <p>
                A single failing behavior in a Python module, with the checks
                that should pass once it is fixed.
              </p>
            </li>
            <li>
              <strong>Let it edit, then re-check</strong>
              <p>
                The model edits a disposable copy of your code on your machine,
                then the configured checks execute inside a network-disabled
                container. A checkpoint means a crash does not lose the attempt.
              </p>
            </li>
            <li>
              <strong>Review the patch and the record</strong>
              <p>
                You receive the diff, each check result, the model digest and
                the hashes of what was read. Applying it stays your decision.
              </p>
            </li>
          </ol>
        </Reveal>
        <Reveal className="journey-detail-art" delay={120}>
          <LocalExampleReceipt />
          <p className="art-caption">
            One recorded local run · synthetic example, not live activity
          </p>
        </Reveal>
      </section>

      <section className="section-container">
        <Reveal className="delivery-boundaries">
          <div>
            <span className="section-label">Available now</span>
            <h2>
              Hosted planning.
              <br />
              Local source tools.
            </h2>
            <p>
              The browser supports project briefs, invitations, private
              conversations and draft exports, free while the hosted workspace
              is in preview. The self-hosted engine adds starter repositories
              and bounded source analysis; background analysis requires a
              configured worker. The repair tool runs on your machine, with your
              models.
            </p>
            <div className="home-actions">
              <Link
                className="text-link"
                to={signedIn ? "/workspace" : "/sign-in"}
              >
                {signedIn ? "Open workspace" : "Sign in to start"}{" "}
                <ArrowRight size={17} aria-hidden="true" />
              </Link>
              <Link className="text-link" to="/pricing">
                See what it costs <ArrowRight size={17} aria-hidden="true" />
              </Link>
            </div>
          </div>
          <div className="boundary-planned">
            <h3>Still in development</h3>
            <ul>
              <li>Starting agent runs from the hosted workspace at all.</li>
              <li>Shared run history, review workflow and budget limits.</li>
              <li>Reviewed GitHub pull requests, previews and deployments.</li>
              <li>Repairs that span several files or non-Python services.</li>
            </ul>
            <Code2 size={20} aria-hidden="true" />
          </div>
        </Reveal>
      </section>
    </main>
  );
}

export function NotFound({ signedIn }) {
  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="public-page not-found section-container"
    >
      <div className="not-found-copy">
        <span className="section-label">404 / Page not found</span>
        <h1>That page isn&apos;t here.</h1>
        <p>Check the address or return to the homepage.</p>
        <div className="home-actions">
          <Button asChild>
            <Link to="/">
              Go Home <ArrowRight size={16} aria-hidden="true" />
            </Link>
          </Button>
          <Button asChild variant="outline">
            <Link to={signedIn ? "/workspace" : "/sign-in"}>
              {signedIn ? "Open workspace" : "Sign in"}
            </Link>
          </Button>
        </div>
      </div>
      <Factory kind="missing" />
    </main>
  );
}
