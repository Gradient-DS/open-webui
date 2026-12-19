# CLAUDE.md

Gradient-DS fork of **Open WebUI** — the soev.ai chat product. SvelteKit 5 + Vite frontend, FastAPI + SQLAlchemy backend, SQLite/PostgreSQL. Supports Ollama and OpenAI-compatible APIs with built-in RAG.

**Fit in the system:** this fork is everything user-facing (chat UI, auth, knowledge bases, admin, GDPR/compliance) plus the proxy seam to the agents-api built in `soev-solutions`; `soev-gitops` deploys one tenant per customer from this repo's chart. Company context and cross-repo architecture live in the wiki pages in the sibling `soev-wiki-docs` repo (`../soev-wiki-docs` or `$SOEV_WIKI_DOCS`) — start at `docs/internal/platform/index.md`.

Claude scratch (specs, plans, reviews, handoffs) lives in git-ignored `thoughts/<kind>/`; personal commands and agents never go in git. Conventions: `soev-wiki-docs/docs/internal/guidelines/engineering/agent-instructions.md`. Repo decision log: `docs/decisions.md`.

## Commands

### Frontend

```bash
npm install                    # Install dependencies
npm run dev                    # Dev server with hot-reload (port 5173)
npm run build                  # Production build to /build
npm run check                  # TypeScript type checking (svelte-check)
npm run lint:frontend          # ESLint with auto-fix
npm run format                 # Prettier formatting
npm run test:frontend          # Vitest unit tests
```

### Backend

```bash
pip install -e ".[dev]"        # Install with dev dependencies
open-webui dev                 # Dev server with auto-reload (port 8080)
ruff check backend/            # CI gates on pyflakes (F) only; see pr-checks.yaml
npm run format:backend         # ruff format
```

Best hot-reload: backend (`open-webui dev`, port 8080) and frontend (`npm run dev`, port 5173, proxies to backend) in separate terminals. Full stack via `docker compose up -d`.

### Local secrets

Running Open WebUI inside a soev stack (`soev-wiki-docs/docs/internal/guidelines/engineering/local-development.md`, profile `owui-src`) is the
preferred way and already takes its secrets from 1Password. For the standalone commands above, secrets come from
1Password too ([rule](https://github.com/Gradient-DS/soev-wiki-docs/blob/main/docs/internal/guidelines/engineering/local-secrets.md)): `secrets.env` holds
`op://` references only (item `soev-dev-stack`, vault `soev-development`) and `.env` holds non-secret settings only.
Start the backend through the wrapper, which runs `op run` for that one process:

```bash
scripts/op-run open-webui dev                       # backend
scripts/op-run docker compose -f docker-compose.yaml -f docker-compose.secrets.yaml up -d
```

`npm run dev` needs no secrets. `op run` sets real environment variables, and `env.py` loads `.env` without
override, so they win over `.env`. Give `DATABASE_TYPE/USER/HOST/PORT/NAME` in `.env` instead of a `DATABASE_URL`
with a password; `env.py` builds the URL with `DATABASE_PASSWORD`. A new secret gets a field in the item's `owui`
section and a line in `secrets.env` (and `docker-compose.secrets.yaml`). Agents use the read-only service-account
token from the keychain (`soev-dev-op-token`), which the wrapper picks up; without it `op` asks the desktop app.
Never write a value to a file, and never `op read`/`op inject` to disk.

### Database migrations (Alembic)

Migrations live in `backend/open_webui/migrations/versions/`. **Gotcha (hit more than once): every Alembic `revision` id must be globally unique across that directory.** When creating a migration by copying an existing one, change BOTH the filename AND the `revision = '...'` line to a fresh id, then `grep -rn "<newid>" backend/open_webui/migrations/versions/` and confirm exactly one match before committing.

Set `down_revision` to the current head. `alembic heads` needs a live DB connection, so with no DB find the head statically: the one `revision` no other file lists as its `down_revision` (watch both `down_revision = '...'` and typed/tuple forms).

## Running against a soev stack

To develop this fork against the soev platform, run it from your checkout (commands above) and point it at a running local stack's soev-api, `http://api.<slug>.soev.localhost`: set `AGENT_API_ENABLED=true` plus the `SOEV_API_*` variables in [docs/agent-api-deployment.md](docs/agent-api-deployment.md). Starting a stack, its naming and where its credentials come from: `soev-wiki-docs/docs/internal/guidelines/engineering/local-development.md`.

## Architecture

- `src/` — SvelteKit frontend: `lib/apis/` (API clients), `lib/components/` (grouped by feature: admin/, chat/, workspace/), `lib/stores/` (global state), `routes/`
- `backend/open_webui/` — FastAPI: `main.py` (app + middleware), `config.py`, `models/` (SQLAlchemy), `routers/` (per feature domain; `retrieval.py` = RAG endpoints), `retrieval/` (loaders, vector adapters incl. Weaviate, web), `socket/` (Socket.IO)
- `cypress/` — E2E tests (base URL `http://localhost:8080`)

## Upstream merge policy

- **Always preserve custom changes.** When resolving upstream merge conflicts, keep our customizations while staying as close as possible to upstream. Never silently drop custom code in favor of upstream.
- Prefer additive changes over modifying upstream code — separate files, conditional mounts, feature flags.
- When upstream refactors a file we've customized, reconcile both: adopt upstream's improvements while keeping our additions.

## Code style

- Frontend: TypeScript strict, Svelte 5 runes (`$state`, `$derived`, `$effect`), Tailwind CSS 4, ESLint + Prettier.
- Backend: type hints on signatures, Ruff (120 chars, single quotes; config in `pyproject.toml` `[tool.ruff]`). This fork keeps upstream's style: it does not follow the org Ruff baseline, and upstream files are never reformatted.
- **i18n: all new user-facing text needs Dutch (nl-NL) translations** — add to both `src/lib/i18n/locales/en-US/translation.json` and `nl-NL/translation.json`. Keys alphabetically sorted; empty string in en-US means "use the key itself". Parse new strings: `npm run i18n:parse`.

## Security inventories: every route, in the same PR

A new or changed backend route ships with its security classification in the same PR, or CI fails:
`security/openapi.json`, `security/attack-surface.toml` (seeds, controls), the plane count in
`backend/open_webui/test/security/attack/test_plane.py`, cross-user refusals (`test_crossuser.py`),
`test_seeds.py`, `test_soev_mode.py`, `test_writable_fields.py` and `security/route-coverage.toml` for the
live sweep. A route that needs data (a connection, chat, mailbox, knowledge base) also needs a seed the
soev-solutions full-stack sweep (`scripts/ci/owui_fullstack/`) can create, so its owner positive control
really succeeds against a live stack. Waive only what cannot be driven, with a reason from observed
behaviour. Never exempt a route or loosen an assertion to make a count match. Use commit 4ae928f5e
(`GET /api/v1/chats/{id}/share`) as the worked example.

## Key files

- `backend/open_webui/main.py` — FastAPI app initialization, middleware stack
- `backend/open_webui/config.py` — all configuration options
- `backend/open_webui/env.py` — environment variable handling
- `src/routes/+layout.svelte` — root layout, app initialization
- `src/lib/stores/` — global state (user, settings, models, chats)

## Retired product features

The product no longer offers local credential login/MFA, OWUI RAG/web loaders,
inference proxies, custom tools/functions/tool servers, local retention workers,
image generation controls, channels, user webhooks, browser code execution or standalone skills
(assistants replace them). Upstream source
remains behind the fork's mount/UI boundaries; do not restore a route or control
merely because its implementation remains. Platform search, cloud connections,
voice, scheduled automations/calendar, assistants and workspace/sandboxes stay.
Jupyter execution and the code editor's Python formatter stay independent of the
retired browser interpreter. Exact route removals, retained config dependencies
and validation are in [docs/dead-features-removal.md](docs/dead-features-removal.md).

## Models under the v2 runtime

With `AGENT_API_ENABLED` and `SOEV_API_URL` set, `soev/model_catalog.py` reads models
(`GET /v1/models`) only from soev-api. The default selection (`default_models`) comes from
product configuration `ui.default_models`.
Task routes send typed `soev.task/1` turns through `soev/task_turns.py` to `POST /v1/completions/task`.
Connections and task model settings are not used. Details: `docs/agent-api-deployment.md`. Every model goes by its provider/model id:
the catalog's label is not used. Console `models.overrides` can set a catalog model's display name;
an admin's or a migrated v1 base-model row never renames it. Assistants keep their own names.

A turn the agent refuses arrives as `invalid_field` with constraint `chat:<reason>`; `utils/agent_v2.py`
(`_REFUSALS`) shows a nl/en message per reason, with the agent's detail only where it names what to fix
(unreadable file names, the missing tool capability), and the generic text when no known reason is given.
The log line carries status, code and constraint, never the detail. Before sending, an unavailable chat item never
blocks the turn: it runs without it and the answer shows a nl/en notice (`chat:message:notices`, stored as
`message.notices`, rendered by `ResponseMessage/TurnNotices.svelte`). A deleted knowledge base, file, note or chat
is named and dropped from the chat's `files` (backend and the frontend's `chatFiles`); one that exists but is not
accessible stays, and knowledge bases are then only counted. Failed and still-processing files are skipped with a
notice too; images keep refusing (`_unimaged`).

A chat's folder reaches the agent too: its prompt joins `user_instructions`, and the middleware puts the items its
owner can still delegate in `metadata['folder_knowledge']` on every routed turn. `agent_v2._folder_items` adds the
folders attached to the chat (`type: 'folder'` entries, read access via `has_folder_access`). Their knowledge bases,
files and notes follow the chat's and the assistant's (deduplicated), read as the chatting user; a folder file is
checked in its collection first so an unreadable one is skipped, not refused. Folder notes fill the room the chat's
ten texts leave. Skipped folder items get "of this folder" notices and are never dropped from the chat.
An assistant's knowledge entries of type note, chat and folder are read the same way, as the chatting user: notes and
chats come after the folder's notes in the shared ten texts (truncated, never refused), folders are expanded like
attached ones, and unreadable ones get the assistant's notices.

## System prompt

Every base model (a catalog model, or a row without `base_model_id`) uses the global system prompt, config
`models.system_prompt` (Admin > Settings > System prompt, shown wherever the models tab is), unless its own row still
has a prompt; `DEFAULT_MODEL_PARAMS.system` comes below it. An empty prompt box (`system: null`) falls back instead of
blanking it. On the platform route, per-model content comes from console `models.overrides`,
and the global prompt comes from product configuration; local base-model rows are ignored.
Assistants keep their own prompt only. One resolver, `soev/system_prompt.py`, serves the agent route
(`main.py`) and the direct routers. The platform cutover tooling moves v1 per-model prompts to the global one: see
`docs/cutover-handoff.md`.

## What's new tour

After sign-in, every user sees `layout/Overlay/WhatsNew.svelte` once per minor soev release: the last entry
of `RELEASES` in `utils/whatsNew.ts` (`version` is major.minor, so a patch release never repeats it). Closing
it stores `ui.whatsNewSeen`. Each release lists its slides; a slide shows only when its `SLIDE_GATES` entry
passes for the tenant and user (feature flags, permissions, models in the picker). For a minor release, add
an entry with its slides, new models and release-notes URL; a new slide also needs a gate, a scene in
`WhatsNew/` and its text (nl-NL too). A tenant can name the models to announce per release with
`openWebui.config.whatsNewModels` (`WHATS_NEW_MODELS`, `{"1.3": [catalog ids]}`; an empty list announces
none); without it, the release's own `models` that the user can pick are shown. Both are announced by their id.

## Personal MCP servers

A personal MCP server is one each person signs in to with their own account. The picker (`/tool-sources`) carries
`sign_in` (`connected` | `required`) on those entries only. Connected accounts lists them from
`GET /cloud-sync/mcp-servers` (soev-api `GET /v1/mcp-servers` as the person; empty without the agent route) with
Connect (`POST /cloud-sync/connections` `{provider: 'mcp', server_id}`), Reconnect (authorize the person's own
`connection_id`; an expired one signs in on a new connection) and Disconnect, through the usual popup and done page
(`signInToMcpServer` in `utils/live-connections.ts`). soev-api advertises no capability for them: the agent route
keeps the generic connection routes open without a connection family. In the picker a `required` server shows
Connect: picking it signs in (the popup belongs to `InputMenu`) and selects it once the picker says `connected`.
A message naming a server the person is not signed in to is refused before the turn (`chat:tool_sources`, soev-api's
sentence as detail): English shows that sentence, Dutch names the servers in its own (`agent_v2._sign_in_refusal`);
both point at External connections in the + menu.

## Live document attachments

`utils/agent_v2.py` registers every `attached-document` element of a root `tool_output`
(live, on resume and on replay) through `soev/live_documents.register_attachment`, as a
File whose id is the element's `file_id`, with `attached_by: 'agent'`; the OneDrive
picker registers through the same function with `attached_by: 'user'`. One attach call's
documents are merged into the message files and `chat:message:files` is emitted once.
Their `meta.source` contains the provider reference; bytes are never stored in OWUI. Reference
jobs reconcile on their owner's authenticated requests, skipping upload commit and path moves. File content
routes stream platform originals with the requesting user's login token. Every v2 turn ensures
and sends the user's chat attachments collection; stored reference metadata is sent next turn.
The platform binds that collection into its live ticket; a missing or changed target
refuses collection_mismatch. Provider identity and Retry-After remain structured client
error fields. Unknown Graph readability is decided from downloaded bytes before staging.

The OneDrive search toggle enables `search_live_documents`, `list_live_folder` and `attach_live_document` together
with `auto` state. `/cloud-sync/connections/{id}/live-documents`
lists or enables owned OneDrive live grants. The toggle and Connect OneDrive card share the
existing cloud consent popup and verify its origin, opener and connection before polling.
OWUI has no setting of its own for files or mail: the platform's one switch per external service decides
(console, External services), and OWUI follows `/v1/capabilities` within a minute. `live_documents` covers the
picker and live access, `live_documents_search` the agent's own search.

The chat OneDrive picker returns `DocumentReference` metadata (with optional eTag), then
`POST /files/onedrive/attach` calls platform `/v1/attach` with the acting user. Its strict
schema rejects tokens and caller-selected collections. The platform rechecks grant,
readability and size, skipping only reach for the explicit user selection. Missing picker version metadata is resolved by platform inspection; the File stores the inspected reference returned by attach. The picker supports organisational accounts only and always
attaches by reference. Existing file count limits apply. Microsoft picker payload/version availability needs a tenant check.

The consumer API credential needs both ingest and the dedicated attach capability for
picker commissioning; provision attach only to consumer products. The platform budgets
picker attach and inspect per subject and UTC minute (default 10), independently of
idempotency keys. Picker refusals preserve provider and Retry-After, including
connection_required (409), not_readable (422), and provider_throttled (503).
OneDrive search can be pinned to the composer; both controls share the same consent flow.
The control needs AGENT_API_ENABLED and the platform's `live_documents_search` capability. The server
gates every requested document tool state with them.

Reference attachments that are failed or gone are skipped on later turns; processing
ones add a short status note. The composer holds a message (queues it) while any of its
files is uploading or processing, picker references included, until `file:status` settles
it (`utils/messageQueue.ts`). Ordinary upload admission is unchanged.

Under the agent route Continue Response is hidden (`canContinueResponse`): a v2 turn is one new input and cannot
extend an answer. A follow-up sent while an answer streams is queued and sent after it; "send now" (or the queue
turned off) stops the answer and waits for its `chat:tasks:cancel` (`utils/turnSettled.ts`), which comes after the
soev-api cancel is bookmarked, so the next turn continues the thread after the partial answer.
The stop button follows the answer, not the chat task: once every answer of the turn is done (`turnAnswered`),
the task's post-turn work (follow-ups, title, tags, memory) runs on without holding it.

Collection setup
runs only for enabled document tools or reference-bearing turns, caches successful keys
per user, and disables the document tools for that turn if setup fails. Reference File
rows retain supplied content_type for inline original previews and never delete empty
storage paths. Mismatched streamed attachment identities are logged and skipped.
Assistant attachment chips can be dismissed; chat files and message removal markers
persist that choice and prevent historical files or replayed events from restoring it.

Consent cards use provider-specific i18n labels for the configured consent routes.
Connection and grant status is prefetched when InputMenu opens. Connected users reuse
their grant without opening a popup. Suspended:reauth (the broker's persisted lifecycle)
or a reauth error triggers authorization on the next explicit click, preserving the
browser gesture. Provider family support is decided by the platform grant endpoint.

The input menu prefetches connection/grant state and warms business MSAL silently.
A healthy connection never opens a consent popup. Any needed MSAL login starts in
the click stack; a new resource requiring consent asks for another click rather
than opening a delayed popup. Match the picker tenant and object ID against the
connection's provider_tenant_id and provider_identity before choosing its grant.
Picker keys are user-namespaced and identity conflicts return typed 403/409 responses.
If an older reference event lacks MIME metadata, the owner's next authenticated request reads the
completed document with their login token and fills content_type before marking it ready.
MSAL uses one organisational client and caches in-flight initialization across picker
preparation and clicks. Personal Microsoft accounts and browser byte downloads are unsupported.

Tool summaries use the agent's declared failed status when ToolOutput.error is set, otherwise done, including partial successes and already-attached documents.
Where no declared status can be filled, `agent_v2._GENERIC` gives each known tool a translated running/done/failed label
(open_document names its document: "Opening document: {{title}}"); only an unknown tool shows its name
("Running {{tool}}…", "Ran {{tool}}", "Could not run {{tool}}"). A document without a title goes by its filename,
and the documents of attached files are known by the id the agent gives them (`<collection_key>/<file_id>`).
A `found` frame (the agents' answer to `tool_search`, and to a refused call to a hidden tool not loaded yet) ends its
call's status as a `tool_output` does, live, in a subagent and on reload (`chat_presentation`): `tool_search` shows its
own done line whatever it found, any other call the `found` entry's ("Loaded the tool"), failed when it loaded no tool.
A search that could not run arrives as a `tool_output` with an error, as any call does.

OneDrive search uses the cloud-and-magnifier icon in its menu row, pinned button
and tooltip. The picker retains the plain cloud; pinned tooltip labels are
"OneDrive files" and "OneDrive search", translated through i18n.

Consent polling treats suspended:reauth with a cleared last_error as pending until exchange enables the reused connection. A stored failure still terminates polling, and the normal timeout applies.

After an Entra login, `soev/silent_connect.py` (one hook in `utils/oauth.py`) redirects the browser
through a silent soev-api attempt (`silent: true`, `prompt=none`) for the first OneDrive/Outlook
connection that is `pending` or `suspended:reauth`. soev-api returns to `/cloud-sync/connect/done`,
which continues with the next connection or lands on `/auth`. User settings key `soev_silent_connect`
records every tried connection (never tried again, unless its service was turned off) and the one in flight (consumed on return, 300 s), so
popups keep their postMessage page. A failure leaves the manual reconnect; the login never fails on it.

### Live mail

The platform's `live_mail` capability is the server gate, exposed as `features.enable_live_mail` only
with `AGENT_API_ENABLED`. `features.live_mail` maps to `search_mail` and `read_mail`;
both stay off unless the gate allows them. The Mail search menu/pin has independent
saved composer state and consents to `outlook_mail` when switched on.

`utils/live-connections.ts` shares consent/prefetch across provider and family pairs.
The proxy uses `/cloud-sync/connections/{id}/live/{family}` for `mail` or
`live_documents`; grants and snapshots stay separate. `consentLabels` includes
Outlook for ActionRequired cards. Mail sources keep Outlook links and render in the
citation panel; they never create File rows or ingestion jobs.

Citation icons use the explicit `source.provider` field, built in
`utils/agent_v2.py` (`_as_source` and `Citations.add`). The live-mail element
types `mail-reference` and `mail-text` identify `outlook_mail`. Document elements
join their `source_id` to File `meta.source.provider`, covering both agent-opened
OneDrive documents and picker attachments, including thread replay. The frontend
reducer preserves this field; `Citations/sourceIcon.ts` maps it to the plain
OneDrive and Outlook logos (`icons/OneDrive.svelte`, `icons/Outlook.svelte`) through `SourceIcon.svelte`. Missing or unknown providers retain the web
favicon/document fallback; names and URLs never identify providers. Previously
saved source payloads without provider metadata are not retroactively classified.
Document-text sources from open_document or attach_live_document carry metadata.granularity=document for whole-document citations; chunk citations remain passage-level.
Web search results (`search-result` elements) are citable for their snippet and carry metadata.granularity=snippet; `Citations/SearchSnippetNote.svelte` shows their title and address, says the page was not opened, and links to it.
Live-document search hits (`live-document` elements) are citable for their search snippet too and carry metadata.granularity=file-snippet, their `web_url` and provider; the same note says the file was not opened and links to it.

Composer choices persist in chat.features, including the initial chat creation, and
ui.composerTools user settings for new chats. Model defaults seed only unsaved choices;
loading a chat or changing models never overwrites explicit preferences. Feature gates
control request availability without rewriting saved choices; unavailable selected
features remain disabled in the + menu. Tool/skill/filter selections use the same snapshot.

An assistant sets the starting state of every new chat with it (`setDefaults` in `Chat.svelte`): the
functionalities in its `defaultFeatureIds` and its tools and default filters are on, everything else off,
whatever the user's own `ui.composerTools` says. Picking or removing an assistant before the first message sets the
state again. After that the user switches anything as usual; choices made with an assistant active are stored on the
chat only and never written to `ui.composerTools`.

An assistant that uses tools (a tool functionality in `defaultFeatureIds`, `toolIds` or knowledge) runs only on a
model that can call them (`pickableLLMs` in `utils/assistants.ts`): the picker leaves out catalog models whose
`meta.soev.capabilities.tools` is `unsupported`, and a selected one makes way for the default model that can.

Mail shares ui.composerTools/chat.features persistence with every composer feature,
including the initial message. Search statuses retain structured order/from/to/cc
options for English/Dutch rendering, including zero-result searches.

Every composer tool is on or off (`utils/toolState.ts`): the + menu shows a switch, the bar button is blue
when on. On means `auto` for web search, the document writer, OneDrive search and mail search, and every
message for image generation and Code Interpreter; the frontend never sends `required` (Altijd), and saved
Altijd choices read as on. Until a user has saved composer choices, the auto tools start on (web search off
under strict data separation) and the others off. Choices persist with composerPreferences in user settings
and chat.features. Draft restoration restores text and files only; model defaults seed unsaved preferences.

Platform API refusals reach HTTP clients through the `SoevApiError` handler in `main.py`.
`soev/errors.py` selects fixed nl/en messages from `Accept-Language`; problem details are never echoed.

`BYPASS_ADMIN_ACCESS_CONTROL` defaults to false independently of the legacy content-access setting.
KB list/detail `write_access` uses the platform's caller write decision through `AccessGrants`.

Knowledge sharing changes are owner-only. Writers can save content with omitted or unchanged grants;
unchanged grants are stripped before persistence. The local KB access dialog is read-only for other users.
The folder share modal lists the items a folder share leaves out with why (`cloud`, `owner`) from
`GET /folders/{id}/sharing` (owner only), nl/en. That route also says whether the reader may change the folder's
access (`may_share`, owner-only on v2); the modal is read-only otherwise.

`soev/group_mirror.py` pulls platform groups and flattened person memberships from paged `GET /v1/groups`
at startup and every third of `SOEV_GROUP_SNAPSHOT_MAX_AGE_SECONDS` from pull start (required as 5 with
`SOEV_API_URL`, the platform revocation bound); `SOEV_GROUP_RECONCILE_MINUTES` may shorten that interval. A database
lease of bound/3 selects one puller, renewed by heartbeats while fetching. Each attempt records its start on the
database clock, published atomically with memberships on success. Membership SQL checks database time against that
start plus the bound, including through precomputed ids; absent or expired evidence grants nothing. Unchanged
snapshots refresh evidence without rewriting memberships. Database and network waits are bounded; fencing refuses
superseded pullers. The application database role can forge evidence, an accepted risk because it can already write
access grants.
Without `SOEV_API_URL`, local memberships remain authoritative for OWUI grants and product permissions;
they do not require platform snapshot evidence. Group identity and membership writes remain read-only.
Snapshot refs and stored person bindings are canonical UUID refs, with unique person bindings enforced in storage. Non-admin
directory reads show only member groups and shared memberships. Only the mirror writes group identity or
membership; group routes and OAuth/SCIM/LDAP management refuse `403 platform_groups_read_only`.
OWUI admins may edit per-group product settings, keyed by platform group id; they never grant platform actions.
The session-only `soev/migrate_groups.cutover_groups` rewrites groups, memberships and group access grants
through the cutover's verified group map. See `docs/cutover-handoff.md`.

An assistant's files (explicit `file` entries of a model's `meta.knowledge`) must be files the model owner owns: a
save holding anyone else's is refused (403), and file access, sync and migration ignore such an entry; another's file
reaches an assistant through a knowledge base, whose access is checked live. Deleting a file drops its entries from
the models holding it. They live in its own collection,
`owui-assistant-<model id>` (`soev/assistant_files.py`): owned by the model owner, read and written per the
assistant's access grants, hidden from KB lists. The owner's save, share and delete requests sync it once after
commit; narrowing runs before commit. A file still ingesting elsewhere records a pending sync for the owner's next
authenticated request. A turn sends them as
`attachments`, read as the user; one not there yet is skipped as processing and records pending work only on its
owner's turn, a deleted one is
noticed as the assistant's. Cutover tooling imports existing files into that same collection.
An assistant's skill folder is a second, store-only collection, `owui-assistant-skills-<model id>` (`chunking:
none`, `soev/assistant_skills.py`, the one module that calls the platform for it): one document per file, placed by
its `path` and `filename`, with an opaque source id derived from that relative path (the platform takes no `/` in a
source id); no bytes in OWUI. `assistant_files.py` creates, shares, narrows and deletes it with the assistant
(`SKILLS`; chunking tells it from an assistant called `skills-x`'s files). SKILL.md is generated from the assistant on
each owner or writer save, from the same values a turn sends; soev.json exists only in exports. `/models/id/{id}/
skill-files` (PUT multipart) and `/models/id/{id}/skill` are owner-written, reader-read relays. A turn with the
sandbox on sends the folder as `input.skills: [{key, name, description}]` when the user can read it; refusals
`chat:skills`, `skills:chunking` and `knowledge:chunking_none` are in `_REFUSALS`. Store-only collections are hidden
from KB lists.

Sharing a folder shares its knowledge (`soev/folder_sharing.py`): everyone a folder (or a same-owner ancestor) is
shared with gets a read grant on the local knowledge bases and notes in it that the folder owner owns, through
`AccessGrants.set_access_grants` asserted as that owner; a folder write grant gives read. Cloud KBs and other
owners' items are never shared. `folder_share_grant` records only the grants this added, so unsharing, removing an
item or moving a folder out revokes those and keeps grants the item already had. The folder routes remove grants
before committing (a failure refuses the change) and add them after. On v2 only the owner changes a folder's grants
or adds or removes items in it. Removing an item narrows grants on the owner's knowledge, so writers may edit other
fields only.
A shared folder's files go to its own collection, `owui-folder-<folder id>` (`soev/folder_files.py`): owned by the
folder owner, read by the folder's audience, holding the `file` entries the owner uploaded, deleted when the folder
is unshared, emptied or deleted. Its readers and files are narrowed before a folder change commits and synced once in the
owner's request after commit (missing files submitted as the owner; waiting files record a pending sync). Folder items carry
`folder_id`, and a turn reads a folder file there first, as the user. Hidden from KB lists.

Knowledge grants project everyone to `platform:pseudo:owui`; writes explicitly include read access.
Access changes commission one `PUT /access` job carrying readers and writers, retaining the owner in both.
KB types come only from the collection's immutable `source_kind`, sent at create. Cloud collections omit the
service reader. Without a content schedule, a writer sees the empty state's "Sync from <provider>" card; only a
provider the tenant cannot sync from (no browser picker adapter, e.g. Confluence, or not enabled) shows a
"not available here" line with Delete for the owner. A new cloud KB opens its picker by itself (the create page's
`start_<provider>_sync` param, consumed once) only when that needs no window: an enabled connection and a provider
`pickSilently` (OneDrive: in-page picker, silent MSAL token); otherwise the card waits for a click.
Skipped files in a synced folder are a collapsed list; each shows the platform's stored `reason` code when the
browser knows it (`SKIP_REASONS` in `utils/sourceState.ts`; unknown codes read as the generic error, free text
never reaches the browser), and writers get Retry failed files (schedule action `retry_failed`, a run that
refetches every file without a landed version) there and in the source's ⋯ menu.

User platform calls require that person's own login token. `SoevClient.as_service()` explicitly
selects product authority. No subject signing, identity links or owner override remains.
Durable file jobs reconcile inside their owner's authenticated requests using their login token,
including status streams and knowledge file lists. A database claim limits job reads to once per
file per five seconds across workers. There is no service file-job poller: these jobs require the
commissioning person's authority. Completion fills missing reference MIME metadata and emits
`file:status` after persisting the terminal state. The removed offline migration
CLI and chart Job are replaced by platform cutover tooling; see `docs/cutover-handoff.md`.
Role demotion and offboarding remain subject to the console boundary in `soev/policy_jobs.py`.

Archive readership comes from the console-managed platform Archive readers group, configured through
`SOEV_ARCHIVE_READERS_GROUP_REF` (required with `SOEV_API_URL`, no default). Local admin roles never confer it.

Admin `DELETE /api/v1/users/{id}` accepts `mode=delete|transfer|archive`, `transfer_to`, and exact
`confirm_shared_deletion` ids (listed by `GET /users/{id}/shared-data`). The existing checkbox sends
`mode=archive`. `services/deletion/offboarding.py` requires console offboarding under the v2 runtime before
any remote or local changes.
The legacy disposition path disposes resources, then commits local erasure/reassignment together.
Cloud resources and memories are always deleted; chats never transfer. Archive snapshots retain a
resource manifest and the configured retention; retries reuse it. Local archive grants are admin-read-only,
and archive deletion/expiry removes the resources before dropping the snapshot. Retention edits publish
the KB expiry before the local update. A failed remote step preserves local content/account rows.

The legacy pending-user disposition path uses service authority for collection inventory/disposition and
keeps local erasure fail-closed. The v2 runtime refuses it through the same console offboarding boundary.
There is no archive restore endpoint; archived KBs return to a person through the collection ownership
transfer path (`POST /v1/collections/{key}/owner`).

Assistant knowledge sharing uses the same owner-wide derivation as folder sharing (`soev/knowledge_sharing.py`):
local KBs and notes owned by the assistant owner receive read access for its audience. `assistant_share_grant`
records only derived grants; a grant stays while any of that owner's folders or assistants wants it. Cloud KBs and
others' items appear as left out in both share dialogs (`GET /models/model/sharing`). Only owners change assistant
grants or knowledge; writers can edit other fields. Non-owner folder/assistant deletion refuses remote cleanup.
`soev_pending_sync` markers settle after an owner's authenticated response, at most once per 30 seconds per process,
using that request's token. No detached folder/assistant file retry tasks or assistant event sink remain.
