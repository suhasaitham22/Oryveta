import Factory from "@/components/Factory.jsx";
import React from "react";
import { Link } from "react-router-dom";
import { ArrowRight, ArrowUpRight, Check, Minus } from "lucide-react";
import { Button } from "@/components/ui/button";
import Reveal from "@/components/Reveal.jsx";
import { ExampleDownloads } from "@/components/LocalExample.jsx";
import { SOURCE_URL, TEAM_BUILDERS, TEAM_PRICE, plans } from "@/lib/plans";

/* Two plans, one of them a published proposal. There is no billing service in
   this repository, so every call to action on this page opens the free
   workspace or the source: nothing pretends to take money. */

const questions = [
  {
    q: "Can I pay you today?",
    a: "No. There is no checkout, invoice or subscription in the product, and no payment processor is connected. The Team price is published so teams can tell us whether it is close before we build billing.",
  },
  {
    q: "Who supplies the compute?",
    a: "You do, in both plans. The local command-line tool calls your own Ollama model and edits a disposable copy of your code on your machine; the configured checks then execute inside a network-disabled Docker container. Hosted background analysis only runs where an operator has configured a worker. We do not resell inference.",
  },
  {
    q: "What is actually available right now?",
    a: "The hosted workspace is a free preview: projects, roles, private chats and exportable briefs. The open-source local tool attempts scoped repairs, runs its checks and stops at needs-review. Hosted agent runs, a review workflow and shared run history are not built yet.",
  },
  {
    q: "Is anything I use today being put behind the paid plan?",
    a: "No. This change paywalls nothing that already exists: the preview workspace, its roles and its private chats stay exactly as they are. The other half of the answer matters too — the hosted workspace is free while it is in preview, inside shared capacity we may throttle or pause, so it is not a perpetual free-hosting promise. Any later change to hosted terms requires advance notice, your consent before it binds an existing workspace, and a working export path. The Apache-2.0 software stays at $0 and self-hosting never needs a subscription.",
  },
  {
    q: `Why ${TEAM_PRICE} per workspace instead of per seat?`,
    a: `The proposed workspace plan covers up to ${TEAM_BUILDERS} builders and coordination around their runs. It does not include inference or sandbox capacity. This is a pricing hypothesis to validate with teams, not a claim of equivalent features or savings against other coding tools.`,
  },
  {
    q: "How do I check your quality claim before trusting it?",
    a: "Download the recorded local example. It contains the patch, every configured check, the model digest and the hashes of the source archive and implementation, plus the limits of what one stored run can show.",
  },
];

export default function Pricing({ signedIn }) {
  return (
    <main id="main-content" tabIndex={-1} className="public-page pricing-page">
      <header className="page-hero section-container">
        <span className="section-label hero-rise">Pricing</span>
        <h1 className="hero-rise hero-rise-2">Start for free.</h1>
        <p className="page-deck hero-rise hero-rise-3">
          Use the hosted preview for free or run Oryveta on your own hardware.
          The Team plan is a proposal. There are no charges today.
        </p>
        <Factory kind="pricing" />
      </header>

      <section className="plan-grid section-container" aria-label="Plans">
        {plans.map((plan, index) => (
          <Reveal
            as="article"
            key={plan.id}
            delay={index * 90}
            className={`plan-card plan-card-${plan.availability}`}
          >
            <header>
              <h2>{plan.name}</h2>
              <span className={`plan-state plan-state-${plan.availability}`}>
                {plan.availabilityLabel}
              </span>
            </header>
            <p className="plan-price">
              <strong>{plan.price}</strong>
              <span>{plan.unit}</span>
            </p>
            <p className="plan-summary">{plan.summary}</p>
            <ul className="plan-includes" aria-label={`${plan.name}: included`}>
              {plan.includes.map((item) => (
                <li key={item}>
                  <Check size={15} aria-hidden="true" />
                  {item}
                </li>
              ))}
            </ul>
            <ul
              className="plan-excludes"
              aria-label={`${plan.name}: not included`}
            >
              {plan.excludes.map((item) => (
                <li key={item}>
                  <Minus size={15} aria-hidden="true" />
                  {item}
                </li>
              ))}
            </ul>
            <div className="plan-actions">
              <Button asChild variant={index === 0 ? "default" : "outline"}>
                <Link to={signedIn ? plan.cta.to : "/sign-in"}>
                  {signedIn ? plan.cta.label : "Sign in to start free"}{" "}
                  <ArrowRight size={16} aria-hidden="true" />
                </Link>
              </Button>
            </div>
            <p className="plan-note">{plan.note}</p>
          </Reveal>
        ))}
      </section>

      <section className="pricing-evidence section-container">
        <Reveal className="pricing-evidence-copy">
          <span className="section-label">Before you decide</span>
          <h2>Explore a recorded repair.</h2>
          <p>
            Review the patch, test results and source hashes from one synthetic
            run on a local machine.
          </p>
          <Link className="text-link" to="/#local-example">
            View repair <ArrowRight size={16} aria-hidden="true" />
          </Link>
        </Reveal>
        <Reveal className="pricing-evidence-files" delay={80}>
          <ExampleDownloads />
          <a
            className="text-link"
            href={SOURCE_URL}
            target="_blank"
            rel="noreferrer"
          >
            Read the implementation{" "}
            <ArrowUpRight size={16} aria-hidden="true" />
          </a>
        </Reveal>
      </section>

      <section className="pricing-faq section-container">
        <Reveal className="band-head">
          <span className="section-label">Pricing</span>
          <h2>Frequently asked questions</h2>
        </Reveal>
        <div className="faq-list">
          {questions.map(({ q, a }, index) => (
            <Reveal
              as="details"
              key={q}
              delay={index * 50}
              className="faq-item"
            >
              <summary>{q}</summary>
              <p>{a}</p>
            </Reveal>
          ))}
        </div>
      </section>

      <section className="pricing-close section-container">
        <Reveal className="stage-note">
          <span className="section-label">Try Oryveta</span>
          <h2>Start with a brief.</h2>
          <p>
            Plan a code change or a new application. Export your brief for free.
          </p>
          <div className="home-actions">
            <Button asChild size="lg">
              <Link to={signedIn ? "/workspace" : "/sign-in"}>
                {signedIn ? "Open workspace" : "Sign in to start"}{" "}
                <ArrowRight size={17} aria-hidden="true" />
              </Link>
            </Button>
            <a
              className="text-link"
              href={`${SOURCE_URL}/issues`}
              target="_blank"
              rel="noreferrer"
            >
              Open an issue <ArrowUpRight size={17} aria-hidden="true" />
            </a>
          </div>
        </Reveal>
      </section>
    </main>
  );
}
