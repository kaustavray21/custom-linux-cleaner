# AI Advisor — Build Plan (Gemini, free tier)

Status: **implemented** (see README → AI Advisor). Decisions: key in `GEMINI_API_KEY`, file names may be sent, desktop notifications on.

## 1. Goal

A daily "AI Advisor" that looks at the latest scan, checks candidate files/folders, and gives:

1. **A short daily summary** — disk state, what grew since yesterday, where the waste is.
2. **Exact delete suggestions** — each with path, size, a reason, a confidence level and a
   risk level. You tick the ones you agree with and press *Move to Trash*.

The AI **never deletes anything by itself**. Deletion still goes through the existing
`/api/delete` → Trash path with all current safety rules.

## 2. Constraints that shape the design

| Constraint | Consequence |
|---|---|
| Free tier: **20 requests/day** | No chatty agent loop. Python does all the scanning/checking for free; the model gets one pre-digested brief. Daily run uses **1–3 requests**. |
| Model: `gemini-3.5-flash-lite` | Default model id, overridable in settings/`.env` (`GEMINI_MODEL`). On first run we call `models.list` (free, not counted against generateContent) to confirm the id exists and fail with a clear message if not. |
| "No pip packages" rule of this app | Call the Gemini REST API with `urllib` (`POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`, key in `x-goog-api-key` header). No SDK. |
| Key lives in `.env` (repo root, git-ignored) | Small loader reads `GEMINI_API_KEY` from `<repo>/.env`, falling back to the environment. Key is never logged, never sent to the UI, never written into the systemd unit. |
| Free-tier privacy | Google may use free-tier prompts to improve its products. So we send **metadata only** (paths, sizes, dates, kinds) — **never file contents** — and replace `/home/<you>` with `~`. A "paths to never send" list reuses Settings → excluded folders. |

## 3. How the daily workflow runs

```
systemd timer (existing, every 24 h)
  └─ disk_cleaner scan --quiet              (existing)
  └─ disk_cleaner ai-review --quiet         (new, ExecStartPost; skipped if AI disabled / no key / budget used)
        1. collect candidates      – local, free (SQL on scan.db + live stat checks)
        2. diff vs yesterday       – local, free (snapshot of top folders saved after each review)
        3. ONE Gemini call         – brief in, structured JSON out (responseSchema)
        4. optional follow-up      – up to 2 more calls if the model asks to inspect specific paths
        5. validate + save report  – ~/.local/share/disk-cleaner/ai/report-YYYY-MM-DD.json
        6. desktop notification    – "Disk Cleaner: 4 suggestions, 12.3 GB" (notify-send, if present)
```

### 3.1 Candidate collection ("the tools", run locally)

Python functions that do the real checking — the model only sees their results:

| Tool | What it checks |
|---|---|
| `big_old_user_files` | User files > 100 MB not modified in 90+ days (videos, ISOs, archives, datasets) |
| `downloads_leftovers` | Installers/archives in `~/Downloads` whose extracted folder exists next to them |
| `duplicate_sets` | Existing duplicate finder results (if computed) — the extra copies |
| `stale_envs` | venvs / conda envs / `node_modules` unused for 3+ months, broken venvs (existing logic) |
| `caches_and_build` | Rebuildable caches, `__pycache__`, build output, logs (existing logic) |
| `models_unused` | HF / Ollama / loose model files not touched in 60+ days, duplicate model revisions |
| `trash_contents` | What is already in Trash and how old |
| `growth_since_last` | Folders that grew most since the previous review |
| `live_check(path)` | Re-stat at review time: still exists? size? mtime? inside a git repo with uncommitted changes? open by a running process (`/proc/*/fd`)? |

Each tool returns a capped list (top ~30) so the whole brief stays around **15–25k tokens**.
Every candidate gets a short id (`c17`) so the model refers to ids, not free-typed paths.

### 3.2 The Gemini call

- `systemInstruction`: role, safety rules ("never suggest system/config/ssh/keys/documents
  you can't justify; prefer caches and rebuildable stuff; say *keep* when unsure").
- `contents`: the brief (JSON) + yesterday's summary + paths you marked "keep" earlier.
- `generationConfig`: `responseMimeType: application/json` + `responseSchema`:

```json
{
  "summary": "string (3-6 sentences)",
  "highlights": ["string"],
  "suggestions": [{
    "id": "c17",
    "action": "trash | review | keep",
    "reason": "string",
    "confidence": "high | medium | low",
    "risk": "safe | caution"
  }],
  "inspect": ["c3", "c9"]
}
```

- If `inspect` is non-empty and budget allows, Python runs `live_check` + a folder listing
  (names/sizes only) for those ids and makes **one** follow-up call. Max 2 follow-ups.

### 3.3 Validation (the model can be wrong)

Every suggestion is dropped unless:
- the id maps to a real candidate, and that path is still in the scan and still exists;
- it is not protected (existing `/`, home, `/etc`, `~/.ssh`… rules) and not under an excluded folder;
- it is not in your "keep" list.

Size shown in the UI comes from our scan, never from the model.

## 4. Request budget (20/day)

- Counter in `~/.local/share/disk-cleaner/ai/usage.json`, file-locked (GUI + service share it).
- Resets at **midnight Pacific time** (when Google resets free-tier quotas).
- Default cap **15/day** to leave headroom; configurable 1–20.
- Daily auto-review: 1–3 requests. The rest is for the **"Ask again"** / **"Ask about this
  folder"** buttons in the UI.
- On HTTP 429 the counter is set to the cap for the day and the UI says "quota used, resets at …".
- Retries: one retry on 5xx/timeouts only (counts against the budget).

## 5. UI — new "AI Advisor" screen

- Header: today's summary + highlights, model name, "4 / 15 requests used today".
- Suggestions table: ☐ · path · size (from scan) · reason · confidence · risk badge ·
  *Open folder* · *Keep (don't suggest again)*.
- *Move selected to Trash* → existing delete flow (DELETE confirmation for risky/large still applies).
- *Ask again* (fresh review) and, in Explorer, *Ask AI about this folder* (1 request).
- History dropdown of past daily reports (kept 30 days).
- Settings additions: AI on/off · daily auto-review on/off · model id · daily cap ·
  "send full paths" vs "replace home with ~" · status of the key ("found in .env" / "missing").

## 6. Code changes

| File | Change |
|---|---|
| `disk_cleaner/ai/__init__.py` | package |
| `disk_cleaner/ai/config.py` | `.env` loader, settings, key presence check |
| `disk_cleaner/ai/gemini.py` | urllib REST client, schema output, error mapping (400/403/429/5xx) |
| `disk_cleaner/ai/budget.py` | daily counter, PT reset, file lock |
| `disk_cleaner/ai/tools.py` | candidate collectors + `live_check` |
| `disk_cleaner/ai/advisor.py` | build brief → call → follow-up → validate → save report |
| `disk_cleaner/cli.py` | `ai-review` and `ai-status` subcommands |
| `disk_cleaner/service.py` | `ExecStartPost` running `ai-review --quiet` (no-op when disabled) |
| `disk_cleaner/api.py` | `GET /api/ai/report`, `POST /api/ai/review`, `POST /api/ai/ask`, `POST /api/ai/keep`, `GET/POST` AI settings |
| `disk_cleaner/static/*` | "AI Advisor" screen, Explorer button, Settings section |
| `tests/test_ai_*.py` | fake HTTP server; budget reset/lock; validation drops bad/protected ids; brief size cap; no key → clear error; key never in logs |
| `README.md` | AI section: setup, privacy, budget |

## 7. Commits (one per step, like the rest of the repo)

1. `feat(ai): .env config loader and daily request budget`
2. `feat(ai): Gemini REST client with structured output`
3. `feat(ai): local candidate tools and live checks`
4. `feat(ai): advisor workflow, validation and saved reports`
5. `feat(cli): ai-review / ai-status; run after background scan`
6. `feat(api): AI advisor endpoints`
7. `feat(ui): AI Advisor screen, Explorer "ask AI", settings`
8. `docs: AI advisor setup, privacy and limits`

## 8. Changes made during implementation

- Model id `gemini-3.5-flash-lite` verified against the live model list.
- Only `GEMINI_API_KEY` is read (confirmed name).
- After the first real run: duplicate candidates are limited to your own files (a copy inside an
  IDE extension was suggested), and personal files need hard evidence (kept duplicate or
  already-extracted archive) to be suggested for Trash — otherwise they go to "Worth a look".
- Commits: one per step as planned, plus that guardrail fix.
