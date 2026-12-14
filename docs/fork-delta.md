# Fork delta — Gradient open-webui vs. upstream

**Scope.** Seeded 2026-08-11 at the NEO pilot wrap-up. This is *not* the complete
delta: the fork is hundreds of commits ahead of upstream and a full reconstruction
was never attempted. What is captured here is (a) the major standing divergences
that a reader must know before touching this repo, and (b) the NEO-era changes on
`merge/neo-to-dev`. The file grows opportunistically — when you touch a divergence
that has no entry, add one; when you change a gate, fix the entry. Per the
Gradient doc strategy (soev-wiki-docs repo, `docs/internal/guidelines/engineering/repo-docs.md`), this is the OWUI
fork's special-case doc: every divergence from upstream + why.

**Convention.** Gradient code is marked `[Gradient]` in comments throughout the
tree; `grep -rn '\[Gradient\]'` is the mechanical index this file summarizes.
Each entry states what diverges, why, how it is gated, and the key files.

---

## Model request bodies for the security derivation

Phase 4a declares permissive request shapes for 25 model-invoking operations in
`backend/open_webui/main.py`, `backend/open_webui/routers/tasks.py`,
`backend/open_webui/routers/ollama.py`, and `backend/open_webui/routers/openai.py`.
Their signatures use dependencies in the fork-owned
`backend/open_webui/services/model_request_bodies.py`. Each dependency accepts a
typed body parameter and returns the cached raw JSON, preserving extras, omitted
fields, and internal dictionary callers without changing handler logic.

The models expose message text, multimodal content, tool descriptions and calls,
task prompts and responses, completion prompts, and embedding inputs to the
fork's OpenAPI security gate. All declared fields are optional and all models
allow extras. Arbitrary vendor keys and tool JSON schemas remain accepted but
cannot be enumerated by the derivation. This integration is fork-local because
upstream does not consume the fork's derived attack surface; no upstream PR has
been opened. The changes are unconditional on these routes.

Vendor payload controls passed on all 25 original handlers before typing and
again afterwards. Arrays, strings, numbers, booleans, and null already returned
pre-handler 422 responses on all 25 original `dict` parameters; those controls
remain unchanged. The generated surface grows from 205 routes / 810 strings to
230 routes / 2525 strings. Exactly 25 derivation waivers are removed, leaving
27 JSON write bodies for Phase 4b, one JSON read body, and seven multipart bodies.

## Agent API integration (chat routed to an external agent service)

Chat completions bypass OWUI's built-in web search / RAG / LLM orchestration and
are routed to the soev agent service instead — the agent is a complete
orchestrator that executes its own tools server-side. Why: OWUI is the UI and
auth boundary; retrieval and agentic control flow belong in soev-agents, not in
a fork of a chat frontend.

Gated by `AGENT_API_ENABLED` (`backend/open_webui/env.py:1007`, default `False`;
Helm `openWebui.config.agentApiEnabled`, default `"false"`). With the flag on,
every chat turn takes the agent route; otherwise the stock route.
`backend/open_webui/utils/agent_routing.py:agent_owns_tool_execution` keeps the
tool-loop decision isolated from upstream code.
`backend/open_webui/utils/agent.py:call_agent_api` sends the admin-selected agent
(`agent_api.selected_agent`) and the picked model, and always calls
`utils/agent_v2.py`, which owns server threads and streamed events. The v1 agent
picker is removed, and migration `ee54ed095346` drops the `agent_config` table
with its `access_grant` rows. Stale `chat.meta.agent_id` values stay and are
ignored. A rollback to v1 redeploys the previous image set and restores the
database backup.

D-Runtime keeps upstream's sub-agents, tool approval, ask-user, timers, and
automations out of agent-routed turns. The agent still owns tool execution and
the post-tool continuation loop. The model editor hides the subagents builtin
unconditionally because `/api/config` exposes no subagents feature flag; memory
capabilities and tools use upstream's `enable_memories` flag.

## Composer model selector

The v0.11.3 merge moves the model selector from the navbar into the composer's
right slot (Q7); it renders whenever there is anything to pick. The v1 agent
picker that could take this slot (`AgentSelector`, `FEATURE_AGENT_PICKER`) is
removed.

The selector's list excludes assistants (models carrying `info.base_model_id`)
unless one is currently selected, so the trigger can still name an assistant-bound
chat. Assistants are reached from the sidebar pins (`visiblePinnedAgents`) and the
AI-assistants workspace instead; the workspace is therefore the only pin surface
for them. The list is not gated on a minimum model count: on a single-model tenant
the selector still carries model info, set-as-default and the pin toggle.

The navbar keeps upstream's title block. The admin tab `external-agents` is shown
when `AGENT_API_ENABLED` (Helm `agentApiEnabled`) is on, through
`src/lib/utils/features.ts:isAdminSettingsTabEnabled`.

## Two-menu composer and retired input pins

The fork previously combined attachments and capability switches in one
`InputMenu`, with a user-pinned `pinnedInputItems` rail. Q6 adopts upstream's
two-menu toolbar: `MessageInput/InputMenu.svelte` hosts attachments and
`MessageInput/IntegrationsMenu.svelte` hosts capability switches; active
capabilities appear as echo chips. Why: follow upstream's maintained composer
structure while retaining Document Writer, strict data separation, the interview
chat's `restrictTo` allowlist, and web-search/image-generation mutual exclusion.
`FEATURE_INPUT_MENU` gates both menus. Pin buttons and the pinned input rail are
retired; `Settings.pinnedInputItems` remains optional, inert stored data.

The picker-only model-inheritance override is also retired. `Chat.svelte` uses
upstream's one-shot `sessionStorage.selectedModels` read/removal before falling
back to user settings and admin defaults; it was never a session-long default.

## Chat attachments and loading

`MessageInput.svelte` hides per-file retrieval controls with `edit={!agentRouted}`.
Its callers pass `isAgentRouted()`, true whenever the agent API is enabled, as
on the backend. Why: retrieval on an agent turn is owned by the agent.

GRA-184 keeps `skipUpload` conditional on both temporary-chat mode and the agent
API flag: temporary agent chats still upload real attachments. GRA-222 keeps
the `'url'` attachment type in `Chat.svelte`, the globe icon in `FileItem.svelte`,
and the `FEATURE_WEBPAGE_URL`-gated Webpage URL entry in `InputMenu.svelte`.
URL-keyed removal avoids treating distinct URLs as the same unnamed file.
`openWebpageModal` remains exported by InputMenu but has no caller after the
pinned rail's retirement; the menu itself opens the modal.

`Chat.svelte:loadChat` remains abortable and returns `'aborted'`, `'loaded'`, or
`'not_found'`. Why: a stale load must not overwrite the newly selected chat or
trigger the not-found redirect (the #163 chat-state leak fix). Unconditional.

Temporary chats minted by the fork keep `local:<sid>:<uuid>` (GRA-221), giving
each chat a separate agent ledger. Upstream's `temporary:<sid>` is still accepted
for compatibility. `src/lib/utils/index.ts:temporaryChatId`,
`src/lib/utils/chatId.ts`, and `backend/open_webui/utils/chat_id.py` agree on the
two prefixes; backend session recovery takes only the first segment after the
prefix, dropping the UUID. The old backend `chat_ids.py` is retired.

`Commands/Knowledge.svelte` (`#`) now searches knowledge bases only; KB file
search remains in `Commands/AtCommands.svelte` (`@`). This follows upstream's
command split; the knowledge feature gate remains in effect.

## Weaviate multi-tenancy connector

The sole **Weaviate** connector in the fork (upstream's other backends —
chroma, milvus, qdrant, pgvector, … — remain in `retrieval/vector/factory.py`
untouched but unused by soev tenants). Every OWUI logical collection maps into
one of five fixed schema collections (`Knowledge`, `File`, `WebSearch`,
`UserMemory`, `HashBased`) as a native Weaviate **tenant** — one shard and a
dedicated vector index per tenant — plus a standalone non-MT meta collection
`Knowledge_bases`. Why: per-class collections did not scale across tenants; the
legacy per-class connector and its dual-read shim were removed after the
fleet-wide MT migration completed 2026-07.

Because the schema is fixed, every retrievable key must be a declared property:
`_mt_properties()` is the canonical list and `_ensure_declared_properties()`
backfills it onto collections created before a property existed (`source_url`,
`chunk_index`, `bboxes`). `chunk_index` — the position in the final post-split
doc list — is stamped on every ingest so a full document can be reconstructed
from its chunks. Files:
`backend/open_webui/retrieval/vector/dbs/weaviate_multitenancy.py`,
`backend/open_webui/retrieval/vector/dbs/_weaviate_mt_mapping.py`,
`backend/open_webui/routers/retrieval.py` (~1679–1694, the `chunk_index` stamp).
Unconditional for Weaviate tenants; `ENABLE_WEAVIATE_BQ_QUANTIZATION` gates BQ on
the flat collections only.

Q5 ports upstream's `$eq` / `$in` metadata-filter contract into
`weaviate_multitenancy.py` for search, query, and deletion. Why: the builtin
knowledge tool scopes metadata search to accessible KB ids; dropping that filter
would cross ACL boundaries. Unsupported conditions and null values fail closed,
including `hash=None`, instead of issuing an unfiltered query or deletion.
`knowledge_base_id` and `hash` are declared and added to existing schemas, but
schema backfill does not populate old objects: this upgrade requires one-time
re-embed of KB metadata for the builtin knowledge tool. Existing objects need
their `knowledge_base_id` / `hash` values backfilled; until then ACL-filtered
search safely omits metadata without those values.

## Retrieval config carve-out

`backend/open_webui/routers/retrieval.py` retains `RAG_CONFIG_KEYS` and
`get_rag_config_state()` returning a `SimpleNamespace`, plus the trailing optional
`config` argument used by ingestion callers. Q3 adds these 16 missing keys and
matching form fields: `CONTENT_EXTRACTION_SUPPORTED_MEDIA_MIME_TYPES`,
`OPENSERP_BASE_URL`, `TIKA_SERVER_VERSION`, `ENABLE_WEB_SEARCH_CONFIRMATION`,
`WEB_SEARCH_CONFIRMATION_CONTENT`, `EXTERNAL_DOCUMENT_LOADER_HEADERS`,
`LINKUP_API_KEY`, `LINKUP_SEARCH_PARAMS`, `MICROSOFT_WEB_IQ_API_BASE_URL`,
`MICROSOFT_WEB_IQ_API_KEY`, `MICROSOFT_WEB_IQ_LANGUAGE`, `MINERU_FILE_EXTENSIONS`,
`MISTRAL_OCR_USE_BASE64`, `RAG_TOKENIZER_MODEL`, `SERPHOUSE_API_KEY`, and
`SERPHOUSE_DOMAIN`. Why: keep the fork's ingestion contract while restoring the
config surface consumed by upstream additions. Convergence onto upstream's
`RetrievalConfig` is the first post-merge follow-up.

The splitter adopts `TIKTOKEN_DISALLOWED_SPECIAL=()`: text resembling a special
token is treated as ordinary text instead of raising during tokenization.
`RAG_TOKENIZER_MODEL` is persisted and returned through config APIs but remains
inert for splitting; the fork does not adopt upstream's transformers-tokenizer
helpers. Q4 keeps disk reload and single-collection ingestion, without restoring
`file-{id}` reuse or upstream's stored-text vector repair path.

Upstream's `ENABLE_KNOWLEDGE_FILE_RETENTION` is separate from the fork's retention
worker and soft-delete policy. The KB convergence ledger still excludes file
rename, content editing, per-file ellipsis menus, unlink-only deletion,
pending-files polling, and always-on AccessControl.

## Citation bbox highlighting

Chunks ingested through warren's doc pipeline may carry `metadata.bboxes` — a
list of `{page?, x0, y0, x1, y1}` rects in PDF points, top-left origin, 0-based
page. These flow ingest → Weaviate (`bboxes`, a TEXT property holding the JSON
string, because the MT schema is fixed) → citation viewer, which paints exact
rects over the PDF. Why: text matching against the PDF layer is approximate;
geometry from the parser is not.

Files: `backend/open_webui/routers/integrations.py` (~467–480, serializes
`bboxes` on ingest), the `bboxes` property in the Weaviate MT schema,
`src/lib/utils/citationRects.ts` (framework-free parser, unit-tested),
`src/lib/components/chat/Messages/Citations/CitationModal.svelte` →
`src/lib/components/common/PDFViewer.svelte` (rect overlay). Commit `dcebcd312`.
Unconditional when the metadata is present — exact rects beat text matching. The
separate approximate text-match highlighter is Helm
`enableCitationTextHighlight`, default `"false"`.

## Document Writer — rendering from output items

Documents produced by the Document Writer are derived from the message's
**output items** (`open_webui:document`), not from message content. Why: content
is a single text stream, so a document emitted mid-turn was fragile to
reconstruct and could be clobbered by subsequent deltas; output items are
addressable and survive interim prose.

`src/lib/components/chat/Messages/structuredOutput.ts` pre-serializes an
`open_webui:document` item into the `<details type="document">` block the
existing Markdown path (`Markdown/DocumentCard.svelte`) already renders;
`StructuredOutputRenderer.svelte` consumes the result. Backend emission:
`backend/open_webui/utils/middleware.py` (`serialize_output()` and the streaming
branches, ~4066–4230). Commit `0d200a8bf`. Feature itself: Helm
`enableDocumentWriter` (default `"true"`).

Q2 keeps `tag_output_handler('document', DEFAULT_DOCUMENT_WRITER_TAGS, …)` before
upstream's Responses API delta block. At tag boundaries it emits corrected
`response.output_item.added` / `response.output_item.done` items before the new
tail's delta, removing already-streamed partial tags. `structuredOutput.ts`
keeps document `markdown` aligned with text deltas. Agent responses pass through
the same response handler but use `write_document` tool-call markers rendered as
`DocumentCard`; agent routes skip the Document Writer prompt injection and do
not emit `<document>` tags.

`ChatControls.svelte` retains the fork's Document tab in both the desktop
resizable panel and mobile drawer, driven by `documentContents`, `showDocument`,
and `openDocumentTabSignal`. Why: documents remain accessible while prose and
tool output continue. The Document Writer feature gate controls the surface;
the desktop panel starts at 600px and then respects the saved width.

Word download is gated separately by `ENABLE_DOCX_EXPORT`
(`backend/open_webui/config.py`, default `True`; Helm `enableDocxExport`).
It hides every `.docx` button in the UI and returns 403 from `/utils/chat/docx`.
A writer document's Word file is built in the browser (`src/lib/utils/documentDocx.ts`,
`docx` npm package): citations become Word footnotes and only `data:` images are kept,
so model-written documents are never rendered on the server. Its PDF is the browser
print of a sanitised, CSP-locked frame (`documentPrint.ts`) with Inter inlined as a
`data:` font and page numbers in the footer.

## Feedback report → Slack / notification router

An in-app feedback form posts a structured event out of the tenant. Why: pilot
tenants needed a zero-friction path from "this answer was wrong" to the team,
without granting anyone access to the tenant's chat DB.

Gated by `ENABLE_FEEDBACK_REPORTING` (`config.py:2809` area, default `False`).
Two mutually exclusive sinks, not a fallback chain:
`FEEDBACK_REPORT_WEBHOOK_URL` (in-cluster notification router — a URL, not a
secret, so it lives in the ConfigMap) takes precedence, and when it is set the
Slack card is skipped entirely; otherwise `FEEDBACK_REPORT_SLACK_WEBHOOK_URL`
(a secret) receives a Slack card. `FEEDBACK_REPORT_INCLUDE_USER_IDENTITY`
(default `True`) and `FEEDBACK_REPORT_TRACE_URL_TEMPLATE` shape the payload.
Files: `backend/open_webui/routers/feedback_report.py`,
`backend/open_webui/utils/feedback_report.py`,
`src/lib/components/feedback/FeedbackModal.svelte`, `src/lib/apis/feedback/`.

## Sidebar pin pill in the simple assistant editor

A "Keep in Sidebar" / "Hide from Sidebar" toggle inside the simple assistant
editor, writing per-user `settings.pinnedModels` with the same handler shape as
the workspace list's `pinModelHandler`. Why: upstream's only pin surface is the
model selector, which lists no assistants — without this there is no way to
pin an assistant from the simple editor.

Files: `src/lib/components/workspace/Models/SimpleModelEditor.svelte` (sidebar pin handler). Commit `1f61ab3b0`. The simple editor is the only
workspace assistant editor; admin Settings > Models retains the full model editor
for base-model rows.

## Model profiles, hosting, and pinning

The selector's `ModelItem.svelte` keeps two-line rows for the model name,
best-for text, profile meters, hosting information, and data warnings. Why:
tenants need an understandable model choice and visibility into where data is
processed. `MODEL_PROFILES`, `MODEL_HOSTING`, `FEATURE_MODEL_METERS`, and
`ENABLE_DATA_WARNINGS` control the metadata and warnings. `Selector.svelte`
keeps 56px virtual rows, a 28rem panel capped by the viewport, and a slim
right-aligned `ModelProfileLegend` at the top of the list (Q9). Upstream's avatar
and its LICENSE notice remain inside the two-line row (Q8).

`ModelSelector/ModelItemMenu.svelte` and `workspace/Models/ModelMenu.svelte`
use the Q19 pin gate `base_model_id || $pinnedModels.includes(id)`: custom
assistants can be pinned, and already-pinned base models can be unpinned.
The derived `pinnedModels` store honors admin `default_pinned_models` until the
user sets their own list. `visiblePinnedAgents` keeps the sidebar agent-only.
The simple editor's pin pill now reads the same derived store.

## User data export

`chat/Settings/DataControls.svelte` retains the asynchronous GDPR export flow
through `$lib/apis/export` and `backend/open_webui/routers/export.py`. Users
request an archive, receive progress, and download it when ready. Why: data
access includes the fork's user data beyond upstream's chat JSON export.
`ENABLE_DATA_EXPORT` gates the flow; `DATA_EXPORT_RETENTION_HOURS` controls
archive retention.

## Admin settings in the settings modal

Q13 adopts `chat/SettingsModal.svelte` as the host and retires
`admin/Settings.svelte`. The five fork tabs are `cloud-sync`, `email`, `security`,
`acceptance` and `external-agents`, with their existing save behavior (the v1
`agents` tab is removed).
`isAdminSettingsEnabled` / `isAdminSettingsTabEnabled` filter discovery, search,
and deep links; old settings routes redirect through those gates. Why: keep
tenant feature restrictions while following upstream's unified settings host.

The separate `authentication` tab stays hidden (Q14); its settings remain
inlined in General using `AdminSettingSection` / `Row` / `Field`. The upstream
`subagents` tab stays hidden under D-Runtime. Analytics is available to admins
based only on `enable_admin_analytics`, independently of `FEATURE_ADMIN_SETTINGS`
and `FEATURE_ADMIN_SETTINGS_TABS`; it is not constrained by the fork tab allowlist.

---

## CI / image channels

`.github/workflows/docker-build-soev.yaml` builds and pushes the slim image
(linux/amd64 + linux/arm64, to GHCR and optionally Harbor) on pushes to `main`,
`dev`, `test` and on `v*` / `chart-v*` tags. Tags produced per build: the branch
name (`:dev`, `:test`, `:main`), `:git-<sha>`, `v<semver>` for semver tags,
`:latest` on `main` only, and `:<branch>-<sha>-<run_number>` — the last is the
one automation actually tracks, because its run number is monotonic. Chart-only
`chart-v*` tags skip the image build so they cannot overwrite what prod pulls.

`.github/workflows/branch-guard.yaml` enforces the promotion chain: a PR into
`test` must come from `dev`, and a PR into `main` must come from `test`. Any
other source branch fails the check.

Rollout is Flux in `soev-gitops` (`tenants/<provider>/_shared/image-policy-*.yaml`):
dev tenants track `^dev-<sha>-<run>$` numerically ascending, test tenants track
`^test-<sha>-<run>$` the same way, and **prod tenants track the semver policy —
`^v<major>.<minor>.<patch>$`, range `>=1.0.0`** — i.e. prod advances only on an
explicit release tag. `:main` and `:latest` are published by CI but no prod
ImagePolicy follows them.

## onnxruntime wasm copy without vite-plugin-static-copy

Upstream copies `node_modules/onnxruntime-web/dist/*.jsep.*` to `/wasm/` with
`vite-plugin-static-copy`. Every release of that plugin depends on chokidar 3,
which pulls in braces. braces has a high advisory (GHSA-vfj7-8cjw-p6xm) and no
fixed release, so the fork dropped the plugin. The inline `ortWasm()` plugin in
`vite.config.ts` does the same job: in dev it serves the files at `/wasm/`, and
in the client build it emits them to `wasm/`. `src/lib/workers/kokoro.worker.ts`
reads them from there, and the build output is byte-identical. On an upstream
merge, keep `ortWasm()` and do not re-add the plugin to `package.json`. Revisit
once braces ships a fix or the plugin moves off chokidar 3.
---

## Docker build context excludes `.git`

`.dockerignore` excludes `.git` (plus the CI-only `.security-tooling` and `.falco`
checkouts), and `docker-build-soev.yaml` checks out with `persist-credentials: false`.
The frontend build stage does `COPY . .`, and the public `cache-slim-*` registry
cache is written with `mode=max`, so without this the checkout's `.git/config`
(including the job token) ended up in a public cache layer. The SvelteKit
`version.name` in `svelte.config.js` therefore reads `APP_BUILD_HASH` (the commit,
set from `BUILD_HASH` in the Dockerfile) before falling back to `git rev-parse`.

## Fresh OS security fixes on every image build

The Dockerfile's final stage ends its installs with an `apt-get upgrade` layer
behind `ARG APT_UPGRADE_EPOCH`. `docker-build-soev.yaml` (both arch legs) and
the PR scan build in `security.yml` pass `${{ github.run_id }}-${{ github.run_attempt }}`,
so that layer never comes from cache. Why: the `cache-slim-*` registry cache is
written with `mode=max`, so the `apt-get install` layer that holds the Debian
packages was served from cache until the `python:3.11-slim-bookworm` tag moved,
and shipped images missed fixes published in between (CVE-2026-103111,
libpcre2-8-0, failed dev's digest scan). The layer sits after the uv install, so
the dependency layers stay cached. Upstream has no registry cache, so this is
fork-only. `runtime-security.yml` builds the same Dockerfile through compose
without a cache, so its build always runs the layer and needs no epoch.

## Voice gates and dictation hygiene

`FEATURE_VOICE` gates dictation (STT); `FEATURE_VOICE_CALL` and
`FEATURE_READ_ALOUD` are sub-gates for call mode and read-aloud, so a tenant can
offer dictation only. Upstream's per-user `chat.stt` / `chat.tts` / `chat.call`
permissions are bypassed for admins; tenant gates bind admins too. Enforced
server-side in `backend/open_webui/routers/audio.py`: `POST /audio/speech` needs
read-aloud or call mode, `POST /audio/transcriptions` needs `voice` (403
otherwise).

Upstream writes every dictation upload to `CACHE_DIR/audio/transcriptions/`
(plus converted, compressed and chunk copies and a `.json` transcript per engine
call) and never deletes them. The fork's `transcription` route removes every
file named after the upload's uuid (`discard_transcription_files`) as soon as the
text is returned, and on failure too: dictation has no retry, and audio has no
use once it is text. `transcribe()` itself is unchanged, so file-upload
transcription in `routers/files.py` keeps its source file. Tests:
`backend/open_webui/test/apps/test_voice_feature_gates.py`.

## Vergadering (meeting assistant)

A separate "Vergadering" page records a meeting, shows a rough live transcript,
and after stop shows the cleaned, diarized transcript with Samenvatting / Notulen /
Actiepunten. Open WebUI holds UI only: the soev-api meeting agent owns every
meeting (one thread per meeting) and all state. Why fork-only: the agent and its
platform audio live in soev-solutions; upstream has no counterpart (its Notes
recording is unrelated and unchanged).

Gated by `FEATURE_MEETINGS` (`config.py`, default `True`; Helm
`featureMeetings`, default `"False"`; `/api/config` `feature_meetings`) **and**
`meeting` in soev-api `GET /v1/agents` for the caller. Any failure of that check
(soev-api unset or down, agent not allowlisted) hides the entry; the route gate
redirects to `/`. No sharing UI: transcripts stay private, users share by
downloading Markdown, .docx (built in the browser with jszip) or PDF (browser
print via `utils/documentPrint.ts`).

The start form asks the spoken language: detect automatically, Nederlands or
English (`AUTO_LANGUAGE` and `MEETING_LANGUAGES` in `meeting.ts`), and sends it
with `start` (`auto`, `nl` or `en`). It preselects `MEETING_DEFAULT_LANGUAGE`
(`config.py`, default `auto`; Helm `meetingDefaultLanguage`; `/api/config`
`meeting_default_language`); the UI language plays no part, so a UI in any
language never sends its own code. With `auto` the transcription model detects
the language of each recording it gets, and the meeting keeps no language of
its own. A start the agent refuses for its language (soev-api constraint
`chat:language_unsupported`, which the router passes on) shows a translated
message.

`backend/open_webui/routers/meetings.py` (mounted at `/api/v1/meetings` in
`main.py`, since no fork router has a matching prefix) only forwards as the
caller via `identity.build_client()`: audio bytes (64 MiB cap, held in memory,
never written to disk) to `POST /v1/audio`, inputs to the thread routes, and
`GET /{id}` returns `{status, state}` where `state` is the latest `meeting_state`
event payload. Inputs return once soev-api accepts them; the turn runs on and the
page polls. Every route refuses with 403 when the flag is off or the user lacks the
`features.meetings` permission (admins too; default on,
`USER_PERMISSIONS_FEATURES_MEETINGS`), which also hides the page, and 503
without `SOEV_API_URL`.

A recording larger than one upload goes up in pieces (`pieces.ts`, 32 MiB each):
the first as a file of its own, every later one with `?continues=<id of the
first>`, which the router passes on. `finish` lists the pieces in order and the
meeting agent joins them before transcription, so the speech model gets the one
recording and speakers stay the same throughout. A recording resumed after an
interruption is still a recording of its own, with its own speaker numbers.

One recording runs for at most `MEETING_MAX_MINUTES` (`config.py`, default
`120`; Helm `meetingMaxMinutes`; `/api/config` `meeting_max_minutes`). The
recorder warns five minutes before (`limitState` in `recorder.ts`) and at the
limit stops as the stop button does: the recording is sent and transcribed.
Set it within what the tenant's transcription model takes in one call: at the
recorder's 96 kbit/s, 120 minutes are about 86 MB.

Meeting inputs run on the catalog model an admin picks under Admin > Settings >
Meetings (`meetings.model`, PersistentConfig; env `MEETING_MODEL`, Helm
`meetingModel`, default empty). The router sends it as `model` with every input
(`_with_model` in `routers/meetings.py`) while soev-api's catalog still lists it;
empty, or a model the catalog dropped, sends none, so soev-api's chat default
runs. The admin routes are `GET/POST /api/v1/configs/meetings`.

A meeting started without a title gets one from the agent once it is
transcribed (`title_suggested` in the snapshot). soev-api takes a thread's list
title from inputs only, so the meeting page confirms the suggestion with
`set_title`, once, which also clears the marker.

Every meeting is also a Markdown document in its owner's private knowledge
base "Vergaderingen" (`soev/meeting_knowledge.py`; key `owui-meetings-<user id>`,
created as that user like the chat attachments collection, but listed, so the
chat `#` picker and the Knowledge page show it). The document holds the
metadata, the summary, the answers to the user's own prompts (speaker labels
replaced by the names given) and the transcript; one file per meeting
(`uuid5` of user and meeting), so a new version replaces it. `GET
/api/v1/meetings/{id}` submits it in the background once the report is
settled (ready, no turn running, nothing being written) and its text changed;
a version still ingesting is left to finish. Deleting a meeting removes its
document. On unless `MEETING_KNOWLEDGE_SYNC=false` (Helm
`meetingKnowledgeSync`), and only with the knowledge feature; `/api/config`
`meeting_knowledge_sync` tells the meetings page to point there.

Frontend, all fork-owned: `src/routes/(app)/meetings/`,
`src/lib/components/meetings/` (consent and source choice, recorder, view, list,
sidebar entry, export), `src/lib/apis/meetings/`. The list and the meeting
header reuse the Notes list and Notes editor markup; the recorder reuses the
chat dictation pill's look without touching `VoiceRecording.svelte`. Sources:
microphone, a shared Chrome tab, or both mixed through an AudioContext (the
default for online meetings, since tab audio lacks the user's own voice); a
share without an audio track is refused. Live segments are self-contained
recordings cut at the first pause (RMS under an adaptive noise-floor threshold
for 400 ms) after 20 s, at most 45 s, and are sent one at a time, retrying 409s.
Every download starts with the meeting's title, date, start–end time, duration
and speakers. Upstream files touched:
`Sidebar.svelte` (two gated `MeetingsSidebarEntry` mounts and one availability
check), i18n en-US/nl-NL, and the flag plumbing. Tests:
`backend/open_webui/test/apps/test_meetings_router.py`,
`src/lib/components/meetings/meeting.test.ts`.

### Meetings as chat context

"Vergaderingen bijvoegen" in the composer's + menu (and "Chat over deze
vergadering" on a ready meeting) attaches `{type: 'meeting', id, name}` like a
note. Only the reference is stored with the chat. At send time the server reads
the meeting from soev-api as the user (`soev/meetings.py`; soev-api only returns
the caller's own threads) and renders title, date, start–end, duration,
speakers, the clean transcript as timestamped speaker turns, and any summary,
minutes and action items. Nothing is written to OWUI files, storage or the
vector store. Hooks: `retrieval/utils.py` `get_sources_from_items` (direct
model path, `[Gradient]` branch next to `note`) and `utils/agent_v2.py`
`_texts` (v2 agent). The agent's attached texts accept only `note` and `chat`,
so a meeting goes as a `note` text with id `note:meeting-<thread>`; its citation
links to `/meetings/<thread>`. A meeting that is gone or not the user's is
reported to the model as unavailable (direct path) or refuses the turn like a
missing note (agent path). Upstream files touched: `InputMenu.svelte` (menu
item and tab), `FileItem.svelte` (chip icon and label), `Chat.svelte` (the two
attachment type lists). "Chat over deze vergadering" uses the existing new-chat
draft hand-off (`sessionStorage['chat-input']`, restored by `Chat.svelte`).

## Model output never fetches from other hosts on its own

A prompt-injected answer can put chat content into a URL; rendering that URL as an image, video or embed sends it
to its host with no click. Upstream renders external markdown images, `<video>`/`<audio>` sources and arbitrary
`<iframe src>` embeds in every answer. The fork holds them:

- Markdown images (`common/Image.svelte` with `allowExternal`, used by `MarkdownInlineTokens`) from another host
  show a "Load image from {{host}}" button; the click loads it. Our own paths, our origin and `data:` load as
  before. `safeImageUrl.isSafeImageUrl` no longer takes `//host`, `/\host` or paths with tabs/newlines for own
  paths (browsers read those as another host), and `WEBUI_BASE_URL` must be followed by `/`.
- `HTMLToken.svelte`: external `<video>`, `<audio>` and generic `<iframe>` sources wait for a click the same way.
  The YouTube embed (fixed host, 11-character id) is unchanged. Raw HTML tables and Mermaid SVG (`sanitizeSvg`)
  go through `utils/remoteLoads.withoutRemoteLoads`: remote images become their alt text, remote `src`/`href`/
  `poster`/`background`, `srcset` and `ping` go, and CSS `url()`, `@import` and `image-set()` to other hosts are
  removed (escaped CSS that would hide one is dropped whole). Links stay: they go nowhere without a click.
- No switch: upstream has none for markdown images. The path is shared with user messages rendered as markdown,
  which get the same click.
- Not changed: web-search and citation favicons go to `www.google.com/s2/favicons` with the cited domain (Google,
  not the attacker); Artifacts (off by default, `detectArtifacts`) and file HTML previews use upstream's
  `IFRAME_CSP`; the `<file type="html">` embed is an upstream same-origin file page.

Parent-page CSP: `CONTENT_SECURITY_POLICY` (`utils/security_headers.py`, applied to every HTTP response) is
empty by default and stays a tenant choice. A tenant that wants the browser to enforce this too can set
`img-src 'self' data: blob: https://www.gravatar.com https://www.google.com https://*.gstatic.com; media-src 'self' data: blob:`
(external images then stay blocked even after the click). Do not add `script-src`, `connect-src` or
`frame-src` without testing the tenant: srcdoc frames (Artifacts, delivered pages) inherit the page's policy and
need inline scripts, and sign-in, the OneDrive picker and the agent stream need their own hosts.

## Workspace: delivered HTML pages, files and flags

`ENABLE_WORKSPACE`, `FEATURE_WORKSPACE`, `USER_PERMISSIONS_FEATURES_WORKSPACE` and the group permission default
to off: the workspace agent runs model-written code, so a tenant opts in. `workspace.enable` is deployment-authoritative
(`models/config.py:persistent_enabled_for`, like `sync_daemon.*`, `rag.file.*` and `audio.stt.*`): `ENABLE_WORKSPACE`
always wins, a stored value is ignored and never seeded, and there is no admin switch for it. The download route
`/api/v1/chats/{id}/workspace/{element}/{part}` is owner-only, admins included (404 otherwise): it asserts the
owner to the agent, so `ENABLE_ADMIN_CHAT_ACCESS` or a chat share must not reach the owner's files. It is also 404
while the feature flag, `ENABLE_WORKSPACE` or the user's permission is off (`utils/features.workspace_allowed`, the
same gate a turn's `workspace` feature passes; admins need the permission like users, and the frontend shows the
switch on the same three). The route is in `security/openapi.json` and waived in `security/route-coverage.toml` as
never attempted: its `element_id` is unseedable on the sealed stack. Delivered file
names lose control, format (bidi override, zero-width) and line-separator characters and path separators, in the
backend attachment (`agent_v2._shown_name`) and in the UI and download name (`deliveredFile.deliveredFileName`).

A delivered HTML page (`DeliveredHtmlFrame.svelte`, `utils/deliveredHtml.ts`) is hostile by assumption:

| Defence | Chromium | Firefox | Safari |
|---|---|---|---|
| `sandbox` without `allow-same-origin`, forms, popups, modals, downloads, top navigation | enforced (spec; opaque origin verified) | enforced (spec) | enforced (spec) |
| Meta CSP in the srcdoc: `default-src 'none'`, `connect-src`/`frame-src`/`child-src`/`worker-src`/`object-src`/`form-action`/`base-uri 'none'` | enforced (verified: no fetch, no nested frame) | enforced (spec) | enforced (spec) |
| `webrtc 'block'` | not implemented, ignored | not implemented | not implemented |
| `csp` attribute (refuses a navigated-to page that does not accept the policy) | enforced, but the request is still sent | ignored | ignored |
| Scripts only after "Run interactive page", once per file per app load; a page without scripts renders static | all | all | all |
| Static removal of link targets (all, or all but `#…` when running), `<base>`, frames, refresh/policy metas, prefetch/preconnect links; `no-referrer`; `x-dns-prefetch-control: off` | all | all (DNS prefetch control: reasoned) | all (reasoned) |
| Guard script (first script, removes itself): link clicks never follow (in-page links scroll instead: an `about:srcdoc#x` link is a new document), submits stopped, `window.open` nulled, `RTC*` constructors deleted, frame `contentWindow`/`contentDocument` null, added frames/prefetch links removed | verified | reasoned | reasoned |
| Panel blanks on the guard's `beforeunload`/`pagehide` message or on a second frame load, and says the page tried to leave | verified (message arrives before the new page commits; a navigation during parsing also reports `beforeunload`) | reasoned | reasoned |

What remains: no browser can stop a frame navigating itself (`location = …`; CSP `navigate-to` never shipped,
the Navigation API's `navigate` event does not fire in opaque-origin documents: verified in Chromium). A running
page can therefore send one request carrying data in its URL; the panel then blanks and tells the user. In
Chromium a nested `about:blank` frame is cross-origin to the page (verified), so it hands out no fresh WebRTC; in
Firefox and Safari it may be same-origin and reachable through `window[0]` before the guard's observer removes
it, so WebRTC (STUN to an attacker host) may remain there for a running page. A page that never runs scripts can
neither navigate nor reach the network.
## Local secrets from 1Password

Standalone local development (`open-webui dev`, the repo's docker compose) takes
its secrets from `op://` references in the tracked `secrets.env`, resolved by
`op run` through `scripts/op-run`; `.env` holds non-secret settings only. Rule:
soev-wiki-docs `docs/internal/guidelines/engineering/local-secrets.md`. `docker-compose.secrets.yaml` is an opt-in overlay
that passes those variables into the container. `.env.example` gains a header
comment only. No runtime code changes: `env.py` already loads `.env` without
override, so `op run`'s variables win.

## Assistants own their skill folders

Assistants use `workspace/Models/SimpleModelEditor.svelte` without advanced settings.
Each assistant may choose a default model, applied only when starting a new chat.
Workspace requires support from both the assistant and the chosen model. The
assistant owns its instructions and skill folder; import/export packages them with
portable settings in a `.skill` bundle. Model write access protects folder editing
and export. Agent turns send only that assistant's bundle, as the chatting user,
when Workspace is on and the platform supports skills.

The standalone skill model, router, Svelte screens, middleware and builtin tool are
upstream code, confirmed by their history and the upstream merge base
`0a7c15832`. They remain for upstream merges, unreachable through the permanent
`'skills': False` definition in `backend/open_webui/utils/features.py`. Its value
also feeds authenticated frontend config. The router is not mounted, existing
workspace links/menu/selector gates hide it, skill URLs redirect to `/workspace`,
and middleware and builtin tools use the same definition. Chat requests do not
send standalone skill ids. Upstream permission definitions remain, with their
standalone skill rows removed from group settings. There is no deployment switch.

The fork's standalone skill files model/router, tree editor, bundle import/export,
agent selection and feature settings are deleted. Shared parsing lives in
`src/lib/utils/assistantBundleParser.ts`; caller-scoped upload caching lives in
`backend/open_webui/utils/agent_skill_uploads.py`. The earlier scoped skill-file
JWT refusal remains in session authentication so previously issued tokens cannot
become ordinary sessions. Assistant isolation and revocation checks remain.

Migration `b7e19d4a6c82` deletes standalone skills and their grants, removes
`meta.skillIds` from every model and drops `skill_file`. The upstream `skill`
table remains empty. Downgrade recreates only the empty junction structure. The
File rows and stored bytes behind former skill files are left alone: they stay
their uploader's files. The removed
routes are removed from the security inventories and their own probes only.
