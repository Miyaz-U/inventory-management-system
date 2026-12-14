# Working rules for Claude sessions

Project: basic single-store fashion retail inventory + POS with a 3-agent AI assistant. Source of truth:
`docs/ARCHITECTURE.md` (design), `docs/ROADMAP.md` (phases P1–P5), `docs/CHECKLIST.md`
(progress + handoff). Read the checklist's **Handoff** section first; open other docs only at
the section the current task needs.

## Git
- Work only on `claude/great-cori-utczv2`; never push to `main`; keep README.md and history.
- Commit + push at the end of each completed task/phase.

## Usage efficiency (owner is on Claude Pro — conserve usage)
- Work on the current checklist task only; read only the files it needs; no repo-wide re-analysis.
- Don't regenerate or re-explain existing docs; edit them in place, briefly.
- No subagents for simple work; at most 2 in parallel, only for independent tasks, with cheaper
  models and concise structured results.
- Tests: targeted tests after each change (`pytest path -q`, `vitest run file`); full suites only at
  milestone ends; quiet output, report failures only.
- Never use paid API usage (e.g. a paid LLM API key for the app's AI features) or buy credits
  without the owner's explicit permission. AI tests use fake models.

## Reporting
- End of each phase: features done, files changed, tests + results, commit hash, remaining work —
  concise. Never claim the project is complete when it isn't.
- Before a long session ends or a usage limit is near: update `docs/CHECKLIST.md` (items + Handoff
  section), commit and push.
