# Open Factory Spec, BYO Worker, and Atlas Store

## Overview

Oryveta adopts the **Open Factory Spec (v0.1)** (`factory.yaml`, `workers/<name>/worker.md`,
`stages/<name>.md`, `runners/<name>.yaml`, `skills/**/SKILL.md`, `scorers/<slug>/scorer.md`)
as its portable factory definition format for both **Start New** and **Evolve**,
with Oryveta-specific bounds placed under `x-oryveta`.

## Modules Added

- `engine/oryveta_engine/factory_spec.py`: Strict YAML/frontmatter loader (`load_factory_tree`)
  and starter factory generators (`default_start_new_factory`, `default_evolve_factory`).
- `engine/oryveta_engine/start_new_runtime.py`: Generates starter repositories paired with
  an Open Factory Spec tree and creates a SHA-256 verified ZIP candidate (`build_start_new_candidate`).
- `engine/oryveta_engine/byo_worker.py`: Cross-platform CLI (`worker` and `start-new`
  subcommands) allowing Free users to connect their own compute or run Start New locally.
- `supabase/migrations/multi_project_worker_pool.sql`: Adds `list_worker_projects()` and
  `next_pending_evolve_project()` so an authorized worker identity can serve multiple projects.
- `engine/oryveta_engine/atlas_store.py`: Env-gated MongoDB Atlas (`oryveta_dev` /
  `oryveta_prod`) + Voyage AI embedding client for full run traces and codebase `$vectorSearch`.

## Three-Layer Free Testing Guide

1. **Offline unit tests (`$0`):** Run `pytest -q` (uses mock transports and in-memory DB stubs).
2. **Local real-service test (`$0`):** Run `supabase start`, connect `oryveta-dev-m0`, supply a
   Groq Free key file, and run `python -m oryveta_engine.byo_worker worker --all-projects --once`.
3. **Railway cloud canary (`$0`):** Populate `ORYVETA_CLOUD_BOOTSTRAP` from
   `deploy/cloud-bootstrap.example.json` in Railway `oryveta-worker` once the workspace is on `FREE`.
