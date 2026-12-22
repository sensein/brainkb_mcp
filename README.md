# BrainKB MCP server

An [MCP](https://modelcontextprotocol.io) server that exposes the BrainKB
`query_service` API as tools, so an assistant can — using the **user's own
credentials** — ingest knowledge-graph data, read/search the graphs, query
W3C PROV-O provenance, and check the status of ingest jobs.

Credentials and the JWT live only in the server process's memory; the token is
never logged or returned to the model.

## Registry identity

Registered on the [MCP registry](https://registry.modelcontextprotocol.io/?q=brainkb):

| | |
|---|---|
| **name** | `org.brainkb/brainkb` |
| **version** | `0.1.0` |
| **repository** | https://github.com/sensein/BrainKB |
| **remote (later)** | `streamable-http` @ `https://mcp.brainkb.org/mcp` |

See [`server.json`](server.json) for the registry manifest. **For now, run and test
it locally over stdio**; the hosted streamable-http remote URL will be wired up
later (set `MCP_TRANSPORT=streamable-http` to serve it).

## Tools

Authorization is enforced **server-side** (roles → capabilities → space membership
→ per-space rules); these tools just invoke it and surface `403`s.

### Session
| Tool | What it does |
|------|--------------|
| `brainkb_login(email, password, base_url?)` | Password login; caches the session token |
| `brainkb_globus_login(provider?)` | Start OAuth (Globus/ORCID/GitHub) login → returns a URL to open; browser shows a one-time code |
| `brainkb_finish_login(code)` | Complete OAuth login by pasting the code the browser showed |
| `brainkb_whoami()` / `brainkb_logout()` | Session/auth info / forget this session's token |
| `brainkb_use_token(pat)` | Authenticate with a Personal Access Token — no browser, no password |
| `brainkb_create_token(name, days?)` | Mint a PAT (shown **once**). The recommended credential; see the lifetime table below |
| `brainkb_list_tokens()` / `brainkb_revoke_token(token_id)` | List your PATs / revoke one instantly |

### Service status
| Tool | What it does |
|------|--------------|
| `brainkb_status()` | Is BrainKB available? `ok`, `scheduled` or `maintenance`, with the message and times. No sign-in needed |
| `brainkb_set_maintenance(action, message?, starts_at?, ends_at?, read_only?)` | Admin/SuperAdmin: `on`, `schedule` or `off` (see [Maintenance mode](#maintenance-mode)) |

### Spaces
| Tool | What it does |
|------|--------------|
| `brainkb_list_spaces()` | List spaces you can see (yours + public) |
| `brainkb_create_space(slug, name, visibility, description?, space_type?)` | Create a workspace — `space_type` `individual` (write-capable role) or `team` (Admin/granted) |
| `brainkb_update_space(slug, name?, description?, new_slug?)` | Rename a space, change its description, or give it a new slug (owner/manager). A new slug moves the graphs named after the old one; the old slug and IRIs stay as aliases |
| `brainkb_set_space_visibility(slug, visibility)` | Flip private/public (owner/manager). Making a space public makes all its subspaces public; a subspace of a public space can't be private; under a private space each subspace chooses |
| `brainkb_create_space(..., parent_slug=…)` | Create a **subspace** (any depth). Needs manage rights on the parent; parent members get the same roles in it |
| `brainkb_get_space(slug)` | One space's details: graphs, members (direct and inherited), parent, ancestors, subspaces, your role |
| `brainkb_space_tree(slug)` | A space and all its subspaces, nested, with your role in each |
| `brainkb_list_writable_spaces()` | Spaces you can ingest into (same checks as ingestion), with their graphs; use it to pick an ingest target |
| `brainkb_add_space_member(slug, email, role)` | Manage members (owner/manager) |
| `brainkb_add_space_graph(slug, graph_iri, description?)` | Register + bind a graph to a space |
| `brainkb_delete_space(slug, confirm_slug)` | **SuperAdmin only, irreversible.** Delete a space and everything in it: its graphs, their ingestion-history (delta) graphs, registry entries, members, access rules, search entries and SynthScholar reviews — and every subspace below it, the same way. Each deletion is recorded in provenance. `confirm_slug` must equal `slug` |
| `brainkb_read_space(slug)` | Read a space's RDF (JSON-LD) |

### Ingest & jobs
| Tool | What it does |
|------|--------------|
| `brainkb_ingest_text(graph_iri, data, sha256?, expected_bytes?)` | Ingest raw RDF text → `job_id`. For RDF you authored in-session; declare `sha256` and the write is refused if the bytes changed in transit |
| `brainkb_ingest_upload(graph_iri, upload_id)` | Ingest a file staged via `POST /upload` — **the route for a large local file**; the client streams the bytes, the server ingests them |
| `brainkb_upload_status(upload_id)` / `brainkb_list_uploads()` / `brainkb_discard_upload(id)` | Track or drop staged uploads |
| `brainkb_ingest_files(graph_iri, [paths], max_concurrency?)` | Ingest RDF files (TTL/JSON-LD/…) → `job_id`. Streams large uploads (up to ~5 GB/user); no byte cap, only a file-count cap |
| `brainkb_list_jobs(limit?)` / `brainkb_job_status(job_id)` | Ingest status |
| `brainkb_recover_job(job_id)` | Recover a stuck/errored job |

### SynthScholar reviews
A SynthScholar run's output directory is ingested like any other data — into a space, as you, under the space's write rules — and read under its read rules.

| Tool | What it does |
|------|--------------|
| `brainkb_synthscholar_ingest(output_dir, space_slug)` | Ingest a run's **output directory** (holding `review.json` and `review.ttl`) into a space (owner/editor). A review is unique per space — the same run can go into several. Its graph `https://brainkb.org/synthscholar/<space>/reviews/<protocol.review_id>/` is registered in the space; `review.ttl` plus an import record (PROV-O: who, when, every kept file with media type, size, sha256, what was left out) are ingested as a job → `job_id`. Everything but `work/` is kept for the review's page. Once per review per space (409 after). Reads the MCP server's filesystem, like `brainkb_ingest_files` (`MCP_INGEST_ROOT`) |
| `brainkb_synthscholar_list_reviews(space?, q?)` | Ingested reviews you can read (public spaces: anyone); `q` matches title or research question |
| `brainkb_synthscholar_get_review(review_id)` | One review: graph, space, files kept, the run's search log and verification, screening basis, full-text retrieval |
| `brainkb_synthscholar_studies(review_id, q?, full_text?, source?, rob?, year_from?, year_to?, with_abstract?)` | Included studies, filtered — e.g. read from the abstract only (`full_text=false`), via EZproxy, high risk of bias |
| `brainkb_synthscholar_screening(review_id, stage?, decision?, assessed_on?, reason?, q?, pmid?)` | The screening audit trail, filtered, with counts by stage/decision, what decisions were judged on, and exclusion reasons by criterion (`EC2` …) |
| `brainkb_synthscholar_evidence(review_id, q?, claim?, pmid?, grounded?)` | Evidence spans behind the review's claims, and whether each quote was matched in the source |
| `brainkb_synthscholar_records(review_id, kind, q?, study?, fields?)` | Per-study `charting` answers, critical `appraisal` by domain, or `narrative` rows; `q` searches the answers (e.g. "neo4j") |
| `brainkb_synthscholar_text(review_id, section?)` | The review's own text: abstract, introduction, synthesis, bias, limitations, conclusions, search queries, per-group analysis |
| `brainkb_synthscholar_find_study(doi?, pmid?, title?)` | Which reviews you can read include or screened a study, and what happened to it in each |

All of these read under the space's rules (public spaces need no login) and are paged (`total`, ≤200 per call). Each takes an optional `space`: needed only when the same review is in several spaces you can read (the 409 names them).

### Read / search / provenance
| Tool | What it does |
|------|--------------|
| `brainkb_search(q, space?, limit?, offset?)` | Access-filtered full-text search |
| `brainkb_list_registered_graphs()` | List visible registered graphs |
| `brainkb_sparql(query, limit?, offset?)` | Arbitrary SPARQL (**admin** role). A SELECT without its own LIMIT comes back a page at a time; `page.next_offset` says where to continue (see [Concurrency & large results](#concurrency--large-results)) |
| `brainkb_qa_list(category?, search?)` | No args: menu of QA categories with descriptions. With `category`/`search`: matching canned questions and their parameters |
| `brainkb_qa_run(query_id, params?, limit?, offset?)` | Run a canned question; params are validated and escaped. Same role and paging as `brainkb_sparql`. Adding queries: [guide.md](guide.md) |
| `brainkb_provenance_job(job_id)` | PROV-O bundle for a job |
| `brainkb_provenance_graph(graph_iri)` | PROV-O history for a graph |
| `brainkb_delta(job_id)` | Exact triples a job added |
| `brainkb_delta_history(graph_iri)` | A graph's change history |
| `brainkb_delta_compare(job_a, job_b)` | Diff two jobs' deltas |

QA categories: `named_entities` (entities, mentions, mappings, claims, extraction
audit), `resources` (the resource catalogue: scope, assumptions, versions,
maintenance) and `resource_entity_bridge` (questions that span both, when the two
exports live in different named graphs — scope against the entities a paper
actually grounds, shared evidence passages, and cross-graph provenance such as
whether both pipelines read the same document version). Bridge queries take two
graph parameters, `resource_graph` and `entity_graph`; `rb_paired_graphs` finds
which pair holds both halves. Offline check against Turtle exports:
`test_qa_queries.py` (see [guide.md](guide.md)). Example questions to ask, and
which query each one routes to: [resource_entity_bridge_questions.md](resource_entity_bridge_questions.md).

### NeuroSchema (standards catalog)
[NeuroSchema](https://neuroschema.org) catalogs neuroscience ontologies, schemas, vocabularies, atlases and data standards, and scores each one (0–100, grades A–E) on FAIR principles, ontology quality, maintenance and adoption. These tools answer "which standard should I use, and how good is it?"; they do not query BrainKB's graphs.

| Tool | What it does |
|------|--------------|
| `brainkb_neuroschema_overview()` | The catalog in numbers: resources, grades, and every category, kind, format and species with its count (the values `search` filters on), the latest evaluation run and the rubric's criteria |
| `brainkb_neuroschema_search(q?, category?, kind?, grade?, format?, species?, tag?, include_legacy?, sort?, limit?, offset?)` | Find resources by free text (every word must match) and filters; each result has its grade, score and FAIR points |
| `brainkb_neuroschema_get(resource, include_evidence?, include_steps?)` | One resource in full, by id, acronym or name: links, license, modules, tools, the evaluation per criterion with the steps behind each point, quality checks, adopters, imports and reuse, recent changes. `include_evidence` adds the raw facts from each source and the PROV-O record |
| `brainkb_neuroschema_history(resource, limit?, offset?)` | Its score, grade, version and metrics in every archived evaluation run, and what changed between runs |
| `brainkb_neuroschema_connections(resource?, layer?, scope?, limit?, offset?)` | The ecosystem graph: what a resource is linked to ("DANDI accepts data in NWB"), with each link's source and evidence, bridges between communities first. No `resource`: the graph in numbers and its most connected resources |
| `brainkb_neuroschema_embed(resource?, select?, hide_communities?, hide_layers?, controls?, theme?, label_text?, header_text?, height?)` | Code to show the ecosystem graph elsewhere ([neuroschema.org/api-docs/#embed](https://neuroschema.org/api-docs/#embed)): an interactive `<iframe>` for web pages and a self-contained SVG picture (HTML and Markdown) for READMEs and slides. With `resource`, that resource and what it links to; without, the whole graph |
| `brainkb_neuroschema_contributors(person?, resource?, limit?, offset?)` | Who added and updated catalog records |
| `brainkb_neuroschema_runs(run_id?, limit?, offset?)` | Archived evaluation runs; with `run_id`, what that run evaluated |

No login, and nothing is sent to the BrainKB backend: NeuroSchema has no query API, so [neuroschema.py](neuroschema.py) reads the open JSON files the site publishes ([neuroschema.org/api-docs](https://neuroschema.org/api-docs/)). The catalog grows with contributions, and the tools are built for that:

- Search runs over the site's compact `search-index.json`; a full record is fetched one resource at a time (`/o/<id>/entry.json`) and kept in a bounded cache. The whole `catalog.json` is never downloaded.
- Categories, kinds, formats and species are read from the data, not listed in the code, so new ones appear without a release. Filters match case-insensitively on words (`category="anatomy"`, `kind="data standard"`).
- Every list is paged (`limit` ≤ 100, `page.next_offset`).
- Files are cached for `NEUROSCHEMA_CACHE_TTL_SEC` and then revalidated with `If-None-Match`, so an unchanged file costs a `304`. If the site cannot be reached, the last copy is returned with a `stale` note.

| Env | Default | |
|-----|---------|---|
| `NEUROSCHEMA_URL` | `https://neuroschema.org` | Site to read. Set by the deployment only; callers cannot change it |
| `NEUROSCHEMA_CACHE_TTL_SEC` | `600` | Seconds before a cached file is revalidated |
| `NEUROSCHEMA_ENTRY_CACHE` | `256` | Full records and run snapshots kept in memory |
| `NEUROSCHEMA_MAX_FILE_BYTES` | `50000000` | Largest file accepted |

The container needs outbound HTTPS to `neuroschema.org`. The tools count against the `read` rate-limit bucket and keep answering during BrainKB maintenance. Offline test: `pytest test_neuroschema.py`.

### Authorization / RBAC (query_service)
| Tool | What it does |
|------|--------------|
| `brainkb_list_capabilities()` | (Admin) Catalog of KG capabilities — all / grantable / admin-only + meanings |
| `brainkb_capabilities(member)` | (Admin) A user's roles / effective capabilities / grants |
| `brainkb_grant_capability(member, capability)` / `brainkb_revoke_capability(...)` | (Admin) Delegate/revoke a capability to an **individual** |
| `brainkb_role_capabilities(role)` | (Admin) Capabilities granted to a role/group |
| `brainkb_grant_role_capability(role, capability)` / `brainkb_revoke_role_capability(...)` | (Admin) Grant/revoke a capability to a whole **group/role** (e.g. `uk_collaborator`) |
| `brainkb_list_access_rules(slug)` | List a space's fine-grained access rules |
| `brainkb_add_access_rule(slug, action, subject_type, subject_value)` | Add a per-space rule (read/write/manage × global_role/member/space_role) — a write rule GRANTS a group ingest into that space |
| `brainkb_remove_access_rule(slug, rule_id)` | Remove a per-space access rule |

### Reserved named graphs (Admin/SuperAdmin)
A reserved graph IRI (or every IRI under a reserved prefix) can be registered or bound to a space only by an Admin/SuperAdmin, or, when reserved for a space, by that space's managers/editors. BrainKB's own metadata and provenance graphs are always reserved and can't be bound by anyone.
| Tool | What it does |
|------|--------------|
| `brainkb_list_reserved_graphs()` | List reservations, including the built-in system ones |
| `brainkb_reserve_graph(iri, match_type="exact", reason?, space_slug?)` | Reserve one IRI (`exact`) or a prefix (`prefix`), optionally for one space; lists graphs already bound |
| `brainkb_unreserve_graph(reservation_id)` | Remove a reservation (system ones can't be removed) |

### Admin user management (usermanagement service, `:8004`)
Require an **Admin/SuperAdmin** role and an authenticated caller (`BRAINKB_TOKEN`, `brainkb_login`, or an `Authorization` header).
Assigning/removing the `Admin` role and banning an Admin are **SuperAdmin-only**.
| Tool | What it does |
|------|--------------|
| `brainkb_list_users(q?, role?, limit?)` | List users/profiles |
| `brainkb_available_roles()` | List roles/groups |
| `brainkb_create_role(name, category?, description?)` | Create a role/group/category (e.g. `uk_collaborator`) |
| `brainkb_assign_role(email, role)` / `brainkb_remove_role(email, role)` | Assign/remove a role by email (Admin role = SuperAdmin-only) |
| `brainkb_list_permissions()` | List usermanagement permissions (resource/action) |
| `brainkb_create_permission(name, resource, action, description?)` | Add a new permission |
| `brainkb_activate_user(email)` / `brainkb_deactivate_user(email)` | Activate/deactivate login access |
| `brainkb_ban_user(email, reason)` / `brainkb_unban_user(email)` | Ban/unban — the removal mechanism (**no hard delete**; reversible) |

## Rate limiting & payload guards

The server applies an in-process, **per-caller** fixed-window rate limit (keyed by
source IP — `X-Forwarded-For` / `X-Real-IP` / socket peer) plus payload guards, as
a first line of defence against abuse / brute-force / floods on the hosted remote.
It is **per-process** (each worker has its own counters) and is **not** a
substitute for an edge proxy / WAF / API gateway for real DDoS. `stdio` (local) is
exempt, and so are **Admin / SuperAdmin** callers: their access token's signature is
verified against usermanagement's JWKS before its `roles` claim counts (an
unverified claim is one anyone can write), and the result is remembered per
credential — never per address — for at most 5 minutes. Over-limit calls return HTTP `429` (`Retry-After` set); a full server
returns a retryable `503`. Tool errors carry `retryable: true` and
`retry_after_sec`, and the landing page lists the limits so clients can pace
themselves.

**These limits protect the process, not the network.** A real DDoS saturates the
load balancer or the instance before any Python runs. On AWS, put a WAF rate-based
rule (e.g. 2,000 requests per 5 minutes per IP) on the ALB in front of
`mcp.brainkb.org`; AWS Shield Standard is on by default. Behind nginx instead,
`limit_req` / `limit_conn` do the same job.

| Env | Default | Limits |
|-----|---------|--------|
| `MCP_RATELIMIT_ENABLED` | `true` | Master switch (`false` to disable) |
| `MCP_RATELIMIT_WINDOW_SEC` | `60` | Window length (seconds) |
| `MCP_RATELIMIT_AUTH_PER_MIN` | `8` | `brainkb_login` / `brainkb_globus_login` (brute-force) |
| `MCP_RATELIMIT_WRITE_PER_MIN` | `40` | mutations / ingest |
| `MCP_RATELIMIT_READ_PER_MIN` | `120` | reads |
| `MCP_RATELIMIT_ADMIN_PER_MIN` | `30` | usermanagement admin calls |
| `MCP_MAX_INGEST_BYTES` | `10000000` | max **raw-text** ingest size (0 = unlimited; Admin / SuperAdmin exempt); file ingest is **not** capped |
| `MCP_MAX_INGEST_FILES` | `50` | max files per `brainkb_ingest_files` call (Admin / SuperAdmin exempt) |
| `MCP_RATELIMIT_HTTP_PER_MIN` | `600` | every HTTP request per address, before any MCP handling (`/healthz` exempt) |
| `MCP_RATELIMIT_SESSIONS_PER_MIN` | `30` | new MCP sessions per address (each holds server memory until closed) |
| `MCP_MAX_INFLIGHT_PER_CALLER` | `6` | tool calls one caller (credential, else address) may have running or waiting |
| `MCP_TOOL_QUEUE_MAX` | `64` | calls that may wait for a free worker; more get a retryable `503` |
| `MCP_TOOL_QUEUE_WAIT_SEC` | `30` | longest wait for a worker (a running call is never cut off) |
| `MCP_MAX_CONNECTIONS` | `1000` | open connections; uvicorn answers `503` past it |
| `MCP_RATELIMIT_MAX_KEYS` | `20000` | distinct callers tracked per window; once full, new callers are refused for the rest of the window rather than growing the map without bound |

**`X-Forwarded-For` is only believed from `MCP_TRUSTED_PROXIES`** (see below). It
is a caller-supplied header, so honouring it from any peer would let one client
present a fresh identity per request — bypassing every limit including the
brute-force bucket — and let it pin a *victim's* IP to exhaust their quota. With
the list empty, limits key on the socket peer, which means everything arriving
through a reverse proxy shares one bucket. Set it when you deploy behind one.

## Concurrency & large results

**Tool calls run in parallel.** Every tool is a blocking function, and FastMCP runs
a blocking tool directly on the server's single event loop — so one slow call (a
large SPARQL query, an ingest) used to stall every other session, `/healthz` and
the OAuth pages until it finished, which looked like "MCP is not responding" with
several clients while the host sat idle. Tools now run in a worker-thread pool;
calls beyond `MCP_TOOL_THREADS` wait for a free slot instead of spawning more
threads. Each call still resolves its own caller's identity.

**Backend connections are reused.** All backend calls share one pooled HTTP client
(keep-alive) instead of opening a connection per call. It stores no cookies, so
nothing from one caller's response can reach another caller's request. A PAT or
refresh token sent in the `Authorization` header is exchanged once and the access
token reused for up to 5 minutes (never past its expiry), instead of one
usermanagement round trip per tool call — which also means a revoked PAT can keep
working here for up to 5 minutes.

**Large results come back progressively.** No result is allowed to flood the
agent's context:

- `brainkb_sparql` / `brainkb_qa_run`: a `SELECT` that sets no `LIMIT`/`OFFSET` of
  its own is sent with `LIMIT` and `OFFSET`, so the triplestore never builds an
  unbounded answer. The response carries `page: {limit, offset, returned,
  has_more, next_offset}`; call again with `offset=next_offset` for the next page.
  Add `ORDER BY` for stable pages. Queries that slice themselves run as written.
- Any tool: a result over `MCP_MAX_RESULT_BYTES` (measured as sent, i.e. indented
  JSON) is cut to its leading rows — SPARQL bindings, a list's items, a JSON-LD
  `@graph` — with a `truncated` note (rows returned out of how many, and how to get
  the rest; for a SPARQL page `next_offset` moves to the first row left out). A
  result with no rows to cut returns a text preview of its start.

| Env | Default | Meaning |
|-----|---------|---------|
| `MCP_TOOL_THREADS` | `32` | tool calls running at once |
| `MCP_HTTP_MAX_CONNECTIONS` | `100` | pooled backend connections |
| `MCP_HTTP_MAX_KEEPALIVE` | `20` | idle connections kept open |
| `MCP_MAX_RESULT_BYTES` | `80000` | largest tool result (0 = no cap); keeps results under common client limits such as Claude Code's 25k tokens |
| `MCP_SPARQL_PAGE_SIZE` | `500` | rows per page when the query sets no LIMIT and the caller passes no `limit` |
| `MCP_SPARQL_MAX_PAGE` | `5000` | largest `limit` a caller may ask for |

The server is still one process: these settings let it serve many clients at
once, but a single heavy query still costs the triplestore what it costs. Watch
query_service and Oxigraph when many agents run large queries together.

## Hardening the hosted remote

The `streamable-http` remote is reachable by anonymous callers and performs **no
transport-level authentication** — every access decision happens downstream in the
backend. Three inputs are therefore treated as hostile:

| Env | Default | What it guards |
|-----|---------|----------------|
| `MCP_ALLOWED_BASE_URLS` | *(only `BRAINKB_URL`)* | Backends a caller may select via the `X-BrainKB-Base-URL` header or a tool's `base_url` argument |
| `MCP_TRUSTED_PROXIES` | *(empty)* | Peers whose `X-Forwarded-For` / `X-Real-IP` is believed |
| `MCP_INGEST_ROOT` | *(unset → file ingest disabled on http)* | Directory `brainkb_ingest_files` and `brainkb_synthscholar_ingest` may read from |
| `MCP_UPLOAD_ENABLED` | `true` | `POST /upload` staging endpoint (authenticated) |
| `MCP_UPLOAD_DIR` | `<tmp>/brainkb-uploads` | where staged uploads live |
| `MCP_UPLOAD_MAX_BYTES` | `5000000000` | 5 GB per file, for everyone |
| `MCP_UPLOAD_TOTAL_BYTES` | `20000000000` | across all staged uploads (Admin / SuperAdmin exempt) |
| `MCP_UPLOAD_DISK_RESERVE_BYTES` | `1000000000` | free disk no upload may eat into, admins included (0 disables) |
| `MCP_UPLOAD_TTL_MIN` | `360` | stale uploads are swept |
| `MCP_ALLOW_SHARED_IDENTITY` | `false` | Opt in to `BRAINKB_TOKEN` as an ambient identity (single-user HTTP only) |
| `MCP_PUBLIC_HOST` | *(empty → from the request, see [Landing page address](#landing-page-address-main-vs-sandbox))* | Public hostname the landing page puts in its sample commands |
| `MCP_OAUTH_ENABLED` | `true` | OAuth for connector apps (discovery, automatic client registration, sign-in page); see [Connecting apps](#connecting-apps-perplexity-claudeai-chatgpt--oauth) |
| `MCP_OAUTH_SECRET` | *(unset → random per process)* | Key that signs client IDs and encrypts auth codes and refresh tokens. **Set it on every hosted deployment** |

**Backend URL allowlist.** The base URL is the *destination of requests that carry
credentials* — the caller's bearer token, the env PAT, a session's stored
password. Accepting an arbitrary value would give any caller SSRF (fetch
`169.254.169.254`, internal load balancers, anything in the VPC, with the response
body returned to them) *and* credential exfiltration (the token-exchange helpers
POST `BRAINKB_TOKEN` to that host). Only `BRAINKB_URL` and entries in
`MCP_ALLOWED_BASE_URLS` are honoured; anything else is refused with a clear error.
Loopback is additionally allowed under stdio, where the caller is the local user.

Leaving it **unset is the tightest setting**, and is the right answer when the MCP
runs on the same host as the BrainKB stack (`BRAINKB_URL=http://host.docker.internal:8010`)
— that host is then the only backend any caller can reach. Add entries only for a
second backend you genuinely own:

```bash
# pair each backend with its usermanagement URL — the :8010 -> :8004 convention
# never applies to an https host, so an unpaired https entry has no way to reach
# usermanagement and the admin/login tools will fail against it
MCP_ALLOWED_BASE_URLS=https://queryservice.example.org=https://usermanagement.example.org
```

Never list the MCP's own hostname (`mcp.brainkb.org`): it is this server, not a
backend, so it would point credentialed calls back at itself.

**Ingesting a large file through the remote.** MCP tool arguments are written by the
model, so a file routed through one has to be re-emitted token by token — unusable for
a real file. The bytes get their own path instead: your HTTP client streams the file to
`POST /upload`, and the server ingests it through the same `/insert/files/…` call the
tools already make.

```python
import requests, hashlib, pathlib

TOKEN = "brainkb_pat_..."                       # or a refresh token
f = pathlib.Path("review.ttl")

r = requests.post(
    "https://mcp.brainkb.org/upload",
    params={"filename": f.name,
            "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
            "graph": "https://brainkb.org/graph/my-lab/"},   # omit to stage only
    headers={"Authorization": f"Bearer {TOKEN}"},
    data=f.open("rb"),          # streamed off disk, never buffered in memory
)
print(r.json())   # 202 {"upload_id": "up_...", "state": "submitting"}
```

With `graph` set the server submits the ingest itself and answers immediately — upload
and forget; poll `brainkb_upload_status(upload_id)` until it reports a `job_id`.
Without it you get a staged `upload_id` to pass to
`brainkb_ingest_upload(graph_iri, upload_id)`.

Up to **5 GB per file**. The endpoint is authenticated through the same token path as
the tools, requires the `write` scope the ingest API requires, and an upload can only
be ingested by the identity that created it. For a file that already sits on the server
host, `MCP_INGEST_ROOT` + `brainkb_ingest_files` still works.

What NOT to do, in either case: reproduce the file's RDF into `brainkb_ingest_text`.
Ingest is append-only — no delete for triples, no unregister for a graph — dense
Turtle does not survive transcription intact, and splitting one document across
calls breaks blank-node identity (bnode labels are document-scoped, so a shared
bnode becomes two nodes and its triples detach) while still parsing cleanly. That
failure is invisible until someone counts triples, and permanent once written.
Reconcile `brainkb_delta(job_id)` against a count you knew in advance.

**File ingest resolves paths on the SERVER.** `brainkb_ingest_files(paths)` opens
those paths in the *MCP process*, not on the caller's machine. Over stdio that's
the same machine and is the point of the tool. Over http it would let a remote
caller ingest `/proc/self/environ` (leaking `BRAINKB_TOKEN`), `/app/server.py`, or
mounted secrets into a graph they own and read it back with `brainkb_read_space` —
so it is **disabled unless `MCP_INGEST_ROOT` confines it**. Symlinks are resolved
before the check, so they cannot point out of the root.

**`BRAINKB_TOKEN` is ignored on http** unless `MCP_ALLOW_SHARED_IDENTITY=true`. It
is an *ambient* credential with the same identity-shadowing problem that got
`BRAINKB_EMAIL`/`BRAINKB_PASSWORD` auto-login removed: a caller who sends no
credential of their own would silently execute as the token's owner.

The server prints a warning to stderr at startup for each of these that is
configured in a weakening way.

Large-file ingest (TTL/JSON-LD up to ~5 GB per user) streams from disk with
read/write timeouts disabled, so big uploads are not aborted. The **backend** must
also allow it — ensure the query_service reverse proxy / load balancer permits
large request bodies and a long enough idle timeout.

## Install

```bash
cd brainkb_mcp
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set BRAINKB_URL (and optionally BRAINKB_TOKEN for local use)
```

## Run (standalone, stdio — local testing)

```bash
python server.py            # stdio (default)
```

Later, to serve the hosted remote:

```bash
MCP_TRANSPORT=streamable-http MCP_HOST=0.0.0.0 MCP_PORT=8080 python server.py
# front with TLS at https://mcp.brainkb.org/mcp
```

## Authentication (multi-user safe, single sign-on)

BrainKB uses **single sign-on**: one login mints a short-lived **refresh token**,
which is exchanged on demand for a narrow, per-service **access token**
(`aud=query_service`, `aud=usermanagement`, …). A token minted for one service
can't be replayed against another. The MCP does this exchange for you — a single
`brainkb_login` now covers both knowledge-graph and admin (usermanagement) tools,
no second login. If the backend has no SSO, it falls back to legacy per-service
`/api/token` automatically.

Auth is resolved **per call**, so the hosted remote can serve many users without
one caller's credentials leaking to another. Resolution order:

1. **`Authorization: Bearer <token>` header** on the inbound request — the
   preferred, **stateless** way for the multi-user remote. A **PAT** or a
   **refresh token** here unlocks every service (the MCP exchanges it per
   service); a single **service access token** works for that service. An
   optional `X-BrainKB-Base-URL` header selects the backend — but only from the
   configured allowlist (see [Hardening](#hardening-the-hosted-remote)).
2. **`BRAINKB_TOKEN` env — a Personal Access Token** (`brainkb_pat_…`). The
   recommended way to stay logged in across tasks/sessions *locally*: it
   authenticates per-call, so it survives when an in-session login would not.
   **Ignored on the streamable-http remote** unless
   `MCP_ALLOW_SHARED_IDENTITY=true`, since there it is an ambient identity that
   anonymous callers would inherit.
3. **Per-session login** — `brainkb_login(email, password)` (or
   `brainkb_globus_login` → `brainkb_finish_login`, or `brainkb_use_token`) caches
   the credential for *that MCP session only*.

There is **no email/password auto-login** — a baked-in `BRAINKB_EMAIL`/
`BRAINKB_PASSWORD` was removed because it could silently shadow a real login and
mis-attribute actions. Use a PAT, an explicit login, or an `Authorization` header.

**Onboarding = first login (no self-registration).** New users are created
automatically the first time they sign in with **Globus/ORCID/GitHub**
(`brainkb_globus_login` → `brainkb_finish_login`); there is no separate register
step (the backend `/api/register` is disabled). Password login (`brainkb_login`)
works for accounts that already exist.

### Connecting apps (Perplexity, claude.ai, ChatGPT) — OAuth

Connector apps add a remote MCP server by URL alone. They read the server's OAuth
metadata, register themselves (dynamic client registration, RFC 7591), send the
user to a sign-in page, and receive a token. Without this, the app asks for a
client ID and secret by hand ("Server does not support automatic registration").

In the app, enter the MCP URL, choose **OAuth**, and leave client ID and secret
empty:

| Deployment | MCP server URL |
|---|---|
| Main | `https://mcp.brainkb.org/mcp` |
| Sandbox | `https://mcp.sandbox.brainkb.org/mcp` |

The app then opens a BrainKB sign-in page (`/oauth/login`) that names the app and
where access will be sent. The user signs in with Globus, ORCID or GitHub, or
pastes a one-time code or a Personal Access Token. The token the app receives is
the user's own BrainKB credential, sent as `Authorization: Bearer` on each MCP
request, so it is resolved exactly like option 1 above.

Routes, all unauthenticated: `/.well-known/oauth-protected-resource[/mcp]`,
`/.well-known/oauth-authorization-server[/mcp]`, `/register`, `/authorize`,
`/token`, `/oauth/login`, `/oauth/callback`. The issuer follows the same host
rules as the [landing page](#landing-page-address-main-vs-sandbox), so each
deployment advertises its own address.

**`MCP_OAUTH_SECRET`.** Nothing is stored server-side: client IDs are signed, and
auth codes and refresh tokens are encrypted, with keys derived from this secret.
That is why it must be set:

- **Unset:** a random key is generated at startup (and a warning logged). Every
  restart or redeploy invalidates all registered apps and refresh tokens, so users
  must reconnect. With more than one replica, a request that lands on a different
  replica fails.
- **Set:** apps stay connected across restarts, and all replicas of one
  deployment share it.

Generate one per deployment and keep it in the secret store, not in the image:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Use **different** secrets for main and sandbox, so a client or token issued by one
is rejected by the other. Rotating the secret disconnects every app (they re-run
sign-in); it does not affect PATs or BrainKB refresh tokens themselves.

**Sign-in round trip.** The sign-in buttons use usermanagement's CLI OAuth with
`return_to=https://<host>/oauth/callback`, so the browser comes back without a
copy-paste step. usermanagement only honours URLs listed in
`USERMANAGEMENT_CLI_RETURN_URLS` (default: the main and sandbox
`/oauth/callback` URLs). An older usermanagement shows the one-time code instead;
the user presses Back and pastes it into the sign-in page.

Set `MCP_OAUTH_ENABLED=false` to turn all of this off; the header, PAT and
in-session login paths keep working either way.

> **Known issue (to fix later): a connector stops working after its token goes stale.**
> Using the MCP server on its own works: in-session login, PATs and the
> `Authorization` header are all fine. The problem only appears when an app
> connected through OAuth (e.g. claude.ai) is combined with an in-session login
> (`brainkb_globus_login` / `brainkb_finish_login`, as the BrainKB skills do):
>
> - The connector's token *is* a usermanagement refresh token. It has a fixed
>   12h life (`USERMANAGEMENT_REFRESH_TOKEN_TTL_MIN`), and `exchange_refresh_token`
>   in `oauth_server.py` only re-wraps that same token, so it never gets a new one.
> - Once that token expires (or the usermanagement signing key changes),
>   `/api/auth/exchange` rejects it, and every call fails with
>   "Could not exchange the provided refresh token for '<audience>'".
> - `_token_for` gives the header priority over the session, so a fresh skill
>   login is ignored and `brainkb_whoami` reports "not signed in" straight after
>   signing in.
>
> **Workaround:** disconnect and reconnect the connector in the app's settings.
> **Planned fix:** fall back to the session login when exchanging the header
> token fails; log why `_exchange` / `_pat_exchange` failed; make an expired
> stored token return `invalid_grant` (or a 401 with `WWW-Authenticate`) so the
> app asks the user to sign in again by itself.

### Expiration — what lasts how long

| Credential | Lifetime | Notes |
|---|---|---|
| **Personal Access Token (PAT)** — `BRAINKB_TOKEN` | **3 days, SLIDING** (default) | Each use pushes expiry to *now + `USERMANAGEMENT_PAT_DEFAULT_DAYS`* (default 3); stays alive while you keep using it, expires after that many **idle** days. Hard ceiling = *created + `USERMANAGEMENT_PAT_MAX_DAYS`* (default 365). Revocable instantly (`brainkb_revoke_token`). Sliding is toggled by `USERMANAGEMENT_PAT_SLIDING`. |
| **Per-service access token** (internal, from exchange) | `USERMANAGEMENT_ACCESS_TOKEN_TTL_MIN` (default 15 min) | Short-lived; the MCP re-exchanges automatically. You never handle it. |
| **Refresh token** (in-session login) | `USERMANAGEMENT_REFRESH_TOKEN_TTL_MIN` (default 12h), capped by MCP `MCP_SESSION_TTL_MIN` (default 720 min) | Cached for that MCP session only; does **not** persist across tasks on the hosted remote — use a PAT for that. |
| **OAuth paste-code** (`brainkb_globus_login`) | ~10 min, **single-use** | Only a handle swapped once for a refresh token; high-entropy (`USERMANAGEMENT_CLI_CODE_LEN`, default 20 chars ≈ 98 bits). |

**To stay logged in across tasks** (no re-prompt): log in once, run
`brainkb_create_token`, and set the returned `brainkb_pat_…` as `BRAINKB_TOKEN`
in your MCP config. Thanks to sliding expiry it keeps working for 3 days of
activity and self-extends; leave it unused 3 days and it expires — mint a new one.

**In-session logins expire — and don't cross sessions.** A cached in-session
login lasts until its refresh token expires (`USERMANAGEMENT_REFRESH_TOKEN_TTL_MIN`,
default 12h), hard-capped by `MCP_SESSION_TTL_MIN` (default 720). On the hosted
`streamable-http` transport a *new task/conversation* is a new session, so an
in-session login won't carry over — that's expected; use a PAT. `brainkb_whoami`
reports `session_expires_in_min`.

There is **no shared/global token**. The `user_id` sent to the backend is derived
from the caller's own token (`sub` claim), and the backend independently verifies
the token and enforces space access — so a wrong/forged token is rejected, never
served from another user's context.

## Docker / AWS hosting

The image runs the server as the **streamable-http remote** (uvicorn on
`0.0.0.0:8080`, MCP endpoint at `/mcp`).

### Build & run locally

```bash
docker build -t brainkb-mcp:local .
# point at a query_service on the host (Docker Desktop):
BRAINKB_URL=http://host.docker.internal:8010 docker compose up
# MCP now at http://localhost:8080/mcp
```

Required/runtime env:

| Var | Default | Notes |
|-----|---------|-------|
| `MCP_TRANSPORT` | `streamable-http` | keep for hosting |
| `MCP_HOST` / `MCP_PORT` | `0.0.0.0` / `8080` | bind *inside* the container |
| `BRAINKB_URL` | `http://localhost:8010` | **must** be set to your reachable query_service |

Plus the guards in [Hardening the hosted remote](#hardening-the-hosted-remote) —
at minimum `MCP_TRUSTED_PROXIES` (your ALB/nginx source IPs, else X-Forwarded-For
is ignored and rate limits key on the proxy), `MCP_ALLOWED_BASE_URLS` if the
deployment serves more than one backend, and `MCP_INGEST_ROOT` **only if** you want
`brainkb_ingest_files` enabled on the remote (it's disabled otherwise). Leave
`MCP_ALLOW_SHARED_IDENTITY` unset unless it's a single-user deployment.

> The compose file publishes the port as `127.0.0.1:8080:8080`. The MCP speaks
> plaintext HTTP and does no transport-level auth, so the reverse proxy that
> terminates TLS should be the only thing that can reach it. Don't widen that
> binding without a security group or firewall in front.

### Deploy on AWS (ECR + ECS/Fargate behind ALB)

```bash
# 1. push to ECR
aws ecr create-repository --repository-name brainkb-mcp
docker tag brainkb-mcp:local <acct>.dkr.ecr.<region>.amazonaws.com/brainkb-mcp:latest
aws ecr get-login-password --region <region> | docker login --username AWS --password-stdin <acct>.dkr.ecr.<region>.amazonaws.com
docker push <acct>.dkr.ecr.<region>.amazonaws.com/brainkb-mcp:latest
```

2. Run it as an ECS/Fargate service (task container port **8080**), with env
   `BRAINKB_URL` set to the query_service (e.g. an internal ALB / service URL).
3. Front it with an **Application Load Balancer terminating TLS**; target group →
   container port 8080. Route53 `mcp.brainkb.org` → ALB. This is the registry
   remote URL `https://mcp.brainkb.org/mcp`.
4. Target-group **health check**: HTTP `GET /healthz` with the default `200`
   matcher. It is liveness only — it deliberately does not probe the query_service,
   so a backend blip won't cycle healthy MCP tasks, and nobody can use the health
   endpoint to hammer the backend. (TCP on 8080 also works; `GET /mcp` with a
   `400-499` matcher works too, since a bare GET returns 406.)

Three public, unauthenticated routes exist for humans and load balancers:

| Route | Response |
|-------|----------|
| `GET /` | Landing page: what the server does, the `claude mcp add` command, the `/upload` example, a link to the BrainKB skill, and why `/mcp` returns 406 in a browser. Its status dot polls `/healthz` |
| `GET /logo.png` | The BrainKB logo (`static/brainkb/logo-light.png`); the landing page uses `/brainkb/logo-light.png` |
| `GET /favicon.ico`, `/favicon.svg`, `/apple-touch-icon.png`, `/site.webmanifest`, `/brainkb/*` | Brand icons from `static/` |
| `GET /healthz` | `200` `ok` — liveness for the target group |

None of them discloses configuration (no backend URLs, versions, or request echo),
because all are reachable without credentials. The landing page names a host only
from a fixed list, as described next.

#### Landing page address (main vs sandbox)

The landing page's sample commands (`claude mcp add … https://<host>/mcp` and the
`/upload` snippet) name the deployment they are served from. No per-deployment
edit is needed:

1. A visitor opens `https://mcp.sandbox.brainkb.org/`; the browser sends
   `Host: mcp.sandbox.brainkb.org`, and the proxy forwards it to the container.
2. The server matches that host against a fixed list: `mcp.brainkb.org` (main)
   and `mcp.sandbox.brainkb.org` (sandbox). A match is shown as is.
3. Anything else (localhost, a bare IP, a proxy's internal name, a forged
   `Host`) falls back to `mcp.brainkb.org`, so the page never tells people to
   register an address they cannot reach. A local run therefore shows the
   production address.

This relies on the proxy passing the original `Host` through (nginx:
`proxy_set_header Host $host;`; an ALB does by default). If yours rewrites it, set
the address explicitly with `MCP_PUBLIC_HOST`, which always wins:

| Deployment | `MCP_PUBLIC_HOST` |
|------------|-------------------|
| Main | `mcp.brainkb.org` (or leave empty) |
| Sandbox | `mcp.sandbox.brainkb.org` |

The web UI's `https://sandbox.brainkb.org/mcp` is a page of the BrainKB UI, not
this server; the sandbox MCP endpoint is `https://mcp.sandbox.brainkb.org/mcp`.
To add another public deployment, add its hostname to `_PUBLIC_HOSTS` in
`server.py` or set `MCP_PUBLIC_HOST` on it.

Notes for the ALB:
- **Auth pass-through**: the ALB forwards the `Authorization` header by default —
  that is how each user authenticates (see [Authentication](#authentication-multi-user-safe)).
- **Streaming**: streamable-http keeps long-lived responses; raise the ALB **idle
  timeout** (e.g. 300s) so streams aren't cut. Enable sticky sessions if you rely
  on per-session `brainkb_login` rather than header auth.
- Run it behind TLS only — tokens must not travel over plain HTTP.

### Hardened `.env` for a single-host (EC2) deployment

When the MCP container and the BrainKB stack share one instance and a reverse
proxy terminating TLS for `mcp.brainkb.org` is the only ingress:

```bash
# Backends — co-located stack, reached via the host gateway (not `localhost`,
# which inside the container is the container). This is also the ONLY backend
# any caller can reach, which is what keeps the allowlist below empty.
BRAINKB_URL=http://host.docker.internal:8010
USERMANAGEMENT_URL=http://host.docker.internal:8004

# Backend allowlist: leave UNSET. Only BRAINKB_URL is honoured, so
# X-BrainKB-Base-URL / base_url cannot redirect credentials anywhere.
# MCP_ALLOWED_BASE_URLS=

# The proxy's source address *as the container sees it*. Exact IPs or CIDRs.
#   * ALB straight to this instance — the ALB's subnet CIDRs (see below)
#   * proxy on the host, published 127.0.0.1:8080 — the compose network gateway:
#       docker network inspect brainkb_mcp_default \
#         --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}'   # e.g. 172.18.0.1
# Without this, every caller shares one rate-limit bucket.
MCP_TRUSTED_PROXIES=10.0.1.0/24,10.0.2.0/24

# Loopback publishing (the default) is unreachable from an ALB. Set this when the
# ALB forwards to the instance, and allow TCP 8080 only from the ALB's SG.
MCP_BIND_ADDR=0.0.0.0

# File ingest stays DISABLED (paths resolve on the server's filesystem). Set
# MCP_INGEST_ROOT only if you want it, and only to a dedicated upload dir.
# MCP_INGEST_ROOT=

# No ambient identity: BRAINKB_TOKEN is ignored here, and must stay unset in the
# image/compose env. Callers authenticate per request.
# MCP_ALLOW_SHARED_IDENTITY=false

# Address the landing page shows. Empty works when the proxy forwards Host; set it
# to pin the deployment: mcp.brainkb.org (main) or mcp.sandbox.brainkb.org (sandbox).
# MCP_PUBLIC_HOST=mcp.sandbox.brainkb.org

# Key for connector-app OAuth (Perplexity, claude.ai, ChatGPT). Required for apps
# to stay connected across restarts; use a different value per deployment.
#   python -c "import secrets; print(secrets.token_urlsafe(48))"
MCP_OAUTH_SECRET=<generated secret>
```

The proxy must set the forwarding header from what *it* observed —
`proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` (or
`X-Real-IP $remote_addr`). The MCP reads the **rightmost** `X-Forwarded-For`
entry, so anything a client prepends itself is ignored.

**No host-side proxy? Then the ALB is the proxy.** Its source addresses are ENI IPs
in the load-balancer subnets, and AWS adds or replaces those ENIs as the ALB
scales — so trust the **subnet CIDRs**, not a pinned IP list that will silently
stop matching:

```bash
aws ec2 describe-subnets --query 'Subnets[].CidrBlock' --output text \
  --subnet-ids $(aws elbv2 describe-load-balancers --names <lb-name> \
    --query 'LoadBalancers[0].AvailabilityZones[].SubnetId' --output text)
```

The ALB also has to *reach* the container, and the compose default publishes on
`127.0.0.1` — loopback, which only a proxy on the same host can use. Set
`MCP_BIND_ADDR=0.0.0.0` and make the **security group** the wall: TCP 8080 from the
ALB's security group only. This endpoint is plaintext and does no transport auth, so
an open 8080 is an open MCP — and note Docker's iptables rules bypass host firewalls
like `ufw`, which makes the security group the only boundary that actually holds.

Degradation is fail-safe in both directions: a wrong or stale entry means
`X-Forwarded-For` is ignored and limits key on the proxy (everyone shares one
bucket) — never that a forged header is believed. Unparseable entries are reported
at startup and not trusted.

### Maintenance mode

Use it for a deploy, an instance upgrade or backend work, so callers get a clear
"under maintenance, back by X" instead of unexplained errors. It switches on and off
**without a restart**; the state is a small JSON file (`MCP_MAINTENANCE_FILE`,
default `/var/lib/brainkb-mcp/maintenance.json`, on a named volume in compose).

```bash
# Announce ahead of time: everything still works, results carry a notice
docker exec brainkb-mcp python maintenance.py schedule --at 2026-12-20T14:00Z \
    --until 2026-12-20T15:00Z --message "Upgrading the graph database."
# Start now (or let the scheduled start take effect on its own)
docker exec brainkb-mcp python maintenance.py on --until 1h --message "Instance upgrade."
# Keep reads, pause writes (ingest, edits, admin changes, /upload)
docker exec brainkb-mcp python maintenance.py on --read-only --until 30m
docker exec brainkb-mcp python maintenance.py status
docker exec brainkb-mcp python maintenance.py off
```

An Admin/SuperAdmin can do the same from any MCP client with
`brainkb_set_maintenance` (useful on ECS, where `docker exec` is awkward).

| Phase | What callers see |
|-------|------------------|
| `scheduled` | Normal service. Tool results gain a `maintenance_notice` (a dict key, or a trailing line on text results); the landing page shows a banner |
| `maintenance` | Tool calls return a retryable `503` with `"maintenance": true`, the message, `ends_at` and `retry_after_sec`, which agents relay to the user. `read_only` refuses only writes. `/upload` answers `503` + `Retry-After` |
| both | `GET /status` returns JSON for monitors and status pages; `/healthz` stays `200` (so the load balancer keeps routing here) and adds `X-BrainKB-Status` |

- **Admins keep full access** during maintenance (verified the same way as the
  rate-limit exemption), so you can check the upgrade before switching it `off`.
- **It never ends by itself.** Past `ends_at` the notice says the work is running
  late; run `off` when you are done. An unreadable state file counts as *on*.
- **Several replicas:** each one reads its own file. Point `MCP_MAINTENANCE_FILE`
  at shared storage (EFS), or set it on every replica.
- **While the container itself is down** (being replaced by `docker compose up -d
  --build`), nothing in the MCP can answer, so the proxy has to. Use
  [deploy/nginx-maintenance.conf](deploy/nginx-maintenance.conf) with
  [deploy/maintenance.html](deploy/maintenance.html). Browsers get a page; `/mcp`
  and API callers get the same JSON shape as above. Behind an ALB, add a
  fixed-response listener rule for the length of the deploy.

Typical upgrade: `schedule` ahead of time, then let it start (or run `on`),
deploy (the flag survives the container swap on the volume), check the upgrade as
an admin, then run `off`.

### Credentials: local vs remote (important)

- **Local/dev** — put a PAT in a git-ignored `.env` as `BRAINKB_TOKEN` and skip
  the login tools entirely.
- **Remote/shared** — every user authenticates **per request** with their own
  `Authorization: Bearer <BrainKB token>` header (forwarded by the ALB). A
  baked-in `BRAINKB_TOKEN` is *ignored* on this transport, and there is no
  email/password auto-login, precisely so no caller can inherit a shared identity.
  Never commit credentials or put them in the image; if a genuine service identity
  is ever required, inject it from **AWS Secrets Manager** (ECS `secrets:`), not
  from a baked-in env var, and scope it minimally.

## Register with Claude Code

There are two ways to register: **stdio** (Claude Code launches the Python
process) or **HTTP** (Claude Code connects to the running Docker container). Use
whichever you prefer — both expose the same `brainkb_*` tools.

> Tools load at **session start** — after registering, open a **fresh** Claude
> Code session for the `brainkb_*` tools to appear. Use `--scope user` so the
> server is available from any directory (not just this project).

### A. Docker (HTTP / streamable-http) — recommended for testing the hosted setup

1. Run the container (publishes port 8080 and points at the query_service on the
   host — `host.docker.internal` resolves to your machine on Docker Desktop):

   ```bash
   cd brainkb_mcp
   BRAINKB_URL=http://host.docker.internal:8010 docker compose up -d
   # verify it's serving: 406 on a bare GET is expected (means "up")
   curl -o /dev/null -w "%{http_code}\n" http://localhost:8080/mcp
   ```

   Two gotchas this avoids: the port **must be published** (`docker ps` should show
   `0.0.0.0:8080->8080`, not just `8080/tcp`), and **`BRAINKB_URL` must be
   `host.docker.internal:8010`, not `localhost`** — inside the container
   `localhost` is the container, not your stack.

2. Register the HTTP endpoint (note the `/mcp` path):

   ```bash
   claude mcp add --scope user --transport http brainkb http://localhost:8080/mcp
   claude mcp list | grep brainkb        # -> brainkb: http://localhost:8080/mcp (HTTP) - ✔ Connected
   ```

3. Auth: call `brainkb_login(email, password)` / `brainkb_globus_login()`
   in-session, or `brainkb_use_token("brainkb_pat_…")`, or have your client send
   an `Authorization: Bearer` header. A container-level `BRAINKB_TOKEN` will
   **not** be used on this transport — see
   [Hardening the hosted remote](#hardening-the-hosted-remote).

### B. stdio (Claude Code launches the process directly)

```bash
claude mcp add --scope user brainkb --env BRAINKB_URL=http://localhost:8010 -- \
  /abs/path/brainkb_mcp/.venv/bin/python /abs/path/brainkb_mcp/server.py
```

Point `command` at the venv's `python` (so `mcp`/`httpx` resolve). No container
needed; the process talks to the query_service at `localhost:8010` directly.

### Notes

- Either way, remove/replace an existing registration first if the name clashes:
  `claude mcp remove brainkb`.
- …or copy `mcp.config.example.json` into your MCP client config (e.g. project
  `.mcp.json`) for the stdio variant.
- **Local only**: `localhost` registrations work in Claude Code **on this
  machine**. A cloud/claude.ai session can't reach them — that needs the hosted
  remote (AWS) with a public URL.

## Typical flow

1. `brainkb_login(email, password)` / `brainkb_globus_login()` (or set `BRAINKB_TOKEN` to a PAT for local use).
2. `brainkb_create_space("my-lab", "My Lab", "private")`.
3. `brainkb_add_space_graph("my-lab", "https://brainkb.org/graph/my-lab/")`.
4. `brainkb_ingest_text("https://brainkb.org/graph/my-lab/", "<ttl…>")` → `job_id`.
5. `brainkb_job_status(job_id)` until `done`.
6. `brainkb_search("term", space="my-lab")` / `brainkb_provenance_graph(iri)`.
7. Publish: `brainkb_set_space_visibility("my-lab", "public")`.

## Notes

- Ingestion is submit-and-forget: tools return a `job_id`; poll `brainkb_job_status`.
- Access control is enforced server-side: write requires space owner/editor; public
  spaces are readable anonymously; private-space data is never returned to non-members.
- **Anonymous read (no login).** A caller with no credential at all (no
  `Authorization` header, session login or `BRAINKB_TOKEN`) can still use
  `brainkb_list_spaces`, `brainkb_search` and `brainkb_read_space`; they see
  **public spaces only**. This is read-only by construction: only GETs to
  `/api/spaces`, `/api/spaces/{slug}/data` and `/api/search` may go out without a
  token (`_ANON_READ_PATHS`), and every write, admin, provenance and SPARQL tool
  still requires login. A credential that is *supplied but invalid/expired* is an
  error, never a silent fallback to the anonymous view.
- Scopes: reads need `read`, ingest/space-mutations need `write`, `brainkb_sparql`
  needs `admin`.
