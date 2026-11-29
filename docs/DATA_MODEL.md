# Data Model & First-Class Data Sets

> **Being replaced.** The agreed target data model is [`TARGET_SCHEMA.md`](TARGET_SCHEMA.md). This document still describes the current code and stays accurate until each part of the target lands; new schema work must match the target.

This is the canonical reference for every first-class data set in the M365 TCO
Tool, the relationships between them, and the **repeatable module contract** that
each one obeys. The goal is the one stated by the practice: build robust data
structures and repeatable CRUD modules so we never hand-roll a one-off
("snowflake") path every time we touch a particular piece of data.

Read this alongside:
- [`DATA_ARCHITECTURE.md`](DATA_ARCHITECTURE.md) — the law this model obeys:
  everything is a first-class object; minimize data that lives outside one.
- [`ENGINE_SPEC.md`](ENGINE_SPEC.md) — the language-neutral calculation algorithm.
- `backend/app/models.py` — the SQLAlchemy rendering of everything below.

---

## 1. Principles (why this document exists)

1. **One shape per data set.** Every first-class data set has exactly one schema,
   one identity strategy, one CRUD surface, one write-normalization path, and one
   provenance field. If you need the data somewhere new, you reuse that module —
   you do not invent a parallel representation.
2. **The Engagement is the aggregate root.** Almost all customer data is scoped to
   an Engagement and lives and dies with it. Global reference data (the SKU
   catalog, seed libraries) is the only thing that lives outside an engagement.
3. **Derive on write, never on read.** Money is normalized to annualized USD and
   all derived fields (per-unit cost, effective cost, annual prices) are computed
   once, at write time, in a single function. Reads and the engine never
   re-derive.
4. **Separate who owns each field.** Every field is owned by exactly one of:
   _user-entered_, _seeded_, _derived-on-write_, or _engine-output_. Modules that
   recompute must preserve fields they do not own.
5. **Provenance is universal.** Every value-bearing, user-entered record carries a
   `source_tag`; the readout's Assumptions & sources discloses every input tagged
   as an assumption (ListPrice / Estimate / AISuggestedUnconfirmed), so hard
   inputs are separable from soft ones on the customer document.
6. **The ratify gate is the only door to the math.** Unratified coverage (AI
   suggestions) is real data but is invisible to the engine until a human
   ratifies it.

---

## 2. The Entity Module Contract

Every first-class data set is defined by answering the same eight questions. When
you add a new data set (e.g. a future migration-ROM overlay), fill in this
contract — that is what keeps it from becoming a snowflake.

| # | Contract field | What it pins down |
| --- | --- | --- |
| 1 | **Identity** | Primary key strategy. Default: server-generated `uuid` string. Catalog rows add a **natural key** for upsert. |
| 2 | **Scope / owner** | Which aggregate owns the row. Default: `engagement_id` FK, cascade-deleted with the engagement. Global data sets say "global". |
| 3 | **Relationships** | FKs out, and whether each link is a **hard FK** or a **soft reference** (string). |
| 4 | **Field ownership** | Each field tagged user-entered / seeded / derived-on-write / engine-output. |
| 5 | **Write-normalization** | The single function that runs on every create/update to compute derived fields and normalize periods. |
| 6 | **CRUD surface** | The uniform REST verbs, plus any domain actions (e.g. `ratify`, `override`). |
| 7 | **Provenance** | `source_tag` (value-bearing user data) and/or `ai_suggested` + `ratified` (proposed data). |
| 8 | **Lifecycle** | Created when? Copied from a library? Recomputed by the engine? Snapshotted? |

---

## 3. Entity-Relationship overview

```mermaid
erDiagram
    ENGAGEMENT ||--o{ PERSONA : owns
    ENGAGEMENT ||--o{ OUTCOME : owns
    ENGAGEMENT ||--o{ CURRENT_MICROSOFT_LICENSE : owns
    ENGAGEMENT ||--o{ THIRD_PARTY_PRODUCT : owns
    ENGAGEMENT ||--o{ COVERAGE_MAP_ENTRY : owns
    ENGAGEMENT ||--o{ PERSONA_SCENARIO : owns
    ENGAGEMENT ||--o{ PRODUCT_DISPOSITION : owns
    ENGAGEMENT ||--o{ ENGAGEMENT_SNAPSHOT : owns

    PERSONA ||--o| PERSONA_SCENARIO : "targeted by (1:1 in practice)"
    PERSONA ||--o{ CURRENT_MICROSOFT_LICENSE : "holds (optional)"

    OUTCOME ||--o{ COVERAGE_MAP_ENTRY : "mapped by"
    THIRD_PARTY_PRODUCT ||--o{ COVERAGE_MAP_ENTRY : "covered by (third-party)"
    THIRD_PARTY_PRODUCT ||--o| PRODUCT_DISPOSITION : "disposition of"

    MICROSOFT_SKU }o..o{ COVERAGE_MAP_ENTRY : "soft ref by sku_reference"
    MICROSOFT_SKU }o..o{ CURRENT_MICROSOFT_LICENSE : "soft ref by sku_reference"
    MICROSOFT_SKU }o..o{ PERSONA_SCENARIO : "soft ref by target_sku_reference"

    GLOBAL_DEFAULTS ||..|| ENGAGEMENT : "seeds defaults into"
    SEED_LIBRARY ||..o{ OUTCOME : "copied into"
    SEED_LIBRARY ||..o{ COVERAGE_MAP_ENTRY : "copied into (MS coverage)"

    BUNDLE ||--o{ ADDON_ELIGIBILITY : "add-on eligible for base"
    BUNDLE ||--o{ LICENSE_LIMIT_MEMBER : "counts toward"
    LICENSE_LIMIT ||--o{ LICENSE_LIMIT_MEMBER : "pools"
    BUNDLE }o..o{ COVERAGE_MAP_ENTRY : "bundle_id (MS coverage)"
    BUNDLE }o..o{ PERSONA_SCENARIO : "base + add-ons"
```

The global **rules layer over the Bundle spine** — `Bundle`, `AddonEligibility`
(§4.4d), `BundleAlias` (§4.4f), `LicenseLimit` + `LicenseLimitMember` (§4.4e) — is not engagement-owned;
it is global, seeded, and editable, and it is evaluated *for* an engagement at
compute time (limit checks) without persisting
per-engagement state.

Solid lines are hard foreign keys with cascade delete. **Dotted lines are soft
references** — a string (`sku_reference`) resolved by lookup, not a database FK
(see §5).

---

## 4. First-class data sets

Each section states the contract. "Engagement-scoped" everywhere means: `engagement_id`
FK, UUID PK, cascade-deleted with the engagement.

### 4.1 Engagement — the aggregate root
- **Delete:** `DELETE /api/engagements/{id}?confirm_name=…` is refused (409) unless
  `confirm_name` is the customer name exactly as stored (the word `delete` when the
  name is blank). The GUI asks the person to type it in a confirmation dialog; a
  delete removes everything in the engagement and can't be undone.
- **Identity:** `uuid`. **Scope:** root (owns everything else).
- **Relationships:** one-to-many to all eight child sets, all `cascade="all, delete-orphan"`.
- **Field ownership:** user-entered (`customer_name`, `market`, `currency`,
  `modeling_horizon_years` (how many months the headline's ramp counts, e.g.
  3 → 36 months: the headline is the run rate over it, and the ramp counts it,
  ENGINE_SPEC 6.11; the run rate per year doesn't depend on it),
  `notes`, `global_tooling_pct`, `default_segment`,
  `default_term_duration`, `default_billing_plan`,
  `managed_ms_account`, the ECIF ROI ratios
  `ecif_roi_conservative` / `ecif_roi_generous`, the customer's logo
  `brand_logo_data_url` (TARGET_SCHEMA `customer_logo`),
  and the Customer-Info metadata `workshop_date` / `industry` / `hq_location` /
  `website` / `employee_count`, `supported_headcount` (how many people IT supports,
  GUIDED_PLAN G8: the groups should add up to it, `headcount_mismatch` in Review;
  edited on the Customer card), plus `microsoft_renewal_date` — when the customer's
  Microsoft agreement renews, the default renewal for every licence line, which
  times Microsoft reductions and over-licensing in the headline's ramp; NULL =
  month-to-month with no lock-in, counted from day one, and the readout says so);
  derived (`created_at`, `updated_at`). `workshop_date` is month 0 of the ramp (an
  engagement without one is timed from `created_at`).
- **Validated soft refs:** `market` / `currency` are checked on create/patch
  against the loaded price catalog (or the configured defaults when none is
  loaded) — the engine never converts currency, so a mismatch would print a
  readout header that contradicts its own numbers. Editable on Customer Info.
- **Retired:** `ThirdPartyProduct.commitment_term_months` and
  `PriceSyncSettings.redirect_uri` (collected but never read; never referenced
  at all), plus `GlobalDefaults.default_modeling_horizon_years` — all dropped
  via `_RETIRED_COLUMNS`. `modeling_horizon_years` itself was retired in the
  same sweep and then reintroduced once it gained a real reader (the N-month
  headline) — the no-write-only-fields rule working in both directions.
- **Customer Info:** `customer_name` is the engagement's editable display name;
  the metadata fields above are basic customer context (the Customer Info tab) used
  for display and later as grounding for the AI business-narrative research. They
  are typed fields on the aggregate root, not a separate object, because they are
  strictly 1:1 with the engagement.
- **Note:** `managed_ms_account` marks a customer with a Microsoft Account Team
  Unit (ATU) assigned. When set, the readout adds an advisory **Microsoft ECIF
  co-investment** note under *Recommended next steps* (the Fund step) — a
  presentation gate only; the engine computes the uplift and funding range
  unconditionally (ENGINE_SPEC §6.8b). `ecif_roi_conservative` and
  `ecif_roi_generous` are the ROI ratios N:1 the engine divides the annual
  Microsoft-spend uplift by to size the **one-time** ECIF fund Microsoft may
  co-invest (~1/N of the annual uplift, per standard Microsoft investment ROI —
  used for pre-/post-sales acceleration, not a recurring figure). They
  **inherit `GlobalDefaults`** while NULL
  (`default_ecif_roi_conservative` 10 / `default_ecif_roi_generous` 5, §4.11);
  a value set on the engagement is its own. Advisory — actual ECIF is scoped with the Microsoft
  account team. All three are editable on the Customer Info tab and copied by
  `duplicate`.
- **CRUD:** `GET/POST/PATCH/DELETE /api/engagements`, plus `duplicate`, `compute`,
  `readout.html`, `readout.xlsx`, `snapshots`.
- **Lifecycle:** on create, seeds outcomes + Microsoft coverage from the seed
  library (§6). The inheritable settings the creator didn't choose stay NULL.
  `duplicate` deep-copies every child (and the settings as entered) with id
  remapping.
- **Inheritable settings (TARGET_SCHEMA §4.1):** `global_tooling_pct`,
  `default_segment`, `default_term_duration`, `default_billing_plan`,
  `ecif_roi_conservative`, `ecif_roi_generous`. NULL = inherit `GlobalDefaults`.
  Every reader resolves them through `Engagement.effective_settings` (the one
  place). The API returns them as entered, plus `effective_settings`,
  `inherited_settings` and `install_settings` (what inheriting gives), read-only.
  The GUI shows "Default (…)" for an inherited setting, and choosing it stores NULL
  again. Values stored before this rule keep their meaning as explicit values
  (TARGET_SCHEMA §12). The tooling % is the managed-split default for the
  engagement's tools, which may set their own.
- **Readout branding** (TARGET_SCHEMA §3.5, D25): the practice brands the
  readout once, in the single-row `practice_branding` (`logo_data_url`,
  `primary_color` / `accent_color` / `highlight_color`, and the rich-text blocks
  `tagline`, `cover_subtitle`, `closing_block`, `footer_disclaimer`; `updated_at`
  shown read-only), edited in Settings → Readout branding. Every field is
  nullable — NULL is the neutral built-in default in `services/branding`, resolved
  at render and never written back. Colours must be hex and the logo a base64
  image data URL (PNG, JPEG, GIF, WebP or SVG); rich text is sanitized on write and
  again on render to bold, italic, links and a highlight span. It is runtime data,
  never a hard-coded identity, so it honours the white-label rule. The engagement
  keeps only the customer's logo (`brand_logo_data_url`, labelled "Customer logo"
  on the Customer step); its old per-engagement colours are retired.
- **Workshop delivered** (TARGET_SCHEMA §4.1, §7.2, D30): `delivered_at`,
  `delivered_by` (a typed name until sign-in) and `delivered_snapshot_id` (a soft
  reference to the "Workshop delivered" snapshot, §4.10). Set only by
  `POST …/delivered` and cleared by `DELETE …/delivered` from the Summary & PDF step's
  checkmark, which shows who and when; never copied by `duplicate`. Read by
  `GET /api/workshop-value` (`services/workshop_value.py`), the internal Workshop
  value page (`#/value`; its headline and figures also on Open engagement): every delivered workshop
  rolled up as completed (the snapshot) and if completed today (a recompute that
  persists nothing), with no customer name or id in the response.
- **Pricing-basis inheritance:** `default_segment` / `default_term_duration`
  (P1Y) / `default_billing_plan` (Monthly — the typical customer case, a 1-year
  commit paid monthly; note the sheet prices this variant ~5% above the
  published list, NCE's real pay-monthly premium — the familiar published
  number is the P1Y/Annual ERP ÷ 12) are the middle tier of a three-level chain —
  **GlobalDefaults → Engagement → line item** — that selects which priced
  catalog variant a picked SKU or quoted bundle resolves to. All three inherit
  GlobalDefaults while NULL and are editable on the Customer Info tab.
  The same basis drives recommend-a-path and price autofill
  (`services/bundles.catalog_price_row` — deterministic: ratified SKU→Bundle
  rows first, then tolerant title match joined by rows titled exactly as the
  bundle or one of its aliases, ranked segment → term → billing plan → exact
  name/alias → plainest title, $0/trial rows last). The title and alias steps are
  interim: TARGET_SCHEMA §3.1 prices from ratified rows only, and Settings →
  Staple bundles searches every unmapped SKU so they can be mapped. A Nonprofit customer sets
  `default_segment` to Nonprofit once — Microsoft's sheet labels those rows
  `Segment = Charity`, so the picker offers them as "Nonprofit (Charity)" and a
  stored `Nonprofit` matches the Charity rows at resolve time
  (`models.sheet_segment`; the stored value is never rewritten); a `CurrentMicrosoftLicense` (§4.5) or a
  `PersonaScenario` (§4.8) can still override per line. Because the tuple `(segment, term,
  billing)` resolves to exactly one priced `MicrosoftSku` row, the list price
  seeded on a SKU pick is the correct variant's — no silent same-title collapse.
  All three are GUI-surfaced: the global default in Settings → Defaults, the
  engagement default and per-line overrides on the Current Licensing tab.

### 4.2 Persona
- **Identity:** `uuid`. **Scope:** engagement-scoped.
- **Field ownership:** user-entered (`name`, `headcount`, `description`); provenance
  (`source_tag`); system-derived lineage (`parent_persona_id`, written by the carve
  action below and read-only in the GUI).
- **CRUD:** `GET/POST/PATCH/DELETE /api/engagements/{eid}/personas`, plus
  `POST …/personas/{id}/carve`.
- **Relationships:** referenced by `PersonaScenario.persona_id` and optionally
  `CurrentMicrosoftLicense.persona_id`. **Required capabilities** via
  `PersonaRequirement` (§4.2a). **Self-reference** via `parent_persona_id` — the
  persona a carve-out's seats came from.
- **GUI surface:** the Personas tab is an expandable line-item — core fields up top,
  an expander of required-capability toggles. A carve-out renders indented directly
  beneath its parent, tinted, with a `carved from <parent>` chip; the parent shows
  how many seats now sit in carve-outs. The Scenarios tab tints and labels the same
  rows, so the split is legible wherever its money appears.

- **Delete:** refused (409) while a licence line or tool is held by this persona
  alone, because clearing its only tag would make it Org-wide and move its cost onto
  everyone. Otherwise the persona's tags on shared lines and tools, its scenario
  (add-ons and services with it) and its gap answers go with it. A line or tool still
  tagged only to a deleted persona (a database from before this rule) is flagged in
  Review as `tagged_to_missing_group` and left out until a person retags it.

### 4.2b Carve-out — modelling a PARTIAL move
The licensing unit in this model is the persona: one persona, one scenario, one
target. So "300 of these 2,518 people move to Business Premium" cannot be said
inside a single persona without inventing a sub-population that no object owns.
`POST …/personas/{id}/carve` says it with real data instead — a second Persona,
linked to the first by `parent_persona_id`:
- **Seats MOVE, they are not copied.** The parent's `headcount` drops by exactly the
  carved seats, so the engagement's population is conserved and no consumer has to
  know not to double-count. Deleting a carve-out returns its seats to the parent;
  deleting a *parent* leaves its carve-outs standing as ordinary personas (their
  seats are real people, not an artifact of the link).
- **The child inherits what those people already hold** — the parent's
  current-licence tags and third-party tags are copied — because a moment ago they
  were the same population. **Its needs (`PersonaRequirement`s) are not copied: a
  carve-out reads its parent's, live** (`Persona.required_outcome_ids`), so a change
  on the parent reaches the child and the child can't set its own (422). Deleting
  the parent gives each carve-out the parent's needs as its own. Only the future target differs. A line's
  cost therefore splits across parent + child by headcount (§6.2), so today's bill is
  unchanged and the carved seats never read as a population holding nothing. The
  parent's price *override* is deliberately not copied: it was a negotiated rate for
  a target this persona is not on.
- **Nothing is special-cased downstream.** The carve-out is an ordinary Persona with
  an ordinary Scenario, so spend allocation, quick wins, coverage gaps, seat caps and
  the readout all cost it correctly with no new code paths — and the operator can
  edit or delete it like any other persona.
- **No nesting:** carving a carve-out is rejected (422), because two levels of
  lineage make "where did these seats come from" ambiguous.
- **Where the action lives — the Scenarios tab, not Personas.** A carve copies the
  parent's associations *as they stand at that moment*, so carving during baseline
  entry copies an empty set and everything added afterwards lands on the parent
  alone. By the Scenarios step the licensing, tools and coverage map are in, and the
  operator is choosing targets — which is when "part of this group should go
  elsewhere" actually arises. The Personas tab keeps the lineage *display* (a
  carve-out renders under its parent) and points at Scenarios for the action.
- **The warning is derived, not written.** `GET …/personas/{id}/carve-preview`
  returns the licence lines, tools and required capabilities the carve would copy,
  by name, read from the same associations `carve` copies. The GUI renders that into
  a plain-English warning before the operator commits: what it inherits, and that
  the two are independent from then on. When the preview is empty it says so —
  "would copy nothing" is the operator's signal that they are carving too early. A
  warning derived separately from the behaviour it describes is one that eventually
  lies, so it is generated from the behaviour itself.
- **Invariants:** conservation of population, of today's spend, and of third-party
  covers across a carve — plus reversibility — are enforced by
  `backend/tests/sweep_services.py` and mutation-tested.

### 4.2a PersonaRequirement — a persona's required capabilities
- **Identity:** `uuid` plus a unique `(persona_id, outcome_id)`. **Scope:**
  engagement-scoped (via the persona). **Association object** — the many-to-many
  Persona ↔ Outcome "this persona requires this capability."
- **Field ownership:** user-entered (toggled on the Personas tab). Reconciled diff-wise
  on persona create/PATCH (`required_outcome_ids` on `PersonaIn`/`PersonaOut`); soft
  refs to engagement outcomes are validated (unknown ids dropped).
- **Why it exists:** a persona's *needs* are independent of what its current licenses
  happen to deliver. These outcomes are added to the **required** set in
  recommend-a-path (`analyze_persona_bundles`), so a bundle that misses one shows a
  **gap** — e.g. a persona requiring *Desktop Software* / *Full-Size Cloud Storage*
  won't be recommended a Frontline (F1/F3) bundle without flagging the shortfall. It
  feeds recommend-a-path only; the core reconciliation engine is unchanged.

### 4.3 Outcome — capability buckets
- **Identity:** `uuid`. **Scope:** engagement-scoped (5.3.1 — scoped copies so
  edits never mutate the global library).
- **Field ownership:** seeded (`name`, `description`, `seed_key` from the library);
  user-entered when added mid-workshop (`is_custom = true`). The engagement's
  copy of `name` and `description` is editable in the GUI (the Coverage Map
  outcome list; the add form takes a description too) — `description` is
  customer-facing content: it prints as hover text on the readout's
  New-outcomes chips.
- **`area`** (GUIDED_PLAN G9): the broad area the outcome sits in ("Email security",
  "Endpoint", …), copied from `DefaultOutcome.area`. NULL = not grouped ("Other").
  Editable on the engagement's outcome list (grouped by it) and, for the template,
  in Settings → Outcomes. An engagement created before areas existed gets them only
  through the Library updates item `outcome_areas`; an area set for the customer is
  never overwritten. The seed file carries the areas; `_backfill_outcome_areas`
  fills them on an already-seeded global library.
- **CRUD:** `GET/POST/PATCH/DELETE …/outcomes`. `OutcomeOut` exposes the
  system-derived **`seed_key`** (the stable library identifier, null for custom
  outcomes) so consumers — the AI coverage-suggest prompt, Coverage Check, tests —
  reference an outcome by its durable identity, never by a mutable display name.
- **Granularity:** the default outcomes are split to where Microsoft SKUs and
  third-party tools actually differ — Endpoint = EPP vs EDR, Email = Hygiene vs
  Advanced Threat Protection, Identity = Core vs Governance, plus CASB and the two
  telephony layers (`telephony-pbx` Cloud PBX vs `telephony-pstn` dial-tone). The
  set is fully data-driven: no product code hard-codes an outcome; splitting one is
  a seed edit that flows through coverage, the engine, and the AI prompts unchanged.
- **Lifecycle:** copied from `seeds/outcomes.json` on engagement creation; freely
  extended at runtime.

- **Library outcomes added later** arrive through the Library updates review
  (§4.7b), one click each, with the library's coverage of them on every plan. The
  old "Update outcomes" action (`POST …/outcomes/sync-defaults`), a full overwrite
  that deleted custom outcomes, is **removed** (WALKTHROUGH W13).

### 4.4 MicrosoftSku — the global catalog
- **Identity:** `uuid` PK **plus a natural key** for upsert:
  `product_id + sku_id + term_duration + billing_plan + market`.
- **Scope:** **global** (not engagement-scoped). Shared reference data.
- **Field ownership:** ingested (`product_title`, `unit_price_monthly`,
  `erp_price_monthly`, …); derived-on-import (`annual_unit_price`,
  `annual_erp_price`, normalized per §8.3 of the PRD).
- **Bundle mapping (SKU → Bundle spine):** `bundle_id` is the **ratified/accepted**
  staple bundle a priced variant collapses onto (many-to-one, null until mapped).
  `suggested_bundle_id` + `bundle_suggestion_reason` hold the import-time AI
  mapper's **unratified** proposal — mirroring `CoverageMapEntry`'s
  suggested/ratified split so a mapping never silently enters the spine. Accepting
  moves the suggestion into `bundle_id` and clears it; rejecting clears it and
  leaves the SKU unmapped. All three are surfaced/editable in Settings → Staple
  bundles (`GET /api/catalog/skus`, `?unmapped=true` for the work-list).
- **Write-normalization:** `services/pricesheet.py` — header-mapped parse,
  **all segments ingested** (no Commercial-only filter — segment curation is an
  engagement-scoped, inherited concern, not an ingest-time drop), annualization,
  upsert by natural key keeping the latest active row by `effective_end_date`.
  `segment` is stored per row; `GET /api/catalog/skus` accepts `segment` / `term`
  / `billing` filters and returns the FULL catalog by default (`limit` is opt-in,
  never a silent cap); `GET /api/catalog/segments` lists the distinct segments
  present for the data-driven pickers. The AI mapper lives in `services/ai.py`
  (`suggest_bundle_mappings` + pure `normalize_bundle_suggestions`) with its
  editable instructions in the `sku_bundle_map` AiPrompt.
- **CRUD:** read-only pricing over the API (`GET /api/catalog/skus`); prices written
  only by the CSV import and the price-sheet sync module. The bundle mapping is
  written by `POST /api/catalog/skus/suggest-bundles` (AI, unratified),
  `PATCH /api/catalog/skus/{id}/bundle` (accept/set), and
  `POST /api/catalog/skus/{id}/reject-suggestion` (dismiss).
- **Why global:** the catalog is large, versioned, and identical across customers;
  duplicating it per engagement would be the opposite of repeatable.

### 4.4a CatalogImport — pricing-load provenance
- **Identity:** `uuid`. **Scope:** **global** (one row per successful catalog load).
- **Field ownership:** recorded on success by whichever path loaded pricing —
  `source` (`CsvUpload` | `PriceSyncApi` | `Reconciled`), `data_month` (from the
  sheet's own `LastUpdatedDate` for CSV, or the API metadata for price-sync;
  current month only if the sheet reports no date), `catalog_version`, `sku_count`,
  `imported_at`, and (price-sync only) `file_name`/`sha256`.
- **Write-normalization / CRUD:** `services/catalog_provenance.py` — the single
  `record_import()` writer, plus `latest()`, `pricing_freshness()`,
  `derive_catalog_signal()`, and `reconcile_missing_provenance()`.
- **Raw-file retention (download as-is):** the parsed `MicrosoftSku` rows are
  normalized/annualized and can't reproduce the uploaded file, so the raw bytes
  of the most recent CSV upload are retained on the persistent volume
  (`services/catalog_file.py`; the price-sync path already retains its fetched
  sheets in `pricesync/storage.py`). `GET /api/catalog/download` streams the file
  backing the current catalog byte-for-byte — preferring the source of the newest
  load, falling back to the other — so the operator can grab exactly what they
  uploaded from Settings → Microsoft SKU catalog. `GET /api/catalog/version`
  reports `file_available` + `file_name` so the button reflects availability
  (a catalog loaded before retention existed offers nothing until re-imported).
- **Why it exists:** freshness (the Readout pricing badge and the staleness
  banner) must reflect *whichever source ran most recently and worked*. A row
  only exists for a load that succeeded, so "newest row across sources" is
  exactly "newest successful pricing." Without it, a CSV-only operator's upload
  was invisible to freshness and pricing read `not set · stale`.
- **Freshness can never contradict the loaded catalog.** The provenance record is
  a *separate object* from the catalog (`MicrosoftSku`) it describes, so the two
  could historically drift: a catalog imported before provenance recording
  existed left `MicrosoftSku` full but `catalog_imports` empty, and the badge read
  `not set · stale` next to "1448 SKUs". Two mechanisms close this:
  (1) `derive_catalog_signal()` computes a freshness *floor* from the catalog
  itself — its `catalog_version` month, else the newest SKU effective-start date —
  so `pricing_freshness()` classifies the loaded catalog even with no record;
  (2) `reconcile_missing_provenance()` runs once at startup to materialize a
  `Reconciled` row from that same signal, so the provenance history and the loaded
  catalog agree. `Reconciled` is labelled as inferred (not an observed load) on the
  readout. A real `CsvUpload`/`PriceSyncApi` load always outranks the derived floor
  because it carries a true, newer `imported_at`.

### 4.4b Bundle — the staple bundle spine (SKU → Bundle → Outcomes)
- **Identity:** `uuid` plus a unique `key`. **Scope:** **global**, editable,
  seeded from `seeds/bundles.json` (`services/bundles.py`).
- **Shape:** `name`, `kind` (`bundle` = a full base like *Microsoft 365 E3*;
  `addon` = a composable add-on like *E5 Security*), `sort_order`. `base_bundle_id`
  is the add-on's **primary/canonical** base (for display and the compact seed form);
  the **full set** of bases an add-on may layer onto is the M:N `AddonEligibility`
  (§4.4d) — the primary base is always a member of that set.
- **Overlapping coverage is allowed — bundles are not a partition.** *Enterprise
  Mobility + Security E3/E5* are real, separately-sold SKUs customers hold standalone
  (commonly paired with an Office 365 base to approximate *Microsoft 365 E3/E5*), so
  they are seeded as **add-ons** (`ems-e3`/`ems-e5`, eligible for the Office 365
  bases) whose coverage — identity SSO/MFA, device management, information protection
  (E5 adds identity governance + cloud app security) — deliberately overlaps a base's.
  We do **not** decompose M365 into components: a base keeps its full union coverage,
  and a persona's delivered capability is the union of all the bundles it holds. An
  unmodelled current license (one that resolves to no bundle) has its cost counted
  but its outcomes mapped nowhere, so a smaller target can silently drop it — surfaced
  by the Coverage Check honesty guards (§4.10a-quater).
- **CRUD (slice E2-bundles):** `GET/POST/PATCH/DELETE …/catalog/bundles`, edited in
  Settings → Staple bundles (inline name/kind/base/sort + add-bundle form). Shape
  rules are enforced (a base has no parent; an add-on must point at an existing base
  bundle). **Delete is blocked (409) while anything references the bundle** —
  `MicrosoftSku.bundle_id`/`suggested_bundle_id`, `CoverageMapEntry.bundle_id`,
  `ScenarioAddon.bundle_id`, a child add-on, or an `AddonEligibility` link — so a
  delete never orphans the spine.
  `key` is immutable (the stable id); a deleted *seed* staple is re-created on the
  next startup by `seed_bundles`, so delete is meaningful for operator-added bundles.
- **Why it exists:** the stable identity between the many priced catalog SKUs and
  the outcomes. `MicrosoftSku.bundle_id` collapses catalog variants onto one
  bundle (many-to-one, AI-filled on import + editable); coverage/scenarios/licenses
  resolve *through* the bundle rather than an ambiguous SKU shortcode. Kills the
  "E3 = which E3?" problem and gives the displacement test a stable key.
- **Status:** coverage re-keys onto `bundle_id` (slice B); a scenario's future
  state composes a base bundle **+** add-ons (slice C), and recommend-a-path
  composes the cheapest gap-closing add-ons (slice D); the import-time AI mapper
  proposes `MicrosoftSku.suggested_bundle_id` for operator review (slice E1); the
  bundle library and per-engagement coverage map are GUI-editable (slice E2); the
  default coverage library (§4.4c) is a first-class editable table (slice E3).

### 4.4c DefaultBundleCoverage — the global default coverage library
- **Identity:** `uuid` plus a unique `(bundle_key, outcome_key)`. **Scope:** **global**,
  editable, seeded from `seeds/coverage.json` on first run (`services/seeds.py`,
  populate-if-empty — the same pattern as `DefaultOutcome`).
- **Shape:** `bundle_key` (a `Bundle.key`), `outcome_key` (a `DefaultOutcome.key`),
  `coverage` (always `Full` — coverage is binary, the row's existence is the signal;
  a plain `String` column, not a DB `Enum`, so a legacy multi-value marker reads back
  without raising — see §4.7). Stable keys, not ids, so it survives reseeding and
  reads like the seed file.
- **Why it exists:** the Microsoft bundle → outcome coverage new engagements inherit
  was a static file, invisible/uneditable in the GUI. It's now a first-class table:
  `seed_engagement` copies **from it** (resolving `bundle_key`→Bundle, `outcome_key`→the
  engagement's seeded Outcome) into engagement-scoped `CoverageMapEntry` rows
  (`ratified = true`). Editing the default (Settings → Bundle coverage) changes the
  template for **new** engagements only; existing engagements keep their own copy.
- **CRUD:** `GET/POST/PATCH/DELETE …/admin/default-coverage` (keys validated against the
  bundle library + `DefaultOutcome`; the pair is unique; PATCH edits coverage only).
  `seeds/coverage.json` remains the version-controlled seed source.

### 4.4d AddonEligibility — the add-on composition logic layer
- **Identity:** `uuid` plus a unique `(addon_bundle_id, base_bundle_id)`. **Scope:**
  **global**, editable, seeded from the add-on `base`/`bases` in `seeds/bundles.json`
  (`services/bundles.py`). **Association object** — the many-to-many "this add-on may
  layer onto this base bundle" (per §5: model M:N as a first-class association, not a
  single FK or a delimited string).
- **Shape:** `addon_bundle_id` → an `addon`-kind Bundle, `base_bundle_id` → a
  `bundle`-kind Bundle.
- **Semantics (the rule):** an add-on **with ≥1 eligibility row** is restricted to
  exactly those bases; an add-on with **no rows is à-la-carte** — eligible for any
  base (this makes the legacy `base_bundle_id = null` behaviour explicit). An add-on's
  primary `base_bundle_id` is always mirrored in as a member, so a based add-on is
  enforced from creation.
- **Why it exists:** *F5 Security only onto F3, E5 Security only onto E3* is a real
  Microsoft composition constraint. It was a single nullable FK (1:1, unenforced);
  it's now a first-class M:N that both the **scenario add-on API**
  (`_validate_addon_eligibility` in `routers/entities.py` — a soft-ref-against-source
  validation rejecting an ineligible add-on 422) and the **recommend-a-path optimizer**
  (`services/compute.py`, via `bundles.addon_applies`) enforce.
- **CRUD:** read via `GET /api/catalog/bundles` (each add-on carries `eligible_base_ids`,
  `eligible_base_names`, `alacarte`); set via `PUT /api/catalog/bundles/{addon_id}/eligibility`
  (replace-the-set; empty = à-la-carte), edited in Settings → Staple bundles. Keys
  validated: target must be an add-on, each base must be an existing base bundle.
- **Lifecycle:** seeded on startup (`seed_bundles`); a one-time
  `_backfill_addon_eligibility` (`app/main.py`) carries the legacy single
  `base_bundle_id` forward for any add-on with a base but no rows. Idempotent.


### 4.4f BundleAlias — the names a bundle goes by
- **Identity:** `uuid` plus a unique `alias`. **Scope:** **global**, editable, seeded
  from the `aliases` of each entry in `seeds/bundles.json` (`services/bundles.py`;
  TARGET_SCHEMA §3.1, D24).
- **Shape:** `alias` (stored normalized: lower case, single spaces) → `bundle_id`. An
  alias belongs to exactly one bundle.
- **Why it exists:** customer exports name a licence their own way ("Exchange Online
  (Plan 2)", "O365 E3 (no Teams)", "EMS E3"). Name resolution
  (`bundles.resolve_bundle`) reads this table after the exact key and before the exact
  bundle name, so a licence line typed that way finds its plan. It replaces a
  dictionary that used to live in code (domain data never lives in code).
- **CRUD:** read via `GET /api/catalog/bundles` (each bundle carries `aliases`); set via
  `PUT /api/catalog/bundles/{id}/aliases` (replace-the-set; 409 when another bundle
  already holds an alias); deleting a bundle removes its aliases. GUI surface: the
  *Also called* column in Settings → Staple bundles.
- **Lifecycle:** seeded additively on startup — a seeded alias is inserted only when
  no bundle holds it yet, so an operator's edits stand.
### 4.4e LicenseLimit + LicenseLimitMember — Microsoft licensing caps
- **Identity:** `LicenseLimit` — `uuid` + unique `key`; `LicenseLimitMember` — `uuid`
  + unique `(license_limit_id, bundle_id)`. **Scope:** **global**, editable, seeded
  from `seeds/license_limits.json` (`services/limits.seed_license_limits`,
  populate-if-empty).
- **Shape:** a `LicenseLimit` is `name`, `limit_type` (today `max_total_seats`),
  `max_quantity`, `unit_basis`, `scope` (`tenant`), `sort_order`. `LicenseLimitMember`
  is the **first-class M:N** of the bundles that share one ceiling — Business
  Basic + Standard + Premium share the 300-seat pool (per §5: a *family* is an
  association set, not a delimited string of SKU names).
- **Why it exists:** *Microsoft 365 Business is capped at 300 seats in the tenant*
  is a real Microsoft constraint that spans a **family** of bundles and must be
  checked against the **totality** of current + future state — so it is neither a
  field on one bundle nor a per-line value.
- **One count of future seats:** the interpreter's `seat_caps` (`tco_engine/interpret.py`) is the single
  definition of a cap's seats in the future state: a persona with an in-scope
  scenario counts its headcount when the scenario's base or any add-on is a member;
  every other persona counts its share of the assigned seats on member licence lines
  (untagged lines apply to everyone). The Readout card, the recommender, the split
  offer and Review all use it, so they can never disagree.
- **Evaluation (derived, persists nothing):** `services/limits.evaluate` reports, per
  limit, seats today (assigned seats on member lines) and seats in the future state
  (the count above), each compared to the cap. It is a **pure computation over
  existing first-class objects** (the correct "don't create second-class data"
  outcome, like §4.10a); the result rides on the compute/readout response as
  `license_limits` and is shown on the Readout, so a violation is never hidden.
- **Seats left and the split (TARGET_SCHEMA D27):** `services/limits.seat_cap_context`
  gives one persona the seats left in the **future state**: the same count, less
  that persona's own seats. Caps are matched to a plan by member bundle id (base or
  add-on), never by a display name. The best-bundle optimizer always uses it:
  with no seats left a capped plan isn't recommended; with too few, the plan stays
  recommended. `services/seat_plan` then shares the cap across every group (GUIDED_PLAN
  G22): each group (parent + carve-outs) priced on its best capped and best uncapped
  plan, tools included; seats to the largest saving per seat first. Shown as one
  card on Future state (`GET …/seat-plan`) and applied by a person
  (`POST …/seat-plan/apply`): plans set, at most one group split into a parent and
  one carve-out (extra carve-outs of a split group fold back into it). Until then
  Review raises `seat_cap_exceeded`. There is no setting.
- **CRUD:** `GET/POST/PATCH/DELETE /api/admin/license-limits` +
  `PUT …/{id}/members` (replace the member set), edited in Settings → License
  limits. `key` is immutable; `limit_type` validated against `LIMIT_TYPES`; members
  validated against the bundle library.
- **Lifecycle:** seeded on startup after `seed_bundles` (needs the bundles to
  resolve `bundles` keys → ids). The two new Business staples (Basic/Standard) added
  to the spine get default coverage on fresh installs and via the idempotent
  `_backfill_new_bundle_coverage` on existing DBs.

### 4.5 CurrentMicrosoftLicense — the customer's existing licensing
- **Identity:** `uuid`. **Scope:** engagement-scoped.
- **Relationships:** **soft ref** to a `MicrosoftSku` via `sku_reference` (free
  text, validated against the catalog in the UI); **many-to-many** to `Persona`
  via `CurrentLicensePersona` (§4.5a). The legacy single `persona_id` column is
  deprecated (kept only for the one-time backfill).
- **Field ownership:** user-entered (`quantity_assigned` ← model on this not
  purchased, `unit_price_paid_annual` = the catalog **list baseline** seeded from
  the sheet ERP, the price-override pair below, and the per-line basis overrides
  `segment` / `term_duration` / `billing_plan` where NULL = inherit the engagement
  default per §4.1); provenance. API exposes `persona_ids` (the tags), not
  `persona_id`.
- **Price override (first-class):** `price_override` (bool) + `overridden_price_annual`.
  The SKU (hence the outcome/coverage) is unchanged, but the customer pays a
  negotiated rate that differs from list. The **effective** price the engine
  consumes is the interpreter's effective price = the override when `price_override`
  is on, else the list baseline — so an override actually lowers current spend
  (`unit_price_paid_annual` stays the list reference the "% off list" badge is
  measured against). "Revert to list" clears the flag and re-seeds the baseline
  from the catalog at the line's basis (honoring segment/term/billing). GUI surface:
  the line's expander (checkbox + the $/seat cell edits the override) plus the
  Current Licensing chip and the readout appendix. This supersedes the old
  annotation-only `discount_pct`, which never drove spend — **retired** (dropped
  via `_RETIRED_COLUMNS`).
- **Entitlement scope (first-class):** `coverage_scope` — `PerUser` (default) or
  `TenantWide`. It answers "how many seats does this line actually entitle?": a
  per-user line entitles exactly `quantity_assigned` seats, a tenant-wide line
  entitles the whole population it applies to whatever the seat count. Leaving a
  per-user line untagged means those seats were never attributed to a persona —
  **not** that every user holds one, which is why an untagged 46-seat line can no
  longer credit a duplicate tool for thousands of redundant seats (ENGINE_SPEC
  6.10). Reader: the quick-win seat math. GUI surface: the line's expander
  (Entitlement scope picker, with the seat count spelled out) plus a `tenant-wide`
  chip on the row and the Data Inspector. It does **not** change cost
  distribution or the capability/gap views — an untagged line is still an
  org-wide cost pool (ENGINE_SPEC 6.2) and still counts as capability the move
  must not silently drop.
- **Retired:** a per-line `price_basis` enum (EA/CSP/MCA-E/… contract-vehicle
  disclosure) was removed — never collected in practice, never used in any
  calculation, and its only output was an "Unknown" placeholder on the readout
  appendix. A field that is meaningless in data collection must not exist in the
  model. (Existing DBs may carry the orphaned physical column; schema
  reconciliation is additive-only and the ORM no longer maps it.) Not to be
  confused with `engagement_price_basis()` — the segment/term/billing quoting
  basis, which is load-bearing and unchanged.
- **Renewal and unused seats (first-class):** `renewal_date` (NULL = the
  engagement's `microsoft_renewal_date`, §4.1) and `unused_seats_answer` ∈
  {`Intended`, `NotNeeded`, NULL}. Unused seats are `quantity_purchased −
  quantity_assigned`; the customer says whether they are kept on purpose
  (`Intended` — noted, never counted) or not needed (`NotNeeded` — over-licensing,
  counted from the line's Microsoft renewal). NULL = not answered: left out.
  Reader: the headline and its ramp (ENGINE_SPEC 6.11). GUI surface: the line's
  expander (Unused seats answer, Renews date), the row chips, the readout's
  Unused licences section and the Data Inspector.
- **Out of scope (first-class):** `out_of_scope` (bool, default false;
  TARGET_SCHEMA §4.4, D23) — a licence no plan includes (Visio, Teams Rooms…) that
  came in with the customer's export. It stays listed, greyed, but is in no
  number: `Engagement.licenses_in_scope` (the only list the engine hydrator, the
  coverage comparison, the recommender, licence caps, the review, the narratives and
  every readout total read) leaves it out. Readers: the hydrator's filter, the
  review's `license_out_of_scope` note, the HTML readout's and PDF's "Not part of
  this workshop" line and the Excel licence sheet. GUI surface: the line's
  expander ("Out of scope for this workshop") and its row chip.
- **One-off licences (first-class, D31):** `one_off` (bool, default false) — today's
  form of TARGET_SCHEMA §4.4 `applies_to = OneOff`: a licence held outside any
  persona (a shared mailbox, a service account, one specialist seat). And
  `seats_answer` ∈ {`HeldByPersonas`, `OneOff`, NULL} — who holds the seats no
  persona is shown to hold: the seats beyond the people of the line's personas, or
  every seat of an untagged per-user line with fewer seats than the people. NULL =
  not answered, read as one-off. The interpreter derives `one_off_seats` and
  `one_off_annual` (ENGINE_SPEC 6.0); a one-off part is in no persona's share and no
  delta, only in the rollup's `expected_microsoft_today_annual`,
  `expected_microsoft_after_annual` and `one_off_microsoft_annual`. Readers: the
  interpreter (shares, seat caps, the `licence_extra_seats_unanswered` and
  `licence_holders_unknown` findings), the engine and the readouts' expected total
  Microsoft spend line. GUI surface: the line's expander ("Seats no persona holds":
  the one-off tick and the seats question), its row chip, the Review step and the
  Data Inspector.
- **"Same as" a library plan (first-class):** `bundle_id` (FK `Bundle`, nullable;
  TARGET_SCHEMA §4.4 `bundle_key`, D23) — a person's explicit link, answered on the
  unknown-licence card. The customer's `sku_reference` is kept for display; the
  line reads as the linked plan. Written only by `PUT …/licence-names/answer`
  (read-only on the line's API). Readers: the interpreter's licence read state (`tco_engine/interpret.py`) (the
  hydrator, the recommender, the coverage comparison), the Settings licence-name
  list. GUI surface: the card, a "same as …" row chip and the Data Inspector. A
  plan a line is linked to can't be deleted (409).
- **How a line is read** (the interpreter's licence read state (`tco_engine/interpret.py`), TARGET_SCHEMA "Reading a
  line", D23), first match wins: **out of scope** (delivers nothing, in no number) →
  **linked** (`bundle_id`: its plan's ratified coverage) → **mapped** (its confirmed
  `CurrentLicenseOutcome` rows, §4.5b) → **named** (legacy coverage entered on the
  Coverage map against this exact name) → **resolved** (its name resolves to a
  plan with coverage: key, alias, name, catalog title) → **unread**. An explicit
  answer outranks resolving the name, so a mapping keeps counting after the library
  later learns the name. An **unread** line's cost counts, but its personas'
  capability changes are left out: no new outcomes (`empty_reason`
  `licence_unread`), no dropped capability, the review's `license_unread` check
  and a left-out entry, and a note on the PDF's group page and method page.
- **CRUD:** `GET/POST/PATCH/DELETE …/current-licenses`; `persona_ids` on the body
  replaces the tag set. The unknown-licence card answers per **licence name**
  (compared as name resolution compares it: case and spacing ignored) and writes
  every line of that name: `GET …/licence-names`, `PUT …/licence-names/answer`
  (`same_as` / `library` / `out_of_scope` / `clear`), `PUT …/licence-names/outcome`
  (`add` / `confirm` / `remove`), and the AI suggestion
  `POST /api/admin/engagements/{id}/ai/suggest-licence-outcomes`. Linking to a plan
  the engagement has no coverage for copies the library's coverage for that plan
  (and any library outcome it needs, with that outcome's library coverage on every
  plan) — a person's click, reported back.
- **Engine role:** the Microsoft side of a persona's current spend. A line's
  total cost is distributed across its tagged personas by headcount (ENGINE_SPEC
  6.2), so a shared line is never double-counted.

### 4.5a CurrentLicensePersona — license↔persona tags
- **Identity:** `uuid` plus a unique `(current_license_id, persona_id)`.
  **Scope:** engagement-scoped (via the license). **Association object** — the
  first-class many-to-many so one line can apply to several personas.
- **Why first-class:** it's the seam where the future **partial application**
  (e.g. "5% of Knowledge Workers") will live as an `applies_pct` field on the
  tag, without reshaping the license or the engine contract.

### 4.5b CurrentLicenseOutcome — what an unknown licence delivers
- **Identity:** `uuid` plus a unique `(license_id, outcome_id)`. **Scope:**
  engagement-scoped (via the license). **Association object** — "this line
  delivers this outcome", for a licence the library doesn't know (TARGET_SCHEMA
  §4.4 `current_license_outcomes`, D23).
- **Fields:** `ai_suggested`, `ratified` — like coverage, an AI suggestion is
  stored unconfirmed and counts only once a person confirms it.
- **Written by** the unknown-licence card (ticks, AI suggestions, confirmations),
  once per licence name onto every line of that name; cleared by any other answer.
  Read only while the line has no `bundle_id`. Deleting an outcome deletes its
  rows; Duplicate copies them with the outcome ids remapped.
- **Readers:** the interpreter's licence read state (`tco_engine/interpret.py`) (state `mapped`), the card, the Settings
  licence-name list. GUI surface: the card's chips and the Data Inspector's
  "Delivers (answered on Other tools)" column (`CurrentMicrosoftLicense.outcome_ids`).

### 4.5c Licence names answered by hand (derived, persists nothing)
`GET /api/admin/licence-names` (TARGET_SCHEMA §3.4, D24): every licence name
engagements linked to a plan or mapped to outcomes, each distinct answer and how
many engagements gave it — licence, plan and outcome names and counts only, never
customers. From it an admin adds the name as a plan's alias
(`POST /api/admin/licence-names/alias`) or as a new plan with that library
coverage and the name as its alias (`POST /api/admin/licence-names/plan`; a base
plan, unpriced — so never recommended — until a catalog SKU is mapped to it).
Engagements that already answered keep their answer. GUI surface: Settings →
Licence names.

### 4.6 ThirdPartyProduct — non-Microsoft spend
- **Identity:** `uuid`. **Scope:** engagement-scoped.
- **Field ownership:** user-entered only (`name`, `raw_cost`, `cost_period`,
  `covered_count_override`, `is_managed`, `tooling_pct`, `renewal_date`,
  `extra_seats_answer`), plus provenance. `extra_seats_answer` ∈ {`ExtraSeats`,
  `PeopleWhoStay`} answers what the seats beyond the personas who hold the tool are
  (GUIDED_PLAN G4); NULL reads as `PeopleWhoStay`. Edited in the tool's details,
  shown only when the tool covers more seats than its personas hold. Nothing derived is stored on the row (TARGET_SCHEMA §4.5).
- **`tooling_pct`:** NULL = inherit the engagement's default; code never writes the
  resolved value back. Values stored before this rule are kept as explicit values
  (TARGET_SCHEMA §12: today's data can't tell chosen from inherited); a person
  clears the field to inherit.
- **Derived (interpreted, never stored):** annual cost (`×12` if monthly), the
  effective tooling % and its source, effective cost (`annual × tooling` when
  managed), people covered (ENGINE_SPEC 6.0a: the personas' headcount — every
  persona when untagged — unless the seat count is higher and the extra seats are
  people who stay), standing and extra seats, and cost per person — all in `tco_engine/interpret.py`. The tool
  API returns them read-only beside the entered fields (`annual_cost`,
  `covered_count`, `persona_covered_count`, `effective_annual_cost`,
  `per_unit_annual_cost`, `effective_tooling_pct`, `tooling_source`). People covered
  is a core field on the row: editing it sets `covered_count_override`, with the
  personas' headcount shown as the placeholder.
- **Upgrade:** the stored derived columns are dropped at startup. Before they are,
  a value typed into the old covers column (non-zero, different from the personas'
  headcount, no override) is kept as `covered_count_override` (`db._preserve_manual_covers`).
- **CRUD:** `GET/POST/PATCH/DELETE …/third-party`; `persona_ids` on the body
  reconciles the tag set.
- **Relationships:** target of `CoverageMapEntry` (third-party); **many-to-many** to `Persona` via `ThirdPartyPersona`
  (§4.6a), mirroring current licensing.
- **GUI:** the Other tools step puts the walkthrough's questions on the row —
  cost and period, renewal date, who uses it (persona tags), managed — and vendor,
  the managed share and the covers override in the expander. Covers is no longer a
  row field: it is derived from the groups unless overridden in the expander.
- **Retired:** `unit_basis` (Users / Devices / Units) — never read by any
  calculation (everything is per person, TARGET_SCHEMA D13); dropped via
  `_RETIRED_COLUMNS`.

### 4.6a ThirdPartyPersona — product↔persona tags
- **Identity:** `uuid` plus a unique `(third_party_product_id, persona_id)`.
  **Scope:** engagement-scoped (via the product). **Association object** — the
  many-to-many mirror of `CurrentLicensePersona`, so one product can serve several
  personas and is the future home of partial application (`applies_pct`). Today the
  tags are attribution/presentation; how they feed the engine (offset scoping vs
  covered-population) is a deliberate open decision, so the math is unchanged.

### 4.7 CoverageMapEntry — the product↔outcome matrix
> **Bundle-keyed (slice B):** Microsoft SKU coverage now carries `bundle_id` (the
> canonical §4.4b Bundle it applies to); `microsoft_sku_reference` holds the bundle
> name for display. The engine keys coverage by `bundle_id or microsoft_sku_reference`
> and resolves scenario/license references through `services/bundles.resolve_bundle`
> — so `Microsoft 365 E3`, `E3`, or a mapped catalog title all land on the same
> coverage. Existing rows are backfilled onto bundles on startup.
- **Identity:** `uuid`. **Scope:** engagement-scoped.
- **Relationships:** hard FK `outcome_id`; **polymorphic product link** keyed by
  `product_kind`: `MicrosoftSku` → soft ref `microsoft_sku_reference` (string);
  `ThirdParty` → hard FK `third_party_product_id`.
- **Field ownership:** seeded (Microsoft coverage, `ratified = true`); user-entered
  or AI-proposed (third-party).
- **`coverage` is a plain `String` column, not a DB `Enum`.** Coverage is binary —
  the row existing means covered (there is no partial), so `"Full"` is the only value
  written. Engagements created by older, multi-valued versions carry legacy markers
  (`"Partial"`/`"None"`); a SQLAlchemy `Enum` raises `LookupError` when *reading* any
  value outside its tuple, so a single stale row 500'd every read of this table (the
  coverage map, engine, exports). A `String` reads legacy values back harmlessly;
  `_backfill_binary_coverage` normalizes them to `"Full"` at startup. Same for
  `DefaultBundleCoverage.coverage` (§4.4c). Do not reintroduce an `Enum` here.
- **Provenance / gate:** `ai_suggested` + `ratified`. **Only `ratified = true`
  rows hydrate into the engine.** This is the single ratify gate.
- **Origin (system-derived):** `source` (TARGET_SCHEMA §4.7) — `library` when
  copied from the shared library (engagement creation, a Library updates item,
  "use the library's list"), `engagement` when a person added it here
  (`POST …/coverage`), NULL for rows from before it was recorded. Reader: the
  Library updates review never offers to remove an `engagement` row. GUI surface:
  the hover on a Microsoft coverage chip and the Data Inspector ("Origin").
  Removing a library row by hand records a `LibraryUpdateDecision` (§4.7a) so the
  review doesn't offer it back — the current code deletes where the contract
  archives.
- **CRUD:** `GET/POST/PATCH/DELETE …/coverage`, plus the domain action
  `POST …/coverage/{id}/ratify`.
- **GUI surface (slice E2):** the Coverage map now edits **Microsoft bundle
  coverage** too, not just third-party — a per-bundle editor (add/remove an outcome,
  ratify) mirroring the third-party section. Adding by bundle name resolves onto the
  bundle (`bundle_id` set) via `resolve_bundle`; entries that resolve to no staple
  are surfaced under "Unmapped Microsoft references" so nothing is hidden.

### 4.7a LibraryUpdateDecision — "not for this customer"
- **Identity:** `uuid`. **Scope:** engagement-scoped (cascade-deleted with it).
  TARGET_SCHEMA §4.7 `library_update_decisions`.
- **Fields:** `kind` ∈ {`outcome_added`, `coverage_added`, `coverage_removed`,
  `licence_in_library`}; the subject — `bundle_id` + `outcome_key` (the library
  outcome's stable key) for the coverage kinds, `outcome_key` for `outcome_added`,
  `license_id` for `licence_in_library`; `reason` ("Not for this customer", or
  "Removed … by hand"); `decided_at`. No user identity yet (the app has none).
- **Written by** "Not for this customer" on the review and by removing a library
  coverage row by hand; **deleted by** Undo, or with its licence line. Duplicate
  copies them. **Readers:** the review (hides decided items), its declined list.
  GUI surface: the Library updates card's "declined for this customer" list, with
  Undo.

### 4.7b Library updates review (derived, persists nothing else)
`GET …/library-updates` compares the engagement's copy with the shared library
(`services/library_updates`) and lists each difference not yet applied or
declined, one item per outcome, plan or licence name: `outcome_added` (a library
outcome the engagement lacks), `coverage_added` (a plan's library outcomes the
engagement uses but has no row for — "The library now has …" for a plan it has no
rows for), `coverage_removed` (rows the library no longer lists, for outcomes and
plans the library still has, never `source = engagement`), `licence_in_library` (a
licence name answered with outcomes that the library now reads as a plan).
`POST …/library-updates/apply`, `…/decline`, `…/apply-all` and
`DELETE …/library-updates/decisions/{id}` act on it. Nothing changes until a person
clicks; applying moves the numbers (a presented snapshot keeps its own). A new
engagement has nothing waiting. Surfaces: the card on Coverage check, a notice on
every other step while items wait, and the review's `library_update_pending` note.

### 4.8 PersonaScenario — the target-state plan
- **Identity:** `uuid`. **Scope:** engagement-scoped. One per persona in practice.
- **Relationships:** hard FK `persona_id`; the base plan is the nullable FK
  `bundle_id` when a person picked one (TARGET_SCHEMA §5.2 `base_bundle_key`), with
  `target_sku_reference` the name as entered. With no pick, the name is resolved
  (a soft ref). Every picker sets `bundle_id`: the SKU picker (a catalog SKU's
  plan), ⚡ "Use", "Fill in recommended plans", the seat-cap split, a carve-out onto
  the same plan, and duplicate. Typing a different plan's name drops it. The
  interpreter reports `plan_source` (picked / name / none), shown under the plan on
  Future state. **Add-on bundles** via `ScenarioAddon` (§4.8a).
- **Field ownership:** user-entered (`target_sku_reference` + `target_unit_price_annual`
  = the base bundle & its list price, `target_discount_pct`, the price-override pair
  below, `in_scope`, `term_duration`/`billing_plan`). Its spend and delta are
  **calculated on read** (`services/results`), never stored on the row.
- **Price override (first-class):** `price_override` (bool) + `overridden_price_annual`
  — the same mechanism as the current line (§4.5), applied to the composed **net**
  target. The base SKU + add-ons are unchanged, but the customer pays a negotiated
  net $/seat/yr. The interpreter's scenario `net_annual` = the override when on, else
  `(base + add-ons) × (1 − discount)`; the override **supersedes** the discount
  (which stays available when the override is off) and is what the engine consumes.
  The "% off list" badge is measured against `composed_list_annual` (base + add-ons,
  pre-discount).
- **Line-level quoting basis:** `term_duration` / `billing_plan` (NULL = inherit
  the engagement defaults — the bottom tier of the §4.1 hierarchy). Changing
  either on a PATCH **requotes** the base bundle and every add-on from the
  catalog at the new basis (`_requote_scenario`); prices stay hand-editable
  afterward, and a quote that finds nothing (price 0) never clobbers a manual
  price. Prices are stored annualized (the engine's canonical unit); the GUI
  edits and displays per-seat **monthly** ($/yr ÷ 12) as the human-facing unit.
- **Composition:** future state = base bundle **+** add-ons. The hydrator unions the
  covered outcomes and sums the list prices, then applies the discount → the net
  `target_unit_price_annual` the engine consumes (ENGINE_SPEC 6.2/6.3). The engine
  carries only the base name (`target_sku_reference`); for **display**,
  `compute.attach_target_labels` composes the full `target_label` (base + add-on
  names, e.g. *Office 365 E3 + Enterprise Mobility + Security E3*) onto each result
  scenario, so every readout/export names the whole target, not just the base.
- **CRUD:** `GET/POST/PATCH/DELETE …/scenarios` (`addons` on the body reconciles the
  set). Toggling `in_scope` and calling `compute` triggers a **total** recompute.

### 4.8a ScenarioAddon — an add-on bundle on a scenario
- **Identity:** `uuid`. **Scope:** engagement-scoped (via the scenario).
  **Association object** linking a scenario to an add-on `Bundle` with its own
  `unit_price_annual`. Composing base + add-ons is how "E3 + E5 Security" is modeled.
- **Eligibility gate:** on create/PATCH, each add-on is validated against the
  scenario's base bundle via `AddonEligibility` (§4.4d) — an add-on not eligible for
  the base is rejected (422), so a scenario can never compose an impossible pairing
  (e.g. F5 Security onto E3). The Scenarios tab only offers eligible add-ons.

### 4.8b Business Premium swap — RETIRED (superseded by the carve-out, §4.2b)
An engagement toggle (`bp_swap_enabled`) plus a per-persona opt-out
(`bp_swap_optout`) used to redirect capability-eligible scenarios onto Business
Premium, filling the 300-seat tenant cap (§4.4e) with the most-saving personas.

It moved **whole personas**. Because a persona is the licensing unit, any persona
larger than 300 could never fit — and at enterprise scale every persona exceeds it,
so the toggle could not change a single number on a real engagement. Worse, it did
so silently: the box was ticked, the TCO did not move, and nothing explained why.

The carve-out (§4.2b) expresses the same intent as data the engine already costs:
carve 300 seats into a child persona targeting Business Premium. Both columns are
retired via `_RETIRED_COLUMNS` and physically dropped; `services/swap.py` and the
`bp_swap` compute-response block are gone. The seat cap is unchanged and now counts
a carve-out's seats like any other scenario — no swap-specific branch in
`services/limits`.

### 4.8c ToolContract — a vendor contract broken into cost lines
GUIDED_PLAN G12. One invoice and one renewal; its cost lines are
`third_party_products` rows with `contract_id` set.
- **Identity:** `uuid`. **Scope:** engagement-scoped (cascades with the engagement).
- **User-entered:** `name`, `vendor`, `total_cost`, `cost_period`, `renewal_date`.
- **Derived (interpreted, never stored):** the contract's annual total, what its
  lines account for, and the remainder. A positive remainder is read as one more
  line, "<contract> (not broken down)", delivering every outcome of the lines and
  held by every persona any line is held by, so it goes away only when all of them
  are replaced. A line with no renewal date renews with its contract. A $0 line is
  not "left out" (the remainder carries the money). Lines above the total raise
  `contract_lines_exceed`.
- **CRUD:** `GET/POST/PATCH/DELETE …/contracts` (delete removes its lines and their
  coverage). `POST …/third-party/{id}/break-down` turns a tool used for two or more
  things into a contract with the tool's cost, period and renewal, and one $0 line
  per outcome with the tool's personas and seats; no number changes until amounts
  are typed.
- **GUI:** the guided pricing step (a contract screen, and "Break this down" on a
  tool) and the Contracts table under the tools in the detail view.

### 4.8d PracticeService, PracticeServiceOutcome, ScenarioService — the practice's services
GUIDED_PLAN G13–G15.
- **PracticeService:** install-wide, entered by an admin in Settings → Practice
  services; **never seeded** (names are runtime data, CLAUDE.md white-label rule).
  `name`, `kind` ∈ {`ManagedSecurity`, `Calling`, `Other`}, `price_monthly` (per
  user), `description`, `sort_order`, `archived` (hidden from pickers, kept where
  used). CRUD: `GET/POST/PATCH /api/admin/practice-services`.
- **PracticeServiceOutcome:** (`service_id`, `outcome_key`): what the service
  delivers, by library outcome key, validated against the library.
- **ScenarioService:** (`scenario_id`, `service_id`, `price_monthly`): a service in a
  persona's future state, with its price per user per month locked when it was added
  (NULL = added before locking; the current price is read). When Settings changes the
  price, Review and the services card show `service_price_changed`; "Apply the new
  price" (`POST …/practice-services/{id}/apply-price`) moves this engagement onto it. Set with `PUT …/scenarios/{id}/services`; shown on the guided
  Managed security and Calling steps and on the detail Future state step.
- **Read by:** the interpreter (the services' outcomes join the scenario's coverage;
  their price is `services_unit_price_annual`, ENGINE_SPEC 6.2a) and the result's
  `views.sections` (Microsoft 365 / managed security / calling, and the managed
  share a managed-security service replaces, G14), shown on Summary, the guided
  steps and the HTML/PDF readout. A library outcome
  `managed-detection-response` (Security operations) is what a managed SOC tool and a
  managed-security service both deliver.

### 4.9 ProductDisposition — retired
The operator's keep-or-retire decision (forced full elimination, intended
residual) is retired (GUIDED_PLAN G7): displacement is like for like, and the one
real question is `third_party_products.extra_seats_answer`. The table is dropped at
startup (`db._RETIRED_TABLES`). The tool's disposition is still calculated on read.

### 4.10 EngagementSnapshot — reproducible readout
- **Identity:** `uuid`. **Scope:** engagement-scoped (now cascades with the
  engagement like every other child).
- **Field ownership:** engine-output frozen at capture time (`payload_json`),
  plus `label`, `catalog_version`, `created_at`.
- **CRUD:** `POST/GET …/snapshots`, `GET …/snapshots/{id}`. Immutable once written
  — a snapshot is a record, not editable state.
- **Presented:** `is_presented` marks a snapshot taken when the customer PDF was
  produced (`POST …/customer-report.pdf`), and `Engagement.presented_snapshot_id`
  points at the latest one — the numbers the customer was handed (TARGET_SCHEMA §8;
  a soft reference so the two tables don't depend on each other at create time).
  GUI: the Summary step's "Last created …" note and the snapshot list's
  `is_presented` / `is_baseline`.
- **Workshop delivered:** marking a workshop delivered takes a snapshot labelled
  "Workshop delivered" and points `Engagement.delivered_snapshot_id` at it.

### 4.10a-sexies Review and the customer PDF (derived, persist nothing else)
- `GET …/review` (`services/review.py`) — every check that works without AI, each
  with the walkthrough step that fixes it, and the list of what is **left out**
  because it wasn't answered (unused seats, tools with no cost / users / uses,
  unconfirmed gaps, undecided partly-replaced tools). A pure read: it runs the
  engine without persisting.
- `GET …/readout.html` and `POST …/customer-report.pdf` (`services/readout.py`) —
  one document (TARGET_SCHEMA D26): the HTML readout, and the same HTML printed by
  WeasyPrint as the leave-behind. Cover, the headline (the run rate over the
  horizon, each source's share of the savings, the ramp), quick wins, a page per
  persona, the spend bridge, every third-party tool, assumptions with *How we
  calculated this* from `app/content/help_text.json`, and next steps. Branded by
  `PracticeBranding`. It only displays computed numbers; anything left out does not
  appear.
- `GET /api/help-text` — that same help-text file, for the GUI tooltips. Content,
  not domain data: changed by a reviewed PR, never in Settings.

### 4.10a Best-bundle analysis (derived, persists nothing)
The optimizer (`tco_engine/optimizer.py`) evaluates every candidate Microsoft
bundle as a persona's target and ranks by TCO. It is a **pure computation over
existing first-class objects** — it stores no new state, which is the correct
"don't create second-class data" outcome:
- **Candidate bundles**: the `is_bundle` Microsoft SKUs from the coverage seed,
  intersected with the engagement's ratified `CoverageMapEntry` rows.
- **Required outcomes**: the outcomes the persona's current Microsoft licenses
  deliver and its declared requirements (`PersonaRequirement`); each carries
  `sources` (`licence`, `requirement`). A third-party tool's outcomes are kept the
  cheapest way (TARGET_SCHEMA D28): an add-on joins only when it retires a tool for
  less than the tool's credit. Each add-on carries `closes` / `retires`, and each
  option `kept_products` (tools it leaves in place), all shown in the ⚡ panel.
  Only priced add-ons are composed, onto a priced base.
- **Carve-out family** (TARGET_SCHEMA D29): for a persona with a parent or carve-outs,
  the family decides each tool together (retire for all or none, lowest family net
  cost). The response's `family` names the members and what the decision retires and
  keeps; the recommended row carries `family_choice`, and the persona's own cheaper
  plan stays listed with `cheaper_alone` / `alone_saves_annual`. All derived, nothing
  stored. `GET /carve-out-drift` (services/lineage) also lists carve-outs whose
  chosen plan keeps a tool the parent's retires, or the reverse (`plan_keeps`,
  `plan_retires`), shown on Future state.
- **Added outcomes**: bundle coverage minus everything the persona has today
  (MS + third-party) — the upside story.
- **Prices**: catalog annual ERP (the customer-facing retail baseline), resolved
  deterministically at the engagement's pricing basis (§4.1) — ratified
  SKU→Bundle rows first, then tolerant title match (exact name or alias first at
  the same basis) — overridable per request.
The chosen bundle is applied by writing a normal `PersonaScenario` (§4.8); the
analysis itself is transient.

### 4.10a-bis Pre-readout sanity check (derived, persists nothing)
`POST …/sanity-check` runs an advisory AI pass right before a readout: it
computes the engagement, builds a compact summary (`services/sanity.build_sanity_payload`
— pure), and asks an **inexpensive** model (`GlobalDefaults.sanity_check_model`,
else `settings.sanity_check_model`) via the editable `readout_sanity_check`
AiPrompt to flag likely mistakes (implausible per-seat prices, assigned > purchased,
coverage/headcount mismatches, contradictory deltas). It returns
`[{severity, field, message}]` for the operator to eyeball on the Readout view.
Like §4.10a it **stores no new state and never feeds the math** — it is a pure
read over existing first-class objects, the correct "don't create second-class
data" outcome. `services/sanity.normalize_findings` is the pure validator (kept
separate from the HTTP call for unit testing).

### 4.10a-ter Scenario business narrative (stored, regenerated on demand)
`POST …/narrative` drafts the sales story for each in-scope persona scenario —
today / what's new / value — grounded in the computed scenarios
(`services/narrative.build_narrative_payload` — pure: persona, headcount, current
SKUs, target bundle + add-ons, displaced third-party tools, the per-persona
`new_outcomes` the move lights up **and the `dropped_outcomes` it gives up**, and the
annual delta), via the editable `scenario_narrative` AiPrompt on the resolved main
model — the prompt names any dropped capability so a narrative never sells a
right-sizing as pure gain. Returns
`[{id, persona, today, whats_new, value, source_tag}]` on the Readout view. The result
is **stored on the engagement** as `ScenarioNarrative` rows (persona_id +
snapshotted persona_name, today/whats_new/value, generated_at, provenance
`AISuggestedUnconfirmed`) so it survives navigation — `GET …/narrative` returns
the stored set; `POST …/narrative` regenerates and replaces it wholesale.
`PATCH …/narrative/{id}` is the operator edit (partial: today / what's new /
value, via the ✎ control on the Readout tab): the AI output is a draft, the
SA's reviewed wording is the record — an edit re-tags the row `Estimate`
(human-asserted) and the GUI badge flips from "AI draft" to "edited".
Regeneration still replaces edited rows, so edit after the final generation. The
payload now also carries the **Customer Info context**
(`build_customer_context`: name, industry, HQ, website, size, notes) so the
prompt can weave supportable market-direction / headline / M&A observations in
(grounded by web search when the operator enabled it). Advisory — it **never
feeds the math**; a draft the SA reviews. It is the buildable-today part of the "business narrative" goal; the
market-research enrichment (an external agent) and the Forrester TEI soft-savings
overlay (§10) attach later as their own first-class overlays, not edits here.

### 4.10a-quater Coverage check / gap validation (derived, persists nothing)
`GET …/coverage-gaps` returns, per persona, the outcomes the persona's **proposed
target scenario** (base bundle + add-ons) would deliver that are **not** delivered
today — the *new-outcome* candidates worth validating (not the whole outcome
library). "Delivered today" reads existing coverage: the persona's current
Microsoft licensing (each line as it is read, §4.5; tagged-or-org-wide lines)
plus third parties whose ratified coverage applies to the persona — **tagged to
it, or untagged (org-wide, mirroring current licensing)** so established
coverage-map mappings count even before a product is persona-tagged. It is a pure
read over existing relationships — no new state, no new field. The computation
lives in `services/compute.persona_coverage_gaps` (shared with the readout's
New-outcomes section, §6.2 step 4); each uncovered outcome carries
`{id, name, description}` so consumers can show what the capability is, not
just its label.

The Coverage Check step (between Scenarios and Readout) asks the customer about
each gap — *"you don't have this today: is that expected, or is it covered somehow
outside this inventory?"* — and records the answer:
- **not delivered today** — a `CoverageGapAnswer` (§4.10a-quinquies) of
  `NotDeliveredToday`: a confirmed gap, shown as a **new outcome**;
- **covered outside this inventory** — a `CoverageGapAnswer` of
  `CoveredOutsideInventory`: it counts as delivered today, so it drops off the
  gap list and is never claimed as new or costed (listed as
  `covered_outside_outcomes`, with an undo);
- **map a third party that actually delivers it** — a `CoverageMapEntry`
  third-party row **+** a `ThirdPartyPersona` tag so it counts for the persona;
- **add a new third party**, or leave it **unanswered** — then it is never
  claimed as new (TARGET_SCHEMA D21).

Each uncovered outcome carries its `answer` / `answer_id`, and the response splits
them into `confirmed_new_outcomes` and `unconfirmed_outcomes`. An outcome is
*new* iff the target delivers it, nothing in the inventory delivers it today,
**and** the customer confirmed that. The old `$0 "Covered elsewhere (out of
scope)"` placeholder tool is no longer created; engagements that already have one
keep reading correctly.

**Capability-honesty guards (derived, no new field).** A persona can hold several
current licenses (a many-to-one relationship); its capability is the union of all of
them. The new-outcomes check above is one-directional — it only finds what a target
*adds* — so `persona_coverage_gaps` also returns two guards the Coverage Check renders
as amber warnings:
- `unmapped_current_licenses` — the persona's **unread** licence lines (§4.5), once
  per licence name: cost counted, what they deliver unknown. Each says whether it
  `resolves_to_bundle` (a library plan this engagement has no coverage for — the
  card offers the library's list) or not. Every one is answered on the
  unknown-licence card (Other tools); until then the persona's capability changes
  are left out (no new outcomes, no dropped capability, nothing to ask on this
  step). This is what caught the *Office 365 E3 + EMS E3* trap before EMS was
  modelled (§4.4b).
- `dropped_outcomes` — outcomes the persona's **current Microsoft licensing** delivers
  that the proposed target will **not** — the reverse of `uncovered_outcomes`. A
  downgrade becomes a confirmed choice, never a silent loss. Empty when the target
  itself is unmapped (below): a target that delivers no *mapped* outcome would
  otherwise appear to drop the persona's entire capability.
- `unmapped_target` / `target_unmapped` — the target references (base bundle and
  add-ons) that contribute **no** ratified coverage, each flagged with
  `resolves_to_bundle` exactly as above. With every reference unmapped there is
  nothing to compare, so the persona's capability story is a **data gap**, not a
  finding — no new outcomes, no drop.
- `org_wide_current_licenses` — the **untagged** current licence lines that decide a
  "nothing new" verdict. An untagged line is org-wide (it counts for every persona,
  the deliberately conservative reading of §6.3a), so a line another persona actually
  holds can make this persona's target look fully redundant. Naming the lines is what
  points the operator at the fix: tag them.

**No silently-empty capability story.** `compute.new_outcomes` lists **every**
in-scope persona that has a target, not only those with something new. A persona
with nothing new carries `empty_reason` ∈ {`awaiting_confirmation` (gaps exist but
the customer has not answered them), `target_unmapped`, `covered_org_wide`,
`covered_today`} and the `empty_reason_text` every surface prints — the HTML
readout (a muted note in place of the chips), the in-app Readout, and a `None` row
on the xlsx **Capability changes** sheet. The three causes mean very different
things — two are data to fix, one is a real finding — and printing none of them is
indistinguishable from the section having disappeared.

**Readout reconciliation.** Right-sizing legitimately sheds capability, so the
saved-dollars headline stays — but every surface that shows the savings shows the
trade-off. `compute.dropped_capability` (the mirror of `new_outcomes`) feeds a
**Capability trade-offs** section in the HTML readout (with a headline caveat naming
how many personas are affected) and the in-app Readout, a **Capability changes** sheet
in the xlsx, and the `scenario_narrative` AI payload/prompt — all derived, all omitted
when nothing is dropped.

### 4.10a-quinquies CoverageGapAnswer — the customer's answer about a gap
- **Identity:** `uuid`. **Scope:** engagement-scoped; also owned by its persona
  (deleted with it) and cleared when its outcome is deleted.
- **Relationships:** hard FKs to `Persona` and `Outcome`. Unique per
  (`persona_id`, `outcome_id`).
- **Field ownership:** user-entered `answer` ∈ {`NotDeliveredToday`,
  `CoveredOutsideInventory`}; provenance `source_tag`; system `updated_at`.
- **CRUD:** `GET …/coverage-gap-answers`, `PUT …/coverage-gap-answers` (upsert by
  persona + outcome), `DELETE …/coverage-gap-answers/{id}` (back to unanswered).
- **Readers:** `compute.persona_coverage_gaps` → the Coverage Check and the
  readouts' New outcomes (§4.10a-quater). Copied by carve-out and Duplicate.
- **GUI surface:** the Coverage Check answer per gap, the covered-outside pills
  and the Data Inspector.

### 4.10b AiPrompt — editable AI instructions
- **Identity:** `uuid` PK plus a unique `key` per AI function
  (`coverage_suggest`, `third_party_parse`, `current_license_parse`,
  `sku_bundle_map`, `readout_sanity_check`, `scenario_narrative`,
  `customer_research`). **Scope:** **global**.
- **Field ownership:** seeded from `seeds/ai_prompts.json` (`label`,
  `description`, `instructions`); the operator edits `instructions` at runtime and
  can reset to the seeded default. `updated_at` stamps edits.
- **Why first-class:** every AI call's system prompt is a row here, not a string
  literal in `services/ai.py` — so what is consistently being sent is visible and
  tunable in one place (Settings) when output isn't great. `services/ai_prompts.py`
  is the uniform CRUD/seed module; new AI functions add a seed key and are
  inserted on startup without disturbing operator edits to existing ones.
- **Advisory only:** editing a prompt never changes stored engagement data; AI
  output still passes through review (coverage ratification / parse preview).

### 4.11 Out-of-band data sets
- **GlobalDefaults / Settings (PRD 5.10):** the single-row `GlobalDefaults` table
  holds operator-editable, engagement-seeded defaults — `default_tooling_pct`,
  `default_segment` (the ground floor of the pricing-basis chain, §4.1),
  `default_ecif_roi_conservative` / `default_ecif_roi_generous` (10 / 5 — the
  ground floor of the per-engagement ECIF ratios, §4.1), and the operational
  `openrouter_model` /
  `sanity_check_model` (the latter an inexpensive model for the advisory
  pre-readout sanity check; blank falls back to `settings.sanity_check_model`).
  Each model also has a per-model `openrouter_web_search` / `sanity_check_web_search`
  flag: when set, that model's OpenRouter calls attach the provider-agnostic web
  plugin so answers can be grounded in live search results (off by default — it
  adds cost and latency, so the frequent sanity-check pass stays search-free unless
  the operator opts in). Edited in Settings → Defaults (`GET/PUT /api/admin/defaults`); new engagements
  copy the domain defaults on creation ("seed, then own"). The versioned **seed files**
  (`outcomes.json`, `coverage.json`) remain the source for the outcome/coverage
  libraries. Add new global defaults here, not as scattered constants.
- **Secrets:** the OpenRouter key lives in the encrypted store
  (`services/secrets.py`), not the relational DB. Same get/set/delete contract,
  swappable for Azure Key Vault. Price-sheet sync uses interactive login and
  stores no token.

---

## 5. Hard FKs vs soft references (an explicit rule)

Two link styles exist on purpose:

- **Hard FK** (`persona_id`, `third_party_product_id`, `outcome_id`): both rows
  live in the same engagement; integrity and cascade matter; resolution is a join.
- **Soft reference** (`sku_reference`, `target_sku_reference`,
  `microsoft_sku_reference`): a **string** naming a Microsoft SKU. We use a soft
  ref because:
  1. the catalog is **global and versioned** while the reference is
     **engagement-local**, so a hard FK would couple a customer row to a specific
     catalog row that may be superseded next month;
  2. a customer may name a SKU the current catalog does not (yet) contain;
  3. the engine's displacement test keys off the **coverage map**, which is itself
     keyed by the same `sku_reference` string — so the string is the join key
     across coverage, scenarios, and current licenses consistently.

Rule of thumb: **same-engagement → hard FK; reference to global/versioned catalog
→ soft string ref.** Resolve soft refs through one lookup helper, never ad hoc.

---

## 6. Lifecycle flows

### 6.1 Engagement creation (library → scoped copy)
`POST /api/engagements` → `services/seeds.seed_engagement()`:
1. copy every `outcomes.json` entry into an engagement-scoped **Outcome** (carry
   `seed_key`);
2. copy every `coverage.json` Microsoft-SKU mapping into an engagement-scoped
   **CoverageMapEntry** (`ratified = true`).
The global library is never mutated by workshop edits — this is the
"scoped copy, not shared mutable state" pattern.

### 6.2 Compute (hydrate → engine, on read — nothing persisted)
`results.current_result()` is the one read path every screen, export, snapshot,
Review and Workshop value uses (`GET …/result`; `POST …/compute` is a deprecated
alias). It writes nothing:
1. **Hydrate** ORM rows into pure engine dataclasses, applying the **ratify gate**
   (only `ratified` coverage becomes outcome sets) and reading operator-owned
   disposition fields.
2. Run the pure engine (`tco_engine.compute`).
3. Order the result for display and flag operator decisions that currently have
   no effect (`decision_not_applicable`). Nothing is written back: every read
   reflects every edit, so there is no separate recompute step.
4. It then appends the **license-limit evaluation**
   (`services/limits.evaluate`, §4.4e) as `license_limits` and
   the per-persona **new-outcomes story** (`services/compute.new_outcomes` —
   the Coverage Check computation reused: outcomes the in-scope target lights
   up that nothing delivers today) as `new_outcomes` — all derived, persisting
   nothing, riding on every readout consumer (compute, HTML/xlsx export,
   snapshot). `new_outcomes` also grounds the AI business-narrative prompt
   ("why these capabilities matter for this persona at this customer").
5. The readout surfaces (Readout tab, HTML export) render the spend bridge and
   the headline move summary **per persona** purely from the serialized
   per-scenario fields (`target_spend_annual`, `current_microsoft_annual`,
   `offsets`, `delta_annual`) — the pre-aggregation form of the same numbers the
   rollup sums, so persona columns add to the totals by construction. No extra
   persisted field or shadow structure exists for this view.

### 6.3 Snapshot
`POST …/snapshots` computes, then freezes the serialized result + `catalog_version`
so the readout reproduces even after the global catalog updates.

---

## 7. CRUD surface conventions (the repeatable module)

Every engagement-scoped data set exposes the **same** REST shape, implemented the
same way in `routers/entities.py`:

```
GET    /api/engagements/{eid}/{collection}            list
POST   /api/engagements/{eid}/{collection}            create  (+ write-normalization)
PATCH  /api/engagements/{eid}/{collection}/{id}       partial update (+ write-normalization)
DELETE /api/engagements/{eid}/{collection}/{id}       delete
```

Conventions that make it repeatable, not snowflaked:
- Every handler first calls `_require_engagement(db, eid)` — one ownership guard.
- Every sub-resource handler re-checks `row.engagement_id == eid` before mutating,
  so an id from another engagement 404s instead of leaking.
- Nothing derived is written on create/update: derived values are interpreted on
  read (`tco_engine/interpret.py`) and returned beside the entered fields.
- **Domain actions are explicit verbs**, not magic fields: `…/ratify`,
  `…/dispositions/{id}/override`, `…/duplicate`. Reading the result is a GET
  (`…/result`) and never writes.

**Adding a new first-class data set:** define the §2 contract, add the ORM model
(UUID PK, `engagement_id` FK, cascade relationship on Engagement), add Pydantic
in/out schemas, and add the four CRUD routes. Derived values go in the interpreter. Do not
introduce a second way to represent or fetch that data.

---

## 8. Field-ownership cheat sheet

| Ownership | Who writes it | Examples | Recompute behavior |
| --- | --- | --- | --- |
| **User-entered** | The SA in the workshop | headcount, raw_cost, target price, `in_scope`, override choice | Never overwritten by compute |
| **Seeded** | Library copy on create | Outcome name, Microsoft coverage | Editable; `is_custom`/`seed_key` track origin |
| **Interpreted** | `tco_engine/interpret.py`, on read | a tool's annual / effective cost, people covered, cost per person; effective prices; shares | Never stored; rebuilt on every read |
| **Engine-output** | the engine, on read | disposition, residual, scenario spend | Never stored; rebuilt on every read |

If a field's owner is ambiguous, that is a design smell — pick one before shipping.

---

## 9. Provenance & confidence

- `source_tag ∈ {Invoice, CustomerStated, ListPrice, Estimate,
  AISuggestedUnconfirmed}` on every value-bearing user record. The HTML
  readout's Assumptions & sources section discloses every persona, current
  license, and third-party product tagged ListPrice / Estimate /
  AISuggestedUnconfirmed ("inputs carried as assumptions"); the section is
  omitted when every input is Invoice/CustomerStated.
- `ai_suggested` + `ratified` on coverage entries gate AI proposals out of the
  math until a human confirms.
- Together these mean **every number on the readout is traceable** to who asserted
  it and how confident we are — which is what survives a CFO review.

---

## 10. Future overlays (extend without rebuild)

The deferred modules attach as **new first-class data sets following this same
contract**, never as edits to the engine's core tables:
- **Migration cost ROM** — a one-time-cost overlay table, engagement-scoped,
  joined into the readout as a separate line.
- **ECIF / funding offset** — an offset-line table, same pattern.
- **Soft savings (Forrester TEI)** — its own scoped data set, segregated from hard
  savings on the readout.

Each is added by filling in the §2 contract and the §7 CRUD surface — proving the
point of this document: new data is a new module, not a new snowflake.
