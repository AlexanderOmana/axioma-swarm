# Axioma Swarm

A multi-agent system I built to run parts of my own business: prospecting,
digital auditing, outreach drafts and content generation. It is not a demo —
it is the tool I actually use day to day, controlled through a Telegram bot.

The idea was simple: instead of doing repetitive research and follow-up by
hand, give each job to a specialized agent and let a coordinator (NEXUS)
decide what runs next. Every agent reasons with an LLM, keeps memory in
SQLite, and every action is logged.

## How it works

```
Telegram bot (owner only)
        |
      NEXUS  — coordinator. ReAct loop, commands, task queue, web reading,
               HTTP security checks, LLM-powered translation
        |
   +----+----+--------+----------+----------+
   ARGO    LUMIN     THEMIS     LUMIERE    HERMES
 scraper  pentest    legal       media      outreach
 (live)   (planned)  (planned)   (planned)  (planned)
```

- **NEXUS** is the brain. It accepts commands like `/tarea argo dentistas en
  Caracas`, reads public web pages, audits HTTP headers, and answers in
  Spanish. It runs on a cloud LLM (OpenRouter) but also works in a
  deterministic command mode with no API key.
- **ARGO** finds local businesses through OpenStreetMap/Nominatim (free, no
  API key), detects their "digital gap" (no website, no Instagram), enriches
  the top prospects by probing their real web presence, and classifies them
  with a local Ollama model: size, fit with my services, sales angle.
- The worker agents are designed to run on a **local LLM (Ollama)** so the
  system does not depend on paid API calls for bulk work. NEXUS reasons in
  the cloud, the workers reason locally — a hybrid setup I chose to keep
  costs near zero while staying capable.
- Everything is designed to run 24/7 on a VPS: Docker image, non-root user,
  read-only filesystem, healthchecks, SQLite persistence.

## What this says about how I work with AI

Building this taught me more about applied AI than any course:

- **LLM integration is easy; orchestration is the hard part.** Wiring a chat
  completion is a day of work. Deciding which agent runs when, how they share
  memory, and how to keep them from stepping on each other is the real
  engineering.
- **Deterministic fallbacks matter.** Every LLM call has a non-AI fallback.
  If Ollama is down, ARGO still returns structured prospect data. If the
  cloud provider fails, NEXUS still answers commands. A system that only
  works when the model cooperates is not a system.
- **Guardrails belong in code, not prompts.** The WhatsApp guardian blocks
  unauthorized sends at three layers: database constraints, a SQL view, and
  an application-level auditor — because a prompt is a suggestion, not a
  rule.
- **Local models are good enough for workers.** The heavy reasoning happens
  once in NEXUS; the repetitive classification and extraction work runs on a
  7B local model and the results are fine.

## Stack

Python 3.12 · SQLite (WAL) · python-telegram-bot · OpenAI-compatible LLM
clients (cloud + Ollama) · OpenStreetMap/Nominatim · Docker Compose

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # fill in your values
python -m scripts.init_db
python -m agents.nexus_core --cli        # local console
python -m agents.nexus_core --telegram   # Telegram bot
```

See `README.es.md` for the full documentation in Spanish.

## Status

Phase 1 + ARGO implemented and tested (57 tests passing). LUMIN, THEMIS,
LUMIERE and HERMES are scaffolded and queued — each one ships with its own
test suite and security review before it touches real automation.
