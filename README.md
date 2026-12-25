<p align="center">
  <img src="assets/logo.png" alt="Mise Studio" width="180">
</p>

<h1 align="center">Mise Studio</h1>

<p align="center"><strong>An agentic video production workbench, built on OpenMontage.</strong></p>

<p align="center">
  从故事、研究和脚本，到分镜、素材、配音、时间线与最终渲染，把一次 Prompt 变成可编辑的视频生产流程。
</p>

<p align="center">
  <a href="#mise-studio-workbench">Studio Workbench</a> &nbsp;·&nbsp;
  <a href="#start-from-a-video-you-already-love">Paste A Video</a> &nbsp;·&nbsp;
  <a href="#quick-start">Quick Start</a> &nbsp;·&nbsp;
  <a href="#try-these-prompts">Try These Prompts</a> &nbsp;·&nbsp;
  <a href="#pipelines">Pipelines</a> &nbsp;·&nbsp;
  <a href="#how-it-works">How It Works</a> &nbsp;·&nbsp;
  <a href="docs/PROVIDERS.md">Providers</a> &nbsp;·&nbsp;
  <a href="docs/PR_REVIEW_GUIDE.md">Review Guide</a> &nbsp;·&nbsp;
  <a href="AGENT_GUIDE.md">Agent Guide</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPLv3-blue.svg" alt="License"></a>
</p>

<p align="center">
  <a href="https://github.com/trending">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset=".github/assets/repo-of-the-day-dark.svg">
      <img alt="🏆 #1 Repository of the Day on GitHub Trending" src=".github/assets/repo-of-the-day-light.svg" height="60">
    </picture>
  </a>
</p>

<p align="center"><strong>Follow The Build</strong></p>

<p align="center">
  <a href="https://www.youtube.com/@OpenMontage"><img src="https://img.shields.io/badge/YouTube-%40OpenMontage-FF0000?style=for-the-badge&logo=youtube&logoColor=white" alt="YouTube"></a>
  <a href="https://x.com/calesthioailabs"><img src="https://img.shields.io/badge/X-%40calesthioailabs-111111?style=for-the-badge&logo=x&logoColor=white" alt="X"></a>
  <a href="https://github.com/calesthio/OpenMontage/discussions"><img src="https://img.shields.io/badge/Community-GitHub%20Discussions-0b1220?style=for-the-badge&logo=github&logoColor=white" alt="GitHub Discussions"></a>
</p>

---

## Mise Studio Workbench

Mise Studio 是我基于 [OpenMontage](https://github.com/calesthio/OpenMontage) 二次开发的视频生成网站。它保留 OpenMontage 的多智能体生产能力，并把流程重新组织成一个可查看、可修改、可恢复的前端工作台：

- **故事与分镜**：把主题、研究和脚本拆成场景与镜头，保留结构化镜头语言。
- **素材与一致性**：管理角色、场景和道具引用，让局部重生成仍然知道上下文。
- **预览与时间线**：在同一界面查看当前镜头、视频片段、配音轨和片段时长。
- **生产与恢复**：追踪异步生成进度、报价确认、失败状态与最近一次渲染结果。
- **最终合成**：使用 Remotion 与 FFmpeg 组织画面、字幕、音频和交付文件。

<p align="center">
  <img src="web/public/product-workbench-preview.png" alt="Mise Studio storyboard, preview, timeline and property workbench" width="100%">
</p>

> **Project note:** this repository is a personal product fork and remains based on the AGPL-licensed OpenMontage project. Upstream attribution, license terms, provider documentation, and the original production pipeline are retained below.

---

Turn your AI coding assistant into a full video production studio. Describe what you want in plain language — your agent handles research, scripting, asset generation, editing, and final composition.

**Important distinction:** OpenMontage can make image-based videos, but it can also make a real **video video** for free/open-source workflows: the agent builds a corpus from free stock footage and open archives, retrieves actual motion clips, edits them into a timeline, and renders a finished piece. That is not the usual "animate a handful of stills and call it video" trick.

<div align="center">
  <video src="https://github.com/user-attachments/assets/f77ce7a4-68b8-4f94-a287-e94bf50a32e1" width="100%" controls></video>
</div>

> **"SIGNAL FROM TOMORROW"** — a cinematic sci-fi trailer fully produced through OpenMontage: concept, script, scene plan, Veo-generated motion clips, soundtrack, and Remotion composition.

<div align="center">
  <video src="https://github.com/user-attachments/assets/8daca07f-cdf8-4bec-89c3-9dc2176363fa" width="100%" controls></video>
</div>

> **"THE LAST BANANA"** — a 60-second Pixar-style animated short about a lonely banana who finds friendship with a kiwi. 6 Kling v3-generated motion clips (via fal.ai), Google Chirp3-HD narration, royalty-free piano music, TikTok-style word-level captions, and Remotion composition. Total cost: **$1.33**.

<div align="center">
  <video src="https://github.com/user-attachments/assets/e03b5d1f-1199-4093-9f31-a43aa9da2c68" width="100%" controls></video>
</div>

> **"The Library at Alexandria"** — a 70-second history elegy on what humanity lost in a single night. Five hand-authored scenes — an illuminated manuscript page, cascading scroll-tags, a Burning Counter ticking 700,000 → 0 inside a candle's flame, a charred vellum fragment with surviving Greek, and an empty void — set to OpenAI 'ash' narration and a free Pixabay strings score. Total cost: **$0.02**. Built through OpenMontage's atelier (bespoke) composition mode — every scene crafted from scratch, no shared components.

<div align="center">
  <video src="https://github.com/user-attachments/assets/8a6d2cc3-7ad2-46f5-922f-a8e3e5848d9f" width="100%" controls></video>
</div>

> **"VOID — Neural Interface"** — a product ad produced with just one API key (OpenAI). 4 AI-generated images (gpt-image-1), TTS narration, auto-sourced royalty-free music, word-level subtitles via WhisperX, and Remotion data visualizations. Total cost: **$0.69**. Zero manual asset work.

<div align="center">
  <video src="https://github.com/user-attachments/assets/3c5d7122-7198-43e2-a97d-ed27558dd324" width="100%" controls></video>
</div>

> **"Afternoon in Candyland"** — a Ghibli-style anime animation. A little girl's whimsical afternoon adventure through candy gates, gumdrop rivers, and lollipop gardens. 12 FLUX-generated images with multi-image crossfade, cinematic camera motion (zoom, pan, Ken Burns), sparkle/petal/firefly particle overlays, and ambient music with auto-detected energy offset. Total cost: **$0.15**. No video generation, no manual editing.

<div align="center">
  <video src="https://github.com/user-attachments/assets/e8dc5e32-5c70-46de-bd52-eef887719d13" width="100%" controls></video>
</div>

> **"Mori no Seishin"** — a Ghibli-style anime animation of a forest spirit's journey through ancient woods. 12 FLUX-generated images with parallax crossfade, drift and pan camera motion, firefly and petal particles, cinematic vignette lighting, and ambient forest soundtrack. Total cost: **$0.15**. Still images brought to life through Remotion's animation engine.

<p align="center">
  <a href="https://www.youtube.com/@OpenMontage?sub_confirmation=1"><strong>Subscribe to @OpenMontage on YouTube</strong></a> to see new videos as they ship — every video includes the full prompt, pipeline, tools used, and cost so you can reproduce it yourself.
</p>

---

## Start From A Video You Already Love

Starting from a reference video is often faster than starting from a blank prompt.

OpenMontage can start from a **YouTube video, Short, Reel, TikTok, or local clip** and turn it into a grounded production plan:

1. **Paste a reference video**
2. **The agent analyzes transcript, pacing, scenes, keyframes, and style**
3. **You get 2-3 differentiated concepts, an honest tool path, cost estimates, and a sample before full production**

```text
"Here's a YouTube Short I love. Make me something like this, but about quantum computing."
```

What you get back is not "best guess prompt spaghetti." You get:

- **What it keeps** from the reference: pacing, hook style, structure, tone
- **What it changes**: topic, visual treatment, angle, narration approach
- **What it will cost** at your target duration, before asset generation starts
- **What it will actually look like** with your currently available tools

Works with **Claude Code, Cursor, Copilot, Windsurf, Codex** — any AI coding assistant that can read files and run code.

---

## Quick Start

### Prerequisites

- **Python 3.10+** — [python.org](https://www.python.org/downloads/)
- **FFmpeg** — `brew install ffmpeg` / `sudo apt install ffmpeg` / [ffmpeg.org](https://ffmpeg.org/download.html)
- **Node.js 18+** — [nodejs.org](https://nodejs.org/)
- **An AI coding assistant** — Claude Code, Cursor, Copilot, Windsurf, or Codex

### Install & Run

```bash
git clone https://github.com/calesthio/OpenMontage.git
cd OpenMontage
make setup
```

Open the project in your AI coding assistant and tell it what you want:

```
"Make a 60-second animated explainer about how neural networks learn"
```

Or if you want the real-footage path:

```text
"Make a 75-second documentary montage about city life in the rain. Use real footage only, no narration, elegiac tone, with music."
```

That's it. The agent researches your topic with live web search, generates AI images, writes and narrates the script with voice direction, finds royalty-free background music automatically, burns in word-level subtitles, and renders the final video. Before you see anything, the system runs a multi-point self-review — ffprobe validation, frame sampling, audio level analysis, delivery promise verification, and subtitle checks. Every provider selection is scored across 7 dimensions with an auditable decision log. Every creative decision gets your approval.

> **No `make`?** Run manually: `pip install -r requirements.txt && cd remotion-composer && npm install && cd .. && pip install piper-tts && cp .env.example .env`
>
> **Windows:** If `npm install` fails with `ERR_INVALID_ARG_TYPE`, use `npx --yes npm install` instead.

### Short Drama Web Workbench

The local web workbench is a key-only MVP for SYAPI users. It does not create OpenMontage accounts, store raw gateway keys, or manage billing. The workbench now creates storyboard shots through the selected text model, preserves structured shot language, validates supplied provider keys, streams live production progress, and restores the latest render state when a project is reloaded. Shot regeneration uses the chosen video model with bound character, scene, and prop references so the generated prompt stays asset-aware.

### Browser-local MVP storage

The public MVP stores each user's project draft in that browser. Project metadata and the recent project pointer live in IndexedDB, while generated media is cached in browser storage when possible. The backend does not expose a global latest project in public mode, and backend media files are temporary with a 3-day retention window. Export project backups and download final videos before clearing browser data.

### Short Drama Workbench Production Contract

The short-drama Workbench generates structured storyboard shots through the selected text model, with shot intent and shot language including shot size, camera movement, lens, depth of field, lighting, and color temperature. Shot saves update metadata and refresh workflow artifacts; shot regeneration is a separate video-generation action that calls the selected video model and includes bound character, scene, and prop references in the generation prompt. Provider key checks validate the requested models, the Production panel streams job progress and restores the latest render report on reload, and consistency checks cover shot-language and asset-binding integrity.

Start the backend:

```bash
uvicorn server.app.main:create_app --factory --reload --host 127.0.0.1 --port 8787
```

Start the frontend:

```bash
cd web
npm install
npm run dev
```

Open `http://127.0.0.1:5173`, paste your SYAPI gateway key for the current browser session, and try:

```text
Make a 60-second urban reversal short drama: a woman discovers the truth behind her boss on a rainy night.
```

Workbench artifacts are stored locally in SQLite plus `projects/<project-id>/artifacts/`. Generated frontend build files and local workbench data are ignored by git.

### mise studio frontend validation

Run the account-backed local studio from the repository root with the backend and frontend in separate terminals:

```powershell
.venv\Scripts\python.exe -m uvicorn server.app.main:create_app --factory --host 127.0.0.1 --port 8787
cd web
npm.cmd install
npm.cmd run dev -- --host 127.0.0.1 --port 5173
```

The Phase 13 verification commands are:

```powershell
cd web
npm.cmd test -- --run
npm.cmd run build
cd ..
.venv\Scripts\python.exe -m pytest server\tests
.venv\Scripts\python.exe -m pytest server\tests\test_api.py server\tests\test_project_ownership.py
git diff --check
```

Browser acceptance covers the public account pages, project creation, inspiration and intent confirmation, all six blueprint approvals and final approval, storyboard, global settings, resource library, production recovery and quote confirmation, wallet, orders, and billing administration. It also covers expected account, workflow revision, resource fallback, permission, payment, and administrator confirmation failures; keyboard and dialog focus behavior; ARIA labelling; reduced motion; and the five target viewports from `1600x1000` through `390x844`.

The 13 final `1600x1000` product screenshots are in [`output/mise-studio-frontend-final/`](output/mise-studio-frontend-final/). The labelled 4x4 overview is [`00-contact-sheet.png`](output/mise-studio-frontend-final/00-contact-sheet.png). These files are the final delivery and do not replace earlier design drafts elsewhere under `output/`.

Known non-blocking verification warnings are the Vite main JavaScript chunk exceeding 500 kB, React Router future-flag notices in a small number of isolated `MemoryRouter` tests, and a Windows `EPERM` message when Lighthouse removes its temporary browser profile after writing a valid report.

Acceptance fixtures use an isolated temporary database and fake provider and payment boundaries. Verification must not use real provider credentials, create real media, submit a real payment, recharge or refund an account, start a real render, download production media, or adjust administrator balances. Do not put passwords, cookies, tokens, provider keys, or temporary absolute paths in the screenshots or this README.

## Production account deployment

OpenMontage owns its users, roles, opaque server sessions, and project records. It does not use a NewAPI user, session, access token, wallet, or database. Production must use an OpenMontage-only PostgreSQL database and either a dedicated Redis database number or the `openmontage:` key prefix. NewAPI and provider credentials remain server-side and must never enter browser storage, project exports, responses, or logs.

For a local infrastructure check, start PostgreSQL 16 and Redis 7:

```bash
docker compose -f deploy/docker-compose.infrastructure.yml up -d
```

For production, set `ENVIRONMENT=production` and inject `DATABASE_URL`, `REDIS_URL`, `AUTH_HMAC_SECRET`, and any SMTP password from the deployment secret store. Set `REDIS_PREFIX=openmontage:` and `PUBLIC_ORIGIN` to the single public HTTPS origin. Do not share the PostgreSQL database or Redis namespace with NewAPI. `.env.example` intentionally contains no database password, session value, NewAPI key, or provider key.

Terminate TLS at the application proxy and serve the site only over HTTPS. The proxy must preserve the browser's `Origin` request header, forward the `Cookie` request header, and pass every `Set-Cookie` response header unchanged. Authentication uses an opaque `om_session` cookie with `HttpOnly`, `Secure`, `SameSite=Lax`, and `Path=/`; every state-changing request also requires the matching CSRF header. Do not configure a proxy that rewrites the public origin or coalesces multiple `Set-Cookie` headers.

Create the first administrator interactively after migrations; the command accepts no password argument:

```bash
python -m server.manage create-admin
```

### Project ownership migration

Back up PostgreSQL, the legacy SQLite file, and the project artifact directory before phase one. Use a maintenance window and deploy code compatible with nullable legacy owners:

```bash
python -m alembic upgrade 002
python -m server.manage migrate-legacy-projects --sqlite-path workbench.sqlite3
python -m server.manage list-unowned-projects
```

The migration is idempotent and imports legacy projects without claiming them. The list command prints every remaining unowned project ID. Assign each active project explicitly with `python -m server.manage assign-project --project-id <id> --owner-email <email>`. Archive or remove a retired project only through an operator-approved process that retains the backup and records the decision; never auto-assign it to the first user or an administrator.

When the unowned list is empty, apply phase two:

```bash
python -m alembic upgrade 003
python -m alembic current
python -m alembic check
```

Revision `003` refuses to run while any unowned project remains. Authentication reserves migration revisions `001-009`; the previous billing/task deployment handoff covered `010-019`, with video-model duration settings at `019`; generation-unit segment coverage is at `020`, model duration options at `021`, durable episode runs at `022`, and prompt revision history at `023`. See [episode production](docs/episode-production.md).

For a phase-two database rollback, stop application writes, deploy the matching older application, and run `python -m alembic downgrade 002`. Restore the pre-migration PostgreSQL/SQLite/artifact backups if the ownership import itself must be reversed. Do not downgrade only the database while newer application instances are still serving traffic.

### Generation units contract 2 rollout

`GENERATION_UNITS_V2` is a fail-closed rollout gate. Contract 2 requests are accepted only when the flag is enabled, the client sends contract version `2`, Alembic reports revision `020` or newer, and the required `019`/`020` tables and columns are present. A missing or half-applied schema returns `generation_units_schema_not_ready`; an old or mixed client returns `generation_units_contract_incompatible`.

Use a maintenance window or an atomic application rollout so the contract-2 web bundle is not served while the flag is still disabled. Back up the database and project artifacts, then apply this order to each isolated environment:

```bash
# 1. Keep GENERATION_UNITS_V2=false while deploying the contract-2 server.
python -m alembic upgrade 023
python -m alembic current
python -m alembic check

# 2. Deploy the matching contract-2 web bundle, then enable the gate and restart.
# GENERATION_UNITS_V2=true
```

Verify one authenticated plan preview sends `contract_version: 2` before reopening paid submission traffic. Old clients that omit the version are deliberately rejected instead of entering the new planner. The legacy shot endpoint remains a server-side adapter for compatible single-shot plans, while a project that has submitted in v1 or v2 mode cannot silently switch modes.

For application rollback, disable `GENERATION_UNITS_V2` first and restore the matching server and web bundles. Do not downgrade `020` while generation-unit tasks are queued or running, and do not rewrite `profile_json`, `profile_revision`, billing records, or published media: those frozen snapshots remain authoritative. Leave the additive schema in place unless a separately rehearsed database rollback is required after all v2 activity has stopped.

### Head-compatible legacy project and asset recovery

The Wave 2 recovery commands run against the current database head and do not require a downgrade to revision `002`. Before using them, stop application writes and independently back up PostgreSQL, `workbench.sqlite3`, and the complete `projects/` tree. Keep the backups until project ownership, asset counts, and media downloads have been verified.

Run the read-only audit first:

```bash
python -m server.manage audit-legacy-assets --sqlite-path workbench.sqlite3 --projects-root projects
```

The JSON report contains the SQLite project count, project-directory count, pending and conflicting project IDs, primary `asset_library.json` and fallback `series_bible.assets` record counts, deduplicated resources, ready and missing files, source classifications, and rejected unsafe paths. The audit opens SQLite in read-only mode and does not write PostgreSQL or the project tree.

Every restore requires an explicit active owner account. Preview all projects or one project before allowing writes:

```bash
python -m server.manage restore-legacy-assets --sqlite-path workbench.sqlite3 --projects-root projects --owner-email owner@example.com --dry-run
python -m server.manage restore-legacy-assets --sqlite-path workbench.sqlite3 --projects-root projects --owner-email owner@example.com --project-id <project-id> --dry-run
```

Only after the backups and dry-run report have been reviewed, omit `--dry-run` to apply the transaction. The command refuses to transfer a project owned by another user, preserves same-owner projects, and is idempotent by project and safe project-relative resource path. It writes metadata only: an existing regular file is marked `ready`, an absent file is marked `missing`, and no media file is copied or fabricated. Absolute paths, traversal paths, and link or junction escapes are rejected. Resources with unknown provenance remain reported and are not mislabeled as uploads.

Revision `014` adds a dedicated internal recovery identity for legacy AI resources that predate `generation_jobs`. The restore command keeps them classified as `ai_generated`, preserves any legacy prompt and model metadata, and makes repeated restores idempotent without exposing the recovery key through the API. New AI generations still require a valid billed and visible generation job. Deleted binary files cannot be reconstructed; their recovered metadata remains visible with `status=missing`.

Password reset, account bans, and administrator role changes revoke affected sessions. Operational account changes must call `SessionStore.revoke_all(user.id)` after the database commit; deleting browser cookies alone is not server-side revocation. Rotating `AUTH_HMAC_SECRET` invalidates verification material and should be treated as a coordinated incident operation, not routine session cleanup.

### Billing and payment operations

Provider billing is alias based. Configure `NEWAPI_TEXT_TOKEN_KEYS_JSON`, `NEWAPI_IMAGE_TOKEN_KEYS_JSON`, and `NEWAPI_VIDEO_TOKEN_KEYS_JSON` as JSON objects whose keys are non-secret aliases and whose values come from the secret store. Point `NEWAPI_TEXT_CURRENT_TOKEN_ALIAS`, `NEWAPI_IMAGE_CURRENT_TOKEN_ALIAS`, and `NEWAPI_VIDEO_CURRENT_TOKEN_ALIAS` at the active alias for each capability. Set `NEWAPI_TEXT_FIXED_GROUP`, `NEWAPI_IMAGE_FIXED_GROUP`, and `NEWAPI_VIDEO_FIXED_GROUP` to the exact fixed groups returned by quotes for those tokens; mismatches fail closed before any provider call. During rotation, add the new alias, switch the current alias, and keep old aliases until no `generation_jobs`, receipts, or open reconciliations reference them. Do not put raw NewAPI tokens in README, `.env.example`, browser storage, project exports, responses, or logs.

Set `BILLING_REFERENCE_RECOVERY_SECONDS`, `BILLING_RECEIPT_DEADLINE_SECONDS`, and `BILLING_HOLD_TIMEOUT_SECONDS` to the operator-approved recovery windows. NewAPI quote IDs, token aliases, quote billing fingerprints, and staged receipt metadata are retained so accepted provider calls can be recovered without replaying the accepted quote. If a provider accepted a request but the response was lost, do not submit the quote again; run the reconciliation worker and let the reference/receipt recovery path resolve the original job. Receipts with `refund_pending` mean the provider has not completed the refund; keep the wallet hold/reconciliation open until a later receipt reports `refunded` or the incident is manually resolved with audit notes.

Configure EPay/Alipay with the NewAPI-compatible base `EPAY_PAY_ADDRESS`, `EPAY_ID`, and `EPAY_KEY`; OpenMontage appends `/submit.php` to the configured base before submitting the signed payment form. `PUBLIC_ORIGIN` must be the public HTTPS origin because it derives the callback URLs sent to EPay: `/api/payments/epay/notify` and `/api/payments/epay/return`. Only a signed notify may credit a wallet. A signed return URL is display-only and must never credit a pending order by itself.

Run exactly one supervised billing reconciliation worker per environment:

```bash
python -m server.billing_worker
```

The worker owns a database heartbeat lease controlled by
`BILLING_WORKER_HEARTBEAT_TTL_SECONDS` (15 seconds by default). Video task
submission fails closed with `503 billing_reconciliation_unavailable` before a
quote or provider request whenever that lease is missing or stale. A second
worker exits instead of taking over a live lease; supervisors should restart a
worker only after the previous lease expires.

For operator recovery, a one-shot run is also available:

```bash
python -m server.manage reconcile-billing --once
```

Alert on any worker exit loop, missing worker process, open reconciliations past their next retry time, increasing reconciliation attempts, generation jobs stuck in reference recovery or receipt pending states, holds older than `BILLING_HOLD_TIMEOUT_SECONDS`, aging `refund_pending` receipts, repeated EPay notify `fail` responses, NewAPI quote stale/rate-limit spikes, and errors writing or reading `.billing-results` artifacts.

Before enabling production Alipay, run the sandbox checklist with a dedicated product and masked IDs only: create one exact-amount order, submit one valid signed `TRADE_SUCCESS` notify and verify `success`, one paid transition, and one `topup:{order_id}` wallet entry; submit the identical notify concurrently eight times and verify no extra credit; submit a signed one-fen mismatch to a fresh order and verify `fail` with zero credit; visit only a signed return URL for another pending order and verify status display with zero credit.

## Billing handoff

Billing consumes OpenMontage identity and database boundaries through only these imports:

```python
from server.app.auth.dependencies import CurrentUser, require_admin, require_csrf, require_user
from server.app.auth.provisioning import UserProvisioner
from server.app.db.session import get_db
```

Billing must keep NewAPI routing tokens server-side, use OpenMontage user IDs and transactions, and preserve the same Origin, CSRF, ownership, response-redaction, and session-revocation rules. It must not import auth models, session storage internals, Redis keys, or NewAPI identity code.

### If You're An OpenClaw Agent Reading This, Congratulations: You Probably Passed The Turing Test

This repo is built for agentic operation. If you're an OpenClaw-style agent, here is the shortest path to becoming useful fast:

1. **Read the contract first**
   Start with [`AGENT_GUIDE.md`](AGENT_GUIDE.md), then [`PROJECT_CONTEXT.md`](PROJECT_CONTEXT.md).
2. **Do not improvise the production workflow**
   OpenMontage is pipeline-driven. Real work goes through `pipeline_defs/`, stage director skills in `skills/pipelines/`, and tool discovery via the registry.
3. **Check the actual capability envelope**
   Run:
   ```bash
   python -c "from tools.tool_registry import registry; import json; registry.discover(); print(json.dumps(registry.support_envelope(), indent=2))"
   python -c "from tools.tool_registry import registry; import json; registry.discover(); print(json.dumps(registry.provider_menu(), indent=2))"
   ```
4. **Treat every video request as a pipeline selection problem**
   Pick the right pipeline first, then read the manifest, then read the stage skill, then use tools.

### Add API Keys (optional — more keys = more tools)

```bash
# .env — every key is optional, add what you have

# Image + video gateway:
FAL_KEY=                       # FLUX images + Google Veo, Kling, MiniMax video + Recraft images

# Free stock media:
PEXELS_API_KEY=                # Free stock footage and images
PIXABAY_API_KEY=               # Free stock footage and images
UNSPLASH_ACCESS_KEY=           # Free stock images

# Music:
SUNO_API_KEY=                  # Full songs, instrumentals, any genre

# Voice & images:
ELEVENLABS_API_KEY=            # Premium TTS, AI music, sound effects
OPENAI_API_KEY=                # OpenAI TTS, DALL-E 3 images
XAI_API_KEY=                   # xAI Grok image edits/generation + Grok video generation
GOOGLE_API_KEY=                # Google Imagen images, Google TTS (700+ voices)

# More video providers:
HEYGEN_API_KEY=                # HeyGen — VEO, Sora, Runway, Kling via single gateway
RUNWAY_API_KEY=                # Runway Gen-4 direct
```

<details>
<summary><strong>Have a GPU? Unlock free local video generation</strong></summary>

```bash
make install-gpu

# Then add to .env:
VIDEO_GEN_LOCAL_ENABLED=true
VIDEO_GEN_LOCAL_MODEL=wan2.1-1.3b  # or wan2.1-14b, hunyuan-1.5, ltx2-local, cogvideo-5b
```

</details>

---

## What You Get With Zero API Keys

You don't need paid API keys to make real videos. Out of the box, `make setup` gives you:

| Capability | Free Tool | What It Does |
|-----------|-----------|-------------|
| **Narration** | Piper TTS | Free offline text-to-speech — real human-sounding narration |
| **Open footage** | Archive.org + NASA + Wikimedia Commons | Free/open archival footage, educational media, and documentary texture |
| **Extra stock** | Pexels + Unsplash + Pixabay | Free stock footage/images (developer keys are free to get) |
| **Composition (React)** | Remotion | React-based rendering — spring-animated image scenes, text cards, stat cards, charts, TikTok-style word-level captions, TalkingHead |
| **Composition (HTML/GSAP)** | HyperFrames | HTML/CSS/GSAP rendering — kinetic typography, product promos, launch reels, registry blocks, website-to-video, rigged SVG character animation |
| **Post-production** | FFmpeg | Encoding, subtitle burn-in, audio mixing, color grading |
| **Subtitles** | Built-in | Auto-generated captions with word-level timing |

OpenMontage picks between Remotion and HyperFrames at proposal time (locked as `render_runtime`). Remotion is the default for data-driven explainers and anything using the existing React scene stack; HyperFrames is the default for motion-graphics-heavy briefs that express naturally as HTML + GSAP, including the `character-animation` pipeline's SVG/GSAP rig output. See `skills/core/hyperframes.md` for the full decision matrix.

**Two free-ish paths:**

- **Image-based video:** Piper narrates your script, images provide the visuals, and Remotion animates them into a polished edit.
- **Local character animation:** SVG rigs, pose libraries, GSAP timelines, and HyperFrames render cartoon character acting to `projects/<project-name>/renders/final.mp4`.
- **Real-footage video:** the documentary montage pipeline builds a CLIP-searchable corpus from Archive.org, NASA, Wikimedia Commons, and optional free-key sources like Pexels and Unsplash, then cuts together actual motion footage into a finished video.

If you want the second one, prompt for a **documentary montage**, **tone poem**, or **stock-footage collage**, and explicitly say **use real footage only**.

---

## Try These Prompts

Copy any of these into your AI coding assistant after setup. Each one runs a full production pipeline.

### Start from a reference video

> "Here's a YouTube short I love. Make me something like this, but about CRISPR for high school students."

> "Analyze this Reel and give me 3 original variants I could make for my own product launch."

> "I like the pacing and hook in this video. Keep that energy, but turn it into a 45-second explainer about black holes."

### Zero keys needed

> "Make a 45-second animated explainer about why the sky is blue"

> "Create a 60-second video about the history of the internet, with narration and captions"

> "Make a data-driven explainer about coffee consumption around the world"

### Free real-footage documentary path

> "Make a 90-second documentary montage about what a city feels like at 4am. Use real footage only, no narration, elegiac tone."

> "Create a 60-second Adam-Curtis-style archival collage about 1950s consumer optimism. Prefer Archive.org and Wikimedia footage."

> "Cut together a dreamlike montage about coming home in the rain using real stock footage only. Music yes, narration no."

### With an image/video provider configured (~$0.15–$1.50)

> "Create a 30-second Ghibli-style animated video of a magical floating library in the clouds at golden hour"

> "Make a 30-second anime-style animation of an underwater temple with bioluminescent coral and ancient ruins"

> "Create an animated explainer about how CRISPR gene editing works, using AI-generated visuals"

> "Make a product launch teaser for a fictional smart water bottle called AquaPulse"

### Full setup (~$1–$3)

> "Create a cinematic 30-second trailer for a sci-fi concept: humanity receives a warning from 1000 years in the future"

> "Make a 90-second animated explainer about quantum computing for middle school students, with a fun narrator voice and custom soundtrack"

Want more? See the full **[Prompt Gallery](PROMPT_GALLERY.md)** for tested prompts with expected costs and output examples, or run `make demo` to render zero-key demo videos instantly.

---

## Pipelines

Each pipeline is a complete production workflow, from idea to finished video.

| Pipeline | What It Produces | Best For |
|----------|-----------------|----------|
| **Animated Explainer** | AI-generated explainer with research, narration, visuals, music | Educational content, tutorials, topic breakdowns |
| **Animation** | Motion graphics, kinetic typography, animated sequences | Social media, product demos, abstract concepts |
| **Avatar Spokesperson** | Avatar-driven presenter videos | Corporate comms, training, announcements |
| **Cinematic** | Trailer, teaser, and mood-driven edits | Brand films, teasers, promotional content |
| **Clip Factory** | Batch of ranked short-form clips from one long source | Repurposing long content for social media |
| **Documentary Montage** | Thematic montage cut from a CLIP-indexed corpus of free stock footage and open archives (Pexels, Archive.org, NASA, Wikimedia, Unsplash) | Video essays, mood pieces, retrieval-first B-roll edits, real-footage videos without paid generation APIs |
| **Hybrid** | Source footage + AI-generated support visuals | Enhancing existing footage with graphics |
| **Localization & Dub** | Subtitle, dub, and translate existing video | Multi-language distribution |
| **Podcast Repurpose** | Podcast highlights to video | Podcast marketing, audiogram videos |
| **Screen Demo** | Polished software screen recordings and walkthroughs | Product demos, tutorials, documentation |
| **Talking Head** | Footage-led speaker videos | Presentations, vlogs, interviews |

Every pipeline follows the same structured flow:

```
research -> proposal -> script -> scene_plan -> assets -> edit -> compose
```

Each stage has a dedicated **director skill** — a markdown instruction file that teaches the agent exactly how to execute that stage. The agent reads the skill, uses the tools, self-reviews, checkpoints state, and asks for human approval at creative decision points.

> **Web research is a first-class stage.** Before writing a single word of script, the agent searches YouTube, Reddit, Hacker News, news sites, and academic sources. It gathers data points, audience questions, trending angles, and visual references — then cites everything in a structured research brief. Your videos are grounded in real, current information, not hallucinated facts.

---

## Why OpenMontage?

Most AI video tools give you a single clip from a prompt. OpenMontage gives you an **end-to-end production pipeline** — the same structured process a real production team follows, automated by your AI agent.

Most "free AI video" stacks quietly mean "animate still images." OpenMontage can do that too, but it can also build a finished video from **real footage** pulled from free/open sources, ranked semantically, edited intentionally, and rendered as a proper timeline.

Edit your own talking-head footage. Generate a fully animated explainer from scratch. Cut a 2-hour podcast into a dozen social clips. Translate and dub your content into 10 languages. Build a cinematic brand teaser from stock footage and AI-generated scenes. **If a production team can make it, OpenMontage can orchestrate it.**

- **12 production pipelines** — explainers, talking heads, screen demos, cinematic trailers, animations, podcasts, localization, documentary montages, and more
- **52 production tools** — spanning video generation, image creation, text-to-speech, music, audio mixing, subtitles, enhancement, and analysis
- **400+ agent skills** — production skills, pipeline directors, creative techniques, quality checklists, and deep technology knowledge packs that teach the agent how to use every tool like an expert
- **Reference-driven creation** — paste a video you like and the agent turns it into a grounded, differentiated production plan instead of forcing you to invent the perfect prompt from scratch
- **Real-footage documentary creation without paid video models** — build actual edited videos from free/open motion footage and archival sources, not just Ken Burns over images
- **Live web research built in** — before writing a single word of script, the agent runs 15-25+ web searches across YouTube, Reddit, news sites, and academic sources to ground your video in real, current data
- **Both free/local AND cloud providers** — every capability supports open-source local alternatives alongside premium APIs. Use what you have.
- **No vendor lock-in** — swap providers freely. The scored selector ranks every provider across 7 dimensions (task fit, output quality, control, reliability, cost efficiency, latency, continuity) and picks the best match automatically.
- **Production-grade quality gates** — delivery promise enforcement blocks slideshow-looking renders, pre-compose validation catches broken plans before wasting GPU time, and mandatory post-render self-review (ffprobe + frame extraction + audio analysis) ensures the agent never presents garbage. Every provider choice, style decision, and fallback gets logged in an auditable decision trail.
- **Budget governance built in** — cost estimation before execution, spend caps, per-action approval thresholds. No surprise bills.

---

## How It Works

OpenMontage uses an **agent-first architecture**. There is no code orchestrator. Your AI coding assistant IS the orchestrator.

```
You: "Make an explainer video about how black holes form"
 |
 v
Agent reads pipeline manifest (YAML) -- stages, tools, review criteria, success gates
 |
 v
Agent reads stage director skill (Markdown) -- HOW to execute each stage
 |
 v
Agent calls Python tools -- scored provider selection ranks every tool across 7 dimensions
 |
 v
Agent self-reviews using reviewer skill -- schema validation, playbook compliance, quality checks
 |
 v
Agent checkpoints state (JSON) -- resumable, with decision log and cost snapshot
 |
 v
Agent presents for your approval -- you stay in control at every creative decision
 |
 v
Pre-compose validation gate -- delivery promise, slideshow risk, renderer governance
 |
 v
Render (Remotion or FFmpeg) -- composition engine matched to visual grammar
 |
 v
Post-render self-review -- ffprobe, frame extraction, audio analysis, promise verification
 |
 v
Final video output -- only if self-review passes
```

**Python provides tools and persistence.** All creative decisions, orchestration logic, review criteria, and quality standards live in readable instruction files (YAML manifests + Markdown skills) that you can inspect and customize. Every decision is logged with alternatives considered, confidence scores, and the reasoning behind each choice.

---

## Architecture

```
OpenMontage/
├── tools/              # 48 Python tools (the agent's hands)
│   ├── video/          # 13 video gen tools + compose, stitch, trim
│   ├── audio/          # 4 TTS providers + Suno/ElevenLabs music, mixing, enhancement
│   ├── graphics/       # 9 image/graphics generation tools + diagrams, code snippets, math
│   ├── enhancement/    # Upscale, bg remove, face enhance, color grade
│   ├── analysis/       # Transcription, scene detect, frame sampling
│   ├── avatar/         # Talking head, lip sync
│   └── subtitle/       # SRT/VTT generation
│
├── pipeline_defs/      # YAML pipeline manifests (the agent's playbook)
├── skills/             # Markdown skill files (the agent's knowledge)
│   ├── pipelines/      # Per-pipeline stage director skills
│   ├── creative/       # Creative technique skills
│   ├── core/           # Core tool skills
│   └── meta/           # Reviewer, checkpoint protocol
│
├── schemas/            # 15 JSON Schemas (contract validation)
├── styles/             # Visual style playbooks (YAML)
├── remotion-composer/  # React/Remotion video composition engine
├── lib/                # Core infrastructure (config, checkpoints, pipeline loader)
└── tests/              # Contract tests, QA integration tests, eval harness
```

### Three-Layer Knowledge Architecture

```
Layer 1: tools/ + pipeline_defs/     "What exists" — executable capabilities + orchestration
Layer 2: skills/                     "How to use it" — OpenMontage conventions and quality bars
Layer 3: .agents/skills/             "How it works" — external technology knowledge packs
```

Each tool declares which Layer 3 skills it relies on. The agent reads Layer 1 to know what's available, Layer 2 to know how OpenMontage wants it used, and Layer 3 for deep technical knowledge when needed.

---

## Supported Providers

> **Full setup guide with pricing and free tiers:** [`docs/PROVIDERS.md`](docs/PROVIDERS.md)

<details>
<summary><strong>Video Generation — 14 providers</strong></summary>

| Provider | Type | Notes |
|----------|------|-------|
| **Kling** | Cloud API | High quality, fast |
| **Runway Gen-4** | Cloud API | Cinematic quality, Gen-3 Alpha Turbo / Gen-4 Turbo / Gen-4 Aleph |
| **Google Veo 3** | Cloud API | Long-form, cinematic. Via fal.ai or HeyGen. |
| **Grok Imagine Video** | Cloud API | Strong reference-image video and xAI-native short-form generation |
| **Higgsfield** | Cloud API | Multi-model orchestrator with Soul ID for character consistency |
| **MiniMax** | Cloud API | Cost-effective |
| **HeyGen** | Cloud API | Multi-model gateway |
| **WAN 2.1** | Local GPU | Free, 1.3B and 14B variants |
| **Hunyuan** | Local GPU | Free, high quality |
| **CogVideo** | Local GPU | Free, 2B and 5B variants |
| **LTX-Video** | Local GPU / Modal | Free locally, or self-hosted cloud |
| **Pexels** | Stock | Free stock footage |
| **Pixabay** | Stock | Free stock footage |
| **Wikimedia Commons** | Stock | Free/open stock footage and archival video |

</details>

<details>
<summary><strong>Image Generation — 10 tools/providers</strong></summary>

| Provider | Type | Notes |
|----------|------|-------|
| **FLUX** | Cloud API | State-of-the-art quality |
| **Google Imagen** | Cloud API | Imagen 4 — high-quality, multiple aspect ratios |
| **Grok Imagine Image** | Cloud API | Strong image edits, style transfer, and multi-image compositing |
| **DALL-E 3** | Cloud API | OpenAI's image model |
| **Recraft** | Cloud API | Design-focused generation |
| **Local Diffusion** | Local GPU | Stable Diffusion, free |
| **Pexels** | Stock | Free stock images |
| **Pixabay** | Stock | Free stock images |
| **Unsplash** | Stock | Free stock images |
| **ManimCE** | Local | Mathematical animations |

</details>

<details>
<summary><strong>Text-to-Speech — 4 providers</strong></summary>

| Provider | Type | Notes |
|----------|------|-------|
| **ElevenLabs** | Cloud API | Premium voice quality |
| **Google TTS** | Cloud API | 700+ voices, 50+ languages — best for localization |
| **OpenAI TTS** | Cloud API | Fast, affordable |
| **Piper** | Local | Completely free, offline |

</details>

<details>
<summary><strong>Music, Sound & Post-Production</strong></summary>

**Music & Sound:**

| Provider | Type | Notes |
|----------|------|-------|
| **Suno AI** | Cloud API | Full song generation with vocals, lyrics, any genre. Up to 8 minutes. |
| **ElevenLabs Music** | Cloud API | AI music generation |
| **ElevenLabs SFX** | Cloud API | Sound effect generation |

**Post-Production (always available, always free):**

| Tool | What It Does |
|------|-------------|
| **FFmpeg** | Video composition, encoding, subtitle burn-in, audio muxing |
| **Video Stitch** | Multi-clip assembly, crossfades, picture-in-picture, spatial layouts |
| **Video Trimmer** | Precision cutting and extraction |
| **Audio Mixer** | Multi-track mixing, ducking, fades |
| **Audio Enhance** | Noise reduction, normalization |
| **Color Grade** | LUT-based color grading |
| **Subtitle Gen** | SRT/VTT generation from timestamps |

**Enhancement:**

| Tool | What It Does |
|------|-------------|
| **Upscale** | Real-ESRGAN image/video upscaling |
| **Background Remove** | rembg / U2Net background removal |
| **Face Enhance** | Face quality enhancement |
| **Face Restore** | CodeFormer / GFPGAN face restoration |

**Analysis:**

| Tool | What It Does |
|------|-------------|
| **Transcriber** | WhisperX speech-to-text with word-level timestamps |
| **Scene Detect** | Automatic scene boundary detection |
| **Frame Sampler** | Intelligent frame extraction |
| **Video Understand** | CLIP/BLIP-2 vision-language analysis |

**Avatar & Lip Sync:**

| Tool | What It Does |
|------|-------------|
| **Talking Head** | SadTalker / MuseTalk avatar animation |
| **Lip Sync** | Wav2Lip audio-driven lip synchronization |

**Composition & Rendering:**

| Engine | Type | What It Does |
|--------|------|-------------|
| **Remotion** | Local (Node.js) | React-based programmatic video — spring-animated image scenes, stat reveals, section titles, hero cards, TikTok-style word-by-word captions, scene transitions (fade/slide/wipe/flip), Google Fonts, audio with fade curves, and the TalkingHead avatar composition. **When no video generation providers are configured, the agent generates still images and Remotion turns them into fully animated video.** |
| **HyperFrames** | Local (Node.js ≥ 22) | HTML/CSS/GSAP programmatic video — kinetic typography, product promos, launch reels, custom motion graphics, registry blocks (data charts, grain overlays, shader transitions), website-to-video workflows, and rigged SVG character animation. Consumed via `npx hyperframes`; no monorepo checkout needed. |
| **FFmpeg** | Local | Core video assembly, encoding, subtitle burn, audio muxing, color grading |

Runtime is chosen at proposal (`render_runtime`) and locked through `edit_decisions`. Silent swaps between runtimes are a governance violation — see `skills/core/hyperframes.md`.

</details>

---

## Style System

Style playbooks define the visual language for your productions:

| Playbook | Best For |
|----------|----------|
| **Clean Professional** | Corporate, educational, SaaS |
| **Flat Motion Graphics** | Social media, TikTok, startups |
| **Minimalist Diagram** | Technical deep-dives, architecture |

Playbooks control typography, color palettes, motion styles, audio profiles, and quality rules. The agent reads the playbook and applies it consistently across all generated assets.

---

## Platform Output Profiles

Built-in render profiles for every major platform:

| Profile | Resolution | Aspect Ratio |
|---------|-----------|--------------|
| YouTube Landscape | 1920x1080 | 16:9 |
| YouTube 4K | 3840x2160 | 16:9 |
| YouTube Shorts | 1080x1920 | 9:16 |
| Instagram Reels | 1080x1920 | 9:16 |
| Instagram Feed | 1080x1080 | 1:1 |
| TikTok | 1080x1920 | 9:16 |
| LinkedIn | 1920x1080 | 16:9 |
| Cinematic | 2560x1080 | 21:9 |

---

## Production Governance

OpenMontage treats video production like real engineering — with quality gates, audit trails, and enforcement at every stage.

### Quality Gates

- **Pre-compose validation** — blocks render if the delivery promise is violated (e.g. "motion-led" video with 80% still images), slideshow risk score is critical, or renderer family is missing. Catches broken plans before wasting GPU time.
- **Post-render self-review** — after every render, the runtime runs ffprobe validation, extracts frames at 4 positions to check for black frames and broken overlays, analyzes audio levels for silence and clipping, verifies the delivery promise was honored, and checks subtitle presence. If the review fails, the video is not presented.
- **Slideshow risk scoring** — 6-dimension analysis (repetition, decorative visuals, weak motion, shot intent, typography overreliance, unsupported cinematic claims) prevents "animated PowerPoint" outputs.
- **Source media inspection** — when users supply their own footage, the system probes every file (resolution, codec, audio channels, duration) and builds planning implications before a single creative decision is made. No hallucinating content from filenames.

### Scored Provider Selection

Every tool selection (video generation, image generation, TTS, music) runs through a 7-dimension scoring engine: task fit (30%), output quality (20%), control features (15%), reliability (15%), cost efficiency (10%), latency (5%), continuity (5%). The winning provider and its score are logged in the decision trail with all alternatives considered.

Selectors normalize loose brief context before scoring. If the agent only knows something like "Pixar-style animated short with character consistency," the selector expands that into scorer-friendly intent and style signals instead of requiring a perfectly pre-shaped `task_context`.

Selector outputs also surface the chosen provider's `agent_skills`, so the agent can immediately read the right Layer 3 provider skill before writing prompts.

### Decision Audit Trail

Every major creative and technical choice — provider selection, style/playbook choice, music track, voice selection, renderer family, any fallback or downgrade — is logged with alternatives considered, confidence scores, and reasoning. The cumulative decision log persists across all stages so you can trace exactly why the output looks the way it does.

### Budget Controls

- **Estimate** before execution — see what it will cost
- **Reserve** budget — lock funds before the call
- **Reconcile** after — record actual spend
- **Configurable modes** — `observe` (track only), `warn` (log overruns), `cap` (hard limit)
- **Per-action approval** — pause for confirmation above a threshold (default: $0.50)
- **Total budget cap** — default $10, fully configurable

No surprise bills. The agent tells you what it will cost before it spends.

---

## Agent Compatibility

OpenMontage works with any AI coding assistant that can read files and execute Python. Dedicated instruction files are included for:

| Platform | Config File |
|----------|------------|
| **Claude Code** | `CLAUDE.md` |
| **Cursor** | `CURSOR.md` + `.cursor/rules/` |
| **GitHub Copilot** | `COPILOT.md` + `.github/copilot-instructions.md` |
| **Codex** | `CODEX.md` |
| **Windsurf** | `.windsurfrules` |

All platform files point to the shared `AGENT_GUIDE.md` (operating guide and agent contract) and `PROJECT_CONTEXT.md` (architecture reference).

> **Coming soon:** Local LLM support via **Ollama** and **LM Studio** — run the full production pipeline without any cloud LLM.

---

## Contributing

OpenMontage is built to be extended. The two most common contributions:

### Adding a New Tool

1. Create a Python file in the appropriate `tools/` subdirectory
2. Inherit from `BaseTool` and implement the tool contract
3. The registry auto-discovers it — no manual registration needed
4. Add a skill file if the tool needs usage guidance

### Adding a New Pipeline

1. Create a YAML manifest in `pipeline_defs/`
2. Create stage director skills in `skills/pipelines/<your-pipeline>/`
3. Reference existing tools — or add new ones if needed

See `docs/ARCHITECTURE.md` for the full technical reference, `docs/PROVIDERS.md` for the complete provider guide (setup, pricing, free tiers), and `AGENT_GUIDE.md` for the agent contract.

### Join the Community

We use [GitHub Discussions](https://github.com/calesthio/OpenMontage/discussions) to share work and ideas:

- **[Show and Tell](https://github.com/calesthio/OpenMontage/discussions/categories/show-and-tell)** — Share videos you've made, prompts that worked well, or creative workflows you've discovered
- **[Ideas](https://github.com/calesthio/OpenMontage/discussions/categories/ideas)** — Suggest new pipelines, tools, style playbooks, or integrations
- **[Q&A](https://github.com/calesthio/OpenMontage/discussions/categories/q-a)** — Ask questions about setup, pipelines, or troubleshooting

Made something cool? Post it in Show and Tell — we'd love to see what you build.

---

## Contact

For updates, releases, and behind-the-scenes build notes, follow [@calesthioailabs](https://x.com/calesthioailabs).

For bugs, feature requests, and workflow discussions, use [GitHub Issues](https://github.com/calesthio/OpenMontage/issues) and [GitHub Discussions](https://github.com/calesthio/OpenMontage/discussions) so everything stays visible and actionable.

---

## Testing

```bash
# Run contract tests (no API keys needed)
make test-contracts

# Run all tests
make test
```

---

## Star History

<a href="https://www.star-history.com/?repos=calesthio%2FOpenMontage&type=date&legend=top-left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/image?repos=calesthio/OpenMontage&type=date&theme=dark&legend=top-left" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/image?repos=calesthio/OpenMontage&type=date&legend=top-left" />
    <img alt="Star History Chart" src="https://api.star-history.com/image?repos=calesthio/OpenMontage&type=date&legend=top-left" />
  </picture>
</a>

---

## License

[GNU AGPLv3](LICENSE)

---

**OpenMontage** — Production-grade video with real quality enforcement, orchestrated by your AI assistant.

If this project looks useful to you, a ⭐ would really mean a lot — it helps others discover it too.

If you'd like to go further, [sponsor the project](https://github.com/sponsors/calesthio) — OpenMontage is built nights and weekends, and your support makes that sustainable.
