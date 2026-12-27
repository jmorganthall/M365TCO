# Reconciliation Engine Specification (language-neutral)

This is the authoritative, platform-independent specification of the M365 TCO
reconciliation engine (PRD Section 6). The Python implementation in
`backend/tco_engine/` is one rendering of it. A SharePoint / Power Platform /
Dataverse port reimplements **this algorithm** against the Section 5 data model
and must reproduce identical numbers. The code does not port; the model and the
algorithm port.

All money is annualized USD. Period normalization (monthly → annual) happens at
the data layer on input, never inside the engine.

## Inputs (hydrated)

- **Personas**: `{id, name, headcount}`.
- **CurrentLicenseLines**: `{id, quantity_assigned, quantity_purchased,
  unit_price_paid_annual, persona_ids, coverage_scope, covered_outcome_ids,
  renewal_date, unused_seats_answer}`.
  A line may apply to several personas; its cost is distributed across their
  combined headcount (see 6.2). `covered_outcome_ids` is how the hydrator reads
  the line (DATA_MODEL §4.5): its linked plan, its answered outcomes, or its
  name's plan; empty for a line nobody can read yet. Out-of-scope lines are not
  hydrated. `quantity_purchased`, `renewal_date` and
  `unused_seats_answer` (`Intended` | `NotNeeded` | none) feed only the timed
  headline (6.11).
- **Engagement timing**: `{workshop_date, microsoft_renewal_date, horizon_years}`,
  read only by the timed headline (6.11).
- **ThirdPartyProducts**: `{id, name, annual_cost, covered_count, is_managed,
  tooling_pct, renewal_date, delivered_outcome_ids}`. `delivered_outcome_ids` are **ratified** coverage outcomes
  only.
- **PersonaScenarios**: `{id, persona_id, target_sku_reference,
  target_unit_price_annual, in_scope, target_covered_outcome_ids}`.
  `target_covered_outcome_ids` are the **ratified** outcomes the target SKU covers.
  Coverage is **binary** — an outcome is covered or it is not (there is no partial
  coverage); membership in this set is the whole signal.

> Ratified-only rule (6.6 / 5.7): unratified AI suggestions must be excluded by
> the caller before hydration. They never reach the engine, so they can never
> affect the math.

> Coverage key (SKU → Bundle → Outcomes): Microsoft SKU coverage is keyed by a
> **Bundle**, not an ambiguous SKU shortcode. The hydrator resolves a scenario's
> `target_sku_reference` (and a current license's `sku_reference`) to a bundle and
> looks up that bundle's covered outcomes, so a target and its coverage always
> speak the same language (fixes "target names a SKU the coverage map doesn't").

## Interpretation — raw data read through the rules (6.0)

The engine's inputs above are built by one pure function, `interpret(raw) →
interpreted` (`tco_engine/interpret.py`, TARGET_SCHEMA §6), then adapted by
`to_engine`. The data layer only loads what people entered (`services/raw.py`)
plus two catalog facts the interpreter can't look up itself: which plan a typed
name resolves to, and the engagement's ratified coverage. Every rule below is
defined once, here, and every consumer reads its result (`GET …/interpreted`).

```
# Licence line (D23) — how it is read, first match wins:
read_state = out_of_scope   if line.out_of_scope                  (delivers nothing, in no number)
           | linked / unread if line.linked_bundle_id             (its plan's coverage; unread if none)
           | mapped          if a person ticked outcomes          (those outcomes)
           | named           if coverage exists for the exact typed name (legacy)
           | resolved        if the typed name resolves to a plan with coverage
           | unread          otherwise                           (cost counts; outcomes unknown)
effective_price = overridden_price  if price_override and overridden_price is set   (source "override")
                | list_price                                                         (source "list")
applies_to      = persona_ids, or EVERY persona when untagged (assumed = true, D12),
                  or NO persona when applies_to = OneOff (D31)
annual_cost     = quantity_assigned × effective_price
people          = Σ headcount(applies_to)
price_per_user  = effective_price                            per-user line   (D32)
                | annual_cost / people                       tenant-wide line (0 when people is 0)
extra_seats     = max(quantity_assigned − people, 0)          per-user line; else 0
one_off_seats   = quantity_assigned        if applies_to = OneOff                     (D31, 6.2b)
                | extra_seats              if seats_answer ≠ HeldByPersonas           (NULL = OneOff)
                | 0                        otherwise
one_off_annual  = one_off_seats × effective_price            # carried forward, in no share
share(line, p)  = price_per_user × headcount(p) for p in applies_to                  (D32)
                  (out-of-scope and one-off lines have no shares. Fewer seats than the
                  people is priced the same way: the shares then add up to more than
                  the line costs, by (people − quantity_assigned) × effective_price, and
                  Review says so (seats_mismatch). Extra seats answered HeldByPersonas
                  are in no share: they are the extra-seats line of 6.0a.)

# Tool
comparison      = OutOfScope            → not a tool at all here: in no figure (D33)
                | NoMicrosoftEquivalent → delivered_outcome_ids = ∅ for the engine, so no
                                          plan displaces it and it is no quick win; its
                                          shares count today and after (D33)
                | ByOutcome or NULL     → as below
annual_cost     = raw_cost × 12 if cost_period = Monthly, else raw_cost
tooling_pct     = the tool's own value, else the engagement default          (source)
effective_cost  = 6.5 below
people_held     = Σ headcount(applies_to)
seats           = covered_count_override if set (source "seats"),
                  else people_held (source "personas")
price_per_user  = effective_cost / seats          (6.3, money.cost_per_person; D32)
applies_to      = persona_ids, or every persona when untagged (assumed)
share(tool, p)  = price_per_user × headcount(p) for p in applies_to

# Scenario
covered         = coverage(resolved base plan, else the typed name) ∪ coverage(each add-on)
composed_list   = base list + Σ add-on list
net             = overridden_price if price_override and set (source "override")
                | composed_list × (1 − discount_pct)              (source "list")
complete        = has a target name and (an override or net > 0)
```

```
# Persona × outcome tables (TARGET_SCHEMA §6.3) — per persona p
delivered_today(o) = an in-scope line applying to p delivers o (by_microsoft)
                   or a tool applying to p delivers o            (by_tool)
                   or p's gap answer for o is CoveredOutsideInventory (by_outside)
needed(o)          = o ∈ p's declared requirements, or — with none declared —
                     delivered_today(o)                      (needed_source)
retired(tool, p)   = p has a plan and (the plan covers every outcome the tool
                     delivers [6.6, tco_engine/rules.covers_tool] or the operator
                     forced it); the tool applies to p [6.3a, rules.applies_to]
retired(line, p)   = 6.2b: p has an in-scope plan, the line applies to p and is read,
                     and it is p's base plan, or the plan covers every outcome it
                     delivers, or p's answer for it is Drop (D31)
quick_win(tool, p) = p's current Microsoft lines deliver every outcome the tool does
delivered_after(o) = with no plan: delivered_today(o); else the plan covers o, or
                     a tool p keeps delivers o, or o is covered outside the inventory
status(o)          = Pending          if p's plan is incomplete
                   | MovedToMicrosoft if today only by tools and the plan covers o
                   | Kept             if delivered today and after
                   | Gained           if new after and p's answer is NotDeliveredToday
                   | Unconfirmed      if new after and unanswered (never claimed, D21)
                   | Lost             if delivered today, not after
                   | Gap              if needed and delivered neither
outcomes_unknown(p) = an unread line applies to p (D23)
```

```
# Seat caps (D27) — per licensing limit L, over its member plans
current_seats(L)  = Σ assigned seats on in-scope lines whose typed name resolves to a member
usage(L, p)       = headcount(p)                 if p's in-scope plan (base or any add-on) is a member
                  | Σ over member lines applying to p of assigned × headcount(p) / Σ headcount(line's personas)
                                                 if p has no in-scope plan
unattributed(L)   = assigned seats on member lines whose personas have no headcount
                    + one_off_seats on member lines (D31: carried forward, so they
                      hold cap seats today and after)
future_seats(L)   = round(Σ usage + unattributed);  seats_left(L, p) = cap − round(Σ usage of others + unattributed)
seat_cap_exceeded(p) when p's in-scope plan is under a cap and headcount(p) > seats_left
                  (the tightest cap decides; kind no_seats | nested | split)

# Findings (TARGET_SCHEMA §6.4) — code, step, subject, facts; worded by Review
no_groups, headcount_vs_employees, licence_untagged, seats_vs_headcount,
unused_seats_unanswered, renewal_date_missing, license_out_of_scope, tool_incomplete,
group_without_plan, seat_cap_exceeded, license_unread (one per normalized name),
capability_changes_unknown, target_unmapped, capability_dropped, gap_unanswered.
(residual_unanswered and library_update_pending are added by Review: they need
the engine result and the shared library.)
```

Retirement here is the engine's displacement rule exactly: the parity test checks
every persona's retired tools against the engine's credited offsets. (TARGET_SCHEMA
definition 4 narrows it to the outcomes the persona *needs*; adopting that is a
number change, left for its own decision.)

The engine's `CurrentLicenseLine.unit_price_paid_annual` is the line's effective
price; its `ThirdPartyProduct.annual_cost` / `covered_count` / `tooling_pct` are the
interpreted values above (no longer the values stored on the tool row);
`target_unit_price_annual` is the scenario's `net`. The 6.5 and 6.3 formulas are one
function each (`tco_engine/money.py`), used by both the interpreter and the engine.
The "applies to" rule is likewise one function (`tco_engine/rules.py`: `applies_to`;
`headcount_shares` remains for the tenant-wide line and the service quote, the only
costs priced by spreading — D32), used by the interpreter,
the engine's per-scenario math and the headline timing.

## Price per user — the one costing rule (6.0a)

Agreed in `GUIDED_PLAN.md` G26 and `TARGET_SCHEMA.md` D32, which replace the
headcount split of G2, G4 and G5. Every tool and every Microsoft licence line has
**one price per user**, read straight from what was entered, and a persona costs
that price × its headcount, today and in the future state. Nothing is spread, so
a seat count that doesn't match the people never moves a persona's number.

```
seats           = covered_count_override, else people_held      (G6: no count = its personas)
price_per_user  = effective_cost / seats                        (6.5, 6.3)
share(tool, p)  = price_per_user × headcount(p)  for p in applies_to (every persona when untagged)

extra_seats     = max(seats − people_held, 0)
extra_annual    = extra_seats × price_per_user                  # in no persona's share
extra_retired   = extra_seats_answer = ExtraSeats
                  and every persona in applies_to has an in-scope scenario that retires the tool
                                                                # NULL = PeopleWhoStay: kept
short_seats     = max(people_held − seats, 0)                   # no line of its own
```

- **Seats beyond the people** are the *extra-seats line*: priced at the same price
  per user, outside every persona. Answered `ExtraSeats`, they are retired with the
  tool once every persona that holds it moves off it (a saving of its own, the
  `extra_seats` item of 6.8 and 6.11); otherwise, or unanswered, they stay at
  today's cost. The answer never changes the price per user.
- **Fewer seats than the people** has no line of its own: each persona is priced at
  the price per user, so the shares add up to `short_seats × price_per_user` more
  than the tool costs, today and in what a move retires. Review says so with that
  amount (`tool_seats_short`); the fix is the seat count or who holds it, in the GUI.
- A Microsoft licence line reads the same way (Interpretation, 6.0): its price per
  user is its price per seat, its extra seats are the D31 one-off part unless
  answered `HeldByPersonas` (then they are its extra-seats line, retired once every
  persona the line applies to retires it), and fewer seats than the people is priced
  per user and flagged (`seats_mismatch`).

`Σ shares + extra_annual = effective_cost + short_seats × price_per_user`: the cost is
never lost, and any difference from the invoice is a seat-count mismatch Review
names. The engine's `covered_count` is `seats`. `extra_seats_unanswered` is raised
when extra_seats > 0, the answer is NULL and at least one in-scope scenario retires
the tool for a persona.

**The persona baseline (G3).** For every persona, with or without a scenario:

```
microsoft_annual = Σ share(line, p) over in-scope licence lines
tools_annual     = Σ share(tool, p)
total_annual     = microsoft_annual + tools_annual
per_user_monthly = total_annual / headcount(p) / 12      (0 when headcount is 0)
```

The baseline needs no future state. A scenario's current spend (6.2) is unchanged:
a tool the persona keeps would appear on both sides of a baseline comparison and
cancel, so `target − (microsoft + displaced tools)` equals
`(target + kept tools) − baseline`.

## Practice services in the future state (6.2a)

GUIDED_PLAN G13–G15. A persona's future state can include the practice's own
services (`scenario_services`). The interpreter adds each service's outcomes to the
scenario's covered outcomes (so they count in the displacement test, 6.6) and keeps
what the Microsoft plan alone delivers as `microsoft_outcome_ids`. The engine takes
the services' price per user per year as `services_unit_price_annual`:

```
target_services  = headcount × services_unit_price_annual
target_spend     = headcount × target_unit_price_annual + target_services
target_microsoft = Σ in-scope (target_spend − target_services)        # services never count as Microsoft
net_tco_delta    = target_microsoft + target_services − existing_microsoft − existing_third_party
msft_uplift      = target_microsoft − existing_microsoft                # ECIF excludes services
```

**A service's quote (G13a).** When the practice delivering a service quoted this
customer (`service_quotes`: a cost for a number of users), its price per user per
year is the quote spread over the people who get it, by the same splitting rule as
a tool (6.0a):

```
people(service)     = Σ headcount of personas whose in-scope scenario includes it
quote_rate(service) = annual(quote) / people(service)        # 0 when people = 0
```

`services_unit_price_annual` uses `quote_rate` for a quoted service and the locked
Settings price otherwise, so the groups together carry exactly the quote. The
quote's users covered is only compared with `people` (a Review finding).

**Sections (a result view, `views.sections`).** A retired tool's credit belongs to
Microsoft when the Microsoft plan alone delivers everything the tool does, else to
the kind of service that delivers what Microsoft doesn't. When a managed tool is
retired by a managed-security service, the managed share of its price
(`annual × (1 − tooling_pct)` per person covered, never counted in 6.5) is credited
to that section too. Without that share the sections add up to `net_tco_delta`.

## Microsoft licensing like for like (6.2b, D31)

TARGET_SCHEMA D31, §5.6, §5.7, §6.3 definitions 7 to 9. A move replaces a persona's
Microsoft licensing only as far as the future plan replaces what it delivers, the
same test a third-party tool passes (6.6). What no persona holds, and what a move
keeps, is carried forward: the same amount on both sides, in no delta.

```
# Per in-scope scenario s of persona p, for each in-scope line L that applies to p:
base(L)        = L is read and linked to a base bundle (the persona's full plan)
covered(s)     = the covered set a tool is tested against (base ∪ add-ons ∪ services)
retires(s, L)  = L is read (D23) and (base(L)
                                     or covers_tool(outcomes(L), covered(s))
                                     or answer(s, L) = Drop)       # NULL = Keep
kept(s, L)     = not retires(s, L)        # carried forward: p's share on both sides

# Outcomes p's base plan delivers that the plan doesn't, each answered or not:
dropped(s)     = ∪ over L with base(L) and retires(s, L) of outcomes(L) − covered(s)
keep(s)        = {o ∈ dropped(s) : capability_answer(s, o) ≠ NotNeeded}  # NULL = Keep
restore(s)     = the cheapest set of priced add-ons eligible for s's base that covers
                 keep(s) and that s does not already hold        (the recommender's
                 gap-closing composition, D28, over keep(s); none needed when empty)
incomplete(s) |= keep(s) is not empty and no such set exists    (capability_unrestorable)

restore_unit_price_annual(s) = Σ list price of restore(s) × (1 − discount_pct)
                               (a price override covers the target a person chose, not
                               the restore, so the restore is priced on top of it)
```

`restore(s)` is derived on every read and never written to `scenario_addons`; the
readout names each restoring add-on and the outcome it keeps. A recommended plan
(D28) covers what the persona has today, so for it `dropped(s)` is empty and every
non-base line it covers retires: its numbers don't change.

## Derived per-product cost (6.5 managed split)

```
effective_annual_cost = is_managed ? annual_cost * tooling_pct : annual_cost
per_unit_annual_cost  = covered_count > 0 ? effective_annual_cost / covered_count : 0
```

`tooling_pct` defaults to 0.30 and applies only when `is_managed`.

**The managed share counts today (GUIDED_PLAN G14).** The interpreter reads a
managed tool as two lines, so today's cost is what the customer pays: the tool
itself at `annual × tooling_pct` (above), and `<tool> (managed service)` at
`annual × (1 − tooling_pct)`, held by the same personas with the same seats. The
managed line delivers only the "24x7 managed detection & response" outcome, and only
when the tool delivers it; the tool's own line keeps its other outcomes. Microsoft
never delivers that outcome, so Microsoft can retire only the software share, and
only a managed-security practice service retires the managed line (6.2a). A managed
line that delivers nothing is never retired. With `tooling_pct = 1` there is no
managed line.

## Displacement test (6.6)

A scenario displaces a product **iff** the product delivers at least one outcome
**and** every outcome the product delivers is in the scenario's target covered
set:

```
displaces(scenario, product) =
    product.delivered_outcome_ids is non-empty
    AND product.delivered_outcome_ids ⊆ scenario.target_covered_outcome_ids
```

A product that delivers an outcome the SKU does not cover is **not** displaced by
that scenario.

### Persona-scoped displacement (6.3a)

A move can only retire a tool for a persona that actually **holds** it. A product
carries the personas it is used by (the `ThirdPartyPersona` tags); displacement is
gated on that membership, so credit never leaks to a persona whose target merely
covers the outcomes:

```
applies(product, persona) =
    product.persona_ids is empty            # untagged → org-wide (applies to all)
    OR persona ∈ product.persona_ids        # tagged → only those personas hold it

# both gates, or no displacement / no offset credit:
displaces_for(scenario, product) =
    applies(product, persona(scenario)) AND displaces(scenario, product)
```

An **untagged** product (no persona tags) is org-wide, which preserves the
headcount spread across all displacing scenarios. A **tagged** product is
displaced only by its tagged personas' in-scope moves — so a tool tagged to a
persona who does not move stays `Unchanged` with its full carrying cost, never
credited as reduced by an unrelated persona's move.

## Per-product disposition (6.4), in-scope set only

```
displacing = in-scope scenarios s where displaces_for(s, product)   # persona-scoped (6.3a)
displaced_users = Σ headcount(persona(s)) for s in displacing
people_held     = Σ headcount over the personas the product applies to
extra_seats     = max(covered_count − people_held, 0)
residual_count  = (people_held − displaced_users)               # priced per user (D32)
                + (0 if extra_retired (6.0a) else extra_seats)   # extra seats go only with every holder

# Like for like (GUIDED_PLAN G7): no operator override. Seats beyond the personas
# are answered once as the tool's extra_seats_answer (6.0a); the answer decides only
# whether they go, never the price per user (D32).
if displaced_users == 0:
    disposition = Unchanged;        residual_cost = residual_count * per_unit  # carrying cost — the customer keeps paying it
elif residual_count == 0:
    disposition = FullyEliminated;  residual_cost = 0
else:
    disposition = PartiallyReduced
    residual_cost = residual_count * per_unit_annual_cost
```

### Who the covered population is (6.4a)

Each disposition also reports, persona by persona, where the product's covered
population sits, so the residual can be traced to the people it comes from. It is
explanatory only and feeds no money:

```
for each persona p where applies(product, p):
    status(p) = Replaced    if p has a scenario in `displacing`
              = PlanGap     elif p has an in-scope scenario s
                            (missing_outcome_ids = product.delivered_outcome_ids
                                                   − s.target_covered_outcome_ids)
              = OutOfScope  elif p has a scenario (none in scope)
              = NoPlan      otherwise
    population += (p, headcount(p), status(p))

unassigned_count = covered_count − Σ headcount over population   # may be negative

# The same, summed, for the keep-or-retire question (shown, never re-derived):
uncovered_count         = max(covered_count − displaced_users, 0)
uncovered_annual        = money(uncovered_count × per_unit_annual_cost)
remaining_persona_count = Σ headcount over non-Replaced population
replaced_count          = Σ headcount over Replaced population
held_count              = covered_count − unassigned_count
over_licensed_only      = remaining_persona_count = 0 and unassigned_count > 0
                          and uncovered_count > 0
```

Because carve-outs take their seats out of the parent, persona headcounts are
disjoint, so `Σ headcount over non-Replaced population + unassigned_count =
covered_count − displaced_users`. When the product has at least as many seats as its
people and its extra seats stay, that is exactly `residual_count`; with fewer seats
(negative `unassigned_count`) the residual is the non-Replaced headcount, each
priced per user (D32), and `uncovered_count` equals `residual_count`. A negative
`unassigned_count` means the product counts fewer users than the personas holding
it.

## Per-persona scenario math (6.2 / 6.3)

```
# A current license line applies to one or more personas (its `persona_ids`), or to
# every persona when untagged (ORG-WIDE, TARGET_SCHEMA D12 — the same reading the
# quick-win coverage (6.10), the seat cap (6.13), the recommender and Review use).
# This persona's share is the line's price per user × its headcount (6.0, D32): a
# shared line is never double-counted, and seats that don't match the people never
# move it. A persona with a scenario carries its share as current spend and retires
# it when its move retires the line (6.2b); a persona without one keeps its share
# (it isn't moving), so that share is in no scenario and in no delta.
current_microsoft = Σ over lines that apply to this persona
                      AND retires(scenario, line) (6.2b, D31) of
      line.price_per_user * persona.headcount                     (Interpretation, 6.0)
# A line the move keeps (6.2b) is carried forward: its share is on both sides and
# cancels, so it is in neither current_microsoft nor target_spend, exactly like a
# tool the persona keeps. One-off parts are in no persona's share at all.
# effective price = the line's explicit price override when set
# (price_override + overridden_price_annual), else the catalog list baseline
# (unit_price_paid_annual). An override is a negotiated rate on the SAME SKU, so it
# lowers current spend without changing coverage.

# Linear-by-user offset (6.3a, D32): for each product this scenario displaces,
# credit headcount * per_unit_annual_cost — the persona's share, exactly what its
# baseline carries. There is no cap at the product's seats: a product with fewer
# seats than the people who hold it credits each persona at its price per user
# (the difference is Review's tool_seats_short). The extra-seats line (6.0a) is in
# no scenario's offset.
#
# Each credit also splits into redundant_today_annual — the quick-win portion,
# min(displaced_today from 6.10, total allocated units) allocated pro-rata —
# and move_unlocked_annual (the remainder), so readouts can label "free
# today" vs "unlocked by the move" without double-counting (see 6.8a).
offset = Σ (persona.headcount * product.per_unit_annual_cost)
           over products where displaces(scenario, product)

current_spend_annual = current_microsoft + offset
# Composed target (base bundle + add-ons): the hydrator unions the covered
# outcomes across the base + add-on bundles, sums their list prices, and applies
# the scenario discount to yield the net target_unit_price_annual the engine uses:
#   net = (base_list + Σ addon_list) * (1 - target_discount_pct)
# An explicit price override (price_override + overridden_price_annual) SUPERSEDES
# this: net = overridden_price_annual — a negotiated net rate on the same composed
# target (the discount is ignored while the override is on).
# target_covered_outcome_ids is the union across base + add-ons.
# There is NO target substitution in the data layer: what the engine costs for a
# scenario is the target on that scenario, which is the target the operator sees on
# the row. A persona only PART of which should move to a different plan is carved
# into a child persona with its own scenario (Persona.parent_persona_id,
# DATA_MODEL 4.2b) — the seats move, the child inherits the parent's licences, tools
# and requirements, and this math is unchanged because a carve-out is just another
# persona. (This replaced an automatic Business Premium swap that substituted the
# effective target for whole personas under the 300-seat Business cap; because a
# persona is the licensing unit, any persona over 300 could never move, so on a real
# engagement the feature was inert.)
target_spend_annual  = persona.headcount * (scenario.target_unit_price_annual
                                            + restore_unit_price_annual)   # 6.2b
delta_annual         = target_spend_annual - current_spend_annual   # +cost / -saving
```

Cost-change convention (`delta = new − old`): a **positive** delta means the move
costs MORE (a cost increase); a **negative** delta means it costs LESS (a
hard-dollar saving). Saving money is the good outcome, so readouts show negative
deltas in green and positive deltas neutrally — spending more is shown honestly,
not as an error. The M365 uplift can exceed the third-party cost it offsets, which
is a legitimate positive (cost-increase) delta.

> Recommend-a-path (best-bundle optimizer): the optimizer (`tco_engine/optimizer.py`)
> evaluates *composed* candidates, not raw SKUs. The hydrator builds one candidate
> per staple base bundle by adding the **cheapest add-ons that close that base's
> capability gaps** (required outcomes the base does not cover), where an add-on is
> applicable when it is **eligible for the base** — à-la-carte add-ons (no eligibility
> rows) apply to any base; otherwise the base must be in the add-on's eligibility set
> (`AddonEligibility`, e.g. E5 Security → E3). The candidate's
> covered set is the union (base ∪ chosen add-ons) and its price is the sum, so a
> recommendation reads as "E3 + E5 Security" rather than a single line. The
> displacement test and linear-by-user offset are unchanged and applied to the
> composed covered set — **including the engine's limits on that offset**: credit
> goes only to tools this persona HOLDS (`persona_ids`, §6.3a) and only for the
> people it prices (`headcount × per_unit`, the persona's share, D32). A
> recommendation is a promise about what the engine will compute once the operator
> applies it, so any credit the engine would not repeat is a number that evaporates
> on contact. (The service sweep once caught the optimizer crediting more than the
> engine then did — $181,120 advertised, $91,120 applied — when the engine capped the
> credit at the tool's seats and the optimizer didn't. Under D32 neither caps it, so
> they agree.) The **required** set (what a candidate must cover or show a
> gap) is the union of the outcomes the persona's current Microsoft licenses deliver
> and the persona's declared required capabilities (`PersonaRequirement`, the
> Personas tab) — so a needed capability with no current license still forces a gap.
> A third-party tool's outcomes are kept the cheapest way (TARGET_SCHEMA D28): by the
> tool, which stays and keeps costing, or by Microsoft when the candidate covers
> everything the tool delivers. After the gap-closing add-ons, each base takes the
> set of further priced add-ons whose tool credit (the same credit as above)
> most exceeds `headcount × their price`, or none when nothing pays; each add-on
> reports what it closes or retires, and each candidate the tools it keeps. Only
> **priced** add-ons are composed, and only onto a priced base: an unpriced one would
> join at $0 and quote a plan no one can buy.
>
> Carve-out family (TARGET_SCHEMA D29): a persona with carve-outs and those carve-outs
> decide each tool together. Over every set *R* of the family's tools that some priced
> plan could cover, each member takes its cheapest priced, gap-free, not-cap-limited
> plan that retires exactly the tools of *R* it holds (base + cheapest add-ons covering
> its required gaps and every outcome of *R*); the *R* with the lowest family net cost
> (Σ headcount × price − capped credit of the retired tools) wins, ties to the larger
> *R*. That plan is the member's recommendation (`family_choice`); its D28 plan is kept
> and tagged `cheaper_alone` (with `alone_saves_annual`) when cheaper. No *R* that works
> for every member → each falls back to D28 (`family.fallback`). The seat-cap split's
> other side takes *R* = the tools the capped side's chosen plan retires.
>
> Seat cap (TARGET_SCHEMA D27): candidates in a seat-capped bundle family (a
> `LicenseLimit` of type `max_total_seats`, e.g. Microsoft 365 Business ≤ 300 seats per
> tenant) carry the seats left for that family, measured in the **future state** by the
> data layer (`services/limits.seat_cap_context`), excluding the persona analysed:
>
> ```
> consumed = Σ over other personas with an in-scope scenario touching the family: headcount
>          + Σ over current member lines: assigned × (headcount of the personas it applies
>            to that have no in-scope scenario, excluding this one) / (headcount of all the
>            personas it applies to)          # untagged lines apply to every persona
> seats_left = max(0, cap − consumed)
> ```
>
> A persona that moves never counts its current lines: the move replaces them.
>
> - `seats_left = 0` → the candidate is `cap_limited`: shown, never recommended; the
>   recommendation falls to the next-best plan.
> - `0 < seats_left < headcount` → the candidate stays eligible and carries
>   `over_cap_by = headcount − seats_left`. The caller offers a split
>   (`services/seat_cap.split_offer`): `seats_left` on the capped plan, the rest on the
>   best plan the optimizer finds for that remainder with every capped candidate removed;
>   the larger side is the parent. Nothing is split until a person confirms it.
>
> There is no setting: the pure optimizer stays cap-agnostic unless the caller supplies
> seats left, so the language-neutral math is unchanged.

## Rollup (6.8) with integrity rules (6.9)

```
extra_seats_retired_annual = Σ extra_annual over tools with extra_retired (6.0a)
                           + Σ extra_seats × effective_price over licence lines whose
                             extra seats are answered HeldByPersonas and which every
                             persona they apply to retires          (D32)
net_tco_delta_annual = Σ delta_annual over IN-SCOPE scenarios − extra_seats_retired_annual
fully_eliminated_tools = products with disposition == FullyEliminated

# Rule 1 — renewal-elimination gating: a renewal cycle is eliminated ONLY when
# its product is FullyEliminated. Any residual users → the product still renews.
eliminated_renewal_cycles = renewal entries of FullyEliminated products only

residual_third_party_cost_annual = Σ residual_cost over PartiallyReduced AND
                                   Unchanged products   # what the customer keeps paying

population_check = {
    in_scope_persona_headcount: Σ headcount of in-scope scenarios' personas,
    third_party_covered_population: Σ covered_count over all products
}

# Spend bridge — the components that build to net_tco_delta_annual over the
# IN-SCOPE set, so a readout can show existing spend (Microsoft + third-party)
# → target Microsoft → net delta. These are the same per-scenario numbers the
# net delta already sums, regrouped; the identity below holds by construction.
existing_microsoft_annual   = Σ current_microsoft_annual   over in-scope scenarios
existing_third_party_annual = Σ current_third_party_offset over in-scope scenarios
target_microsoft_annual     = Σ target_spend_annual        over in-scope scenarios

# Expected total Microsoft spend (D31): the whole Microsoft bill, before and after.
# Carried-forward amounts (one-off parts, kept lines, personas that don't move) are
# on both sides, so the difference is exactly the Microsoft part of the net change.
expected_microsoft_today_annual = Σ annual_cost over in-scope lines
one_off_microsoft_annual        = Σ one_off_annual over in-scope lines
expected_microsoft_after_annual = expected_microsoft_today_annual
                                  − existing_microsoft_annual + target_microsoft_annual

net_tco_delta_annual = target_microsoft_annual
                     - existing_microsoft_annual
                     - existing_third_party_annual
                     - extra_seats_retired_annual    # its own bridge row, in no persona (D32)

# Per-product freed-up savings: the in-scope offsets aggregated by product, so a
# readout can name each displaced tool and the dollars it frees ("we retired
# SentinelOne, saving $X"). Sums to existing_third_party_annual. A product with
# covered_count 0 has per-unit cost 0, so its credited_annual is 0 even when it
# is displaced/eliminated — the freed dollars are 0 until a covered population
# is entered.
freed_third_party = [ {product,
                       credited_annual        = Σ its in-scope offsets (6.3a),
                       redundant_today_annual = the quick-win portion (6.3a),
                       move_unlocked_annual   = credited − redundant_today} ]

# 6.8a Headline decomposition — "retire today" vs "the moves", never
# double-counting a dollar:
freed_redundant_today_annual  = Σ redundant_today_annual over freed_third_party
move_incremental_delta_annual = Σ delta_annual over IN-SCOPE scenarios
                                + freed_redundant_today_annual
# (per scenario: move_incremental_delta_annual = delta_annual + Σ its offsets'
#  redundant_today_annual). The identity holds by construction:
#  net = move_incremental − freed_redundant_today − extra_seats_retired_annual.

# 6.8b ECIF projected funding — the net uplift in annual Microsoft spend and the
# ONE-TIME fund Microsoft may co-invest (ECIF) against it. Uplift is the pure
# Microsoft increase (target − existing Microsoft), EXCLUDING the third-party
# offset: ECIF tracks incremental Microsoft revenue, not net customer TCO. The
# uplift is ANNUAL; the funding is a ONE-TIME amount (no per-year component), sized
# at ~1/N of the annual uplift per standard Microsoft investment ROI (N:1 ratios).
# It funds pre-sales (assessment, discovery, design) and post-sales (implementation,
# migration) acceleration. A non-positive uplift, or a non-positive ratio, yields
# zero funding. (The funding fields drop the `_annual` suffix — they are not annual.)
msft_uplift_annual  = target_microsoft_annual − existing_microsoft_annual
fundable            = max(msft_uplift_annual, 0)
ecif_funding_low    = fundable / ecif_roi_conservative   # e.g. 10:1 → 1/10 (less), one-time
ecif_funding_high   = fundable / ecif_roi_generous       # e.g.  5:1 → 1/5  (more), one-time
# ecif_roi_conservative / ecif_roi_generous are engagement policy inputs (default
# 10 and 5). Surfaced as an advisory co-investment note under the readout's next
# steps only when the engagement is flagged a managed Microsoft account (a
# presentation gate; the math is unconditional). Advisory — actual ECIF is scoped
# with the Microsoft account team.
```

> Rule 2 (retired, GUIDED_PLAN G7) — there is no override. A saving is claimed
> only where a persona's plan delivers every outcome a tool delivers. Seats beyond
> the personas are answered once per tool (`extra_seats_answer`, 6.0a); unanswered
> they stay, and Review asks (`extra_seats_unanswered`).

## Quick wins — duplicates the current licensing already covers (6.10)

Scenario-independent. A tool is redundant TODAY only where the **same persona**
both USES the tool and already HOLDS a current license covering all its outcomes
(persona-scoped, §6.3a). Crediting a tool because a *different* persona holds
covering licensing would assert savings the customer can't realize — retiring it
would strand the personas who actually use it.

**A line covers people the way it is priced (D32).** Who a covering line covers
depends on whether anyone said who holds it, not on its seat count:

- **Tagged to personas** (`PerUser`) — the personas hold it, so it covers everyone in
  them, exactly as their cost is price per user × headcount (6.0a, GUIDED_PLAN G20).
  Seats above or below the headcount never move the number; Review names the
  mismatch (`seats_vs_headcount`), and a persona only part of which holds the licence
  is split. A tagged line with no seats at all covers nobody.
- **Untagged** (`PerUser`) — nobody said who holds the seats, so they are **finite**:
  one pool of exactly `quantity_assigned`, which the tool's personas draw from once.
  (46 untagged Microsoft 365 E3 seats cannot make 3,150 people redundant for a
  third-party MFA tool.) Its cost is still priced for every persona (D32); its
  coverage is not assumed, because that would assert a saving nobody confirmed.
- **`TenantWide`** — a tenant-level entitlement covering the whole population it
  applies to (its tagged personas, or everyone when untagged), whatever the seat
  count on the line.

Nobody is counted twice: each person is covered once, by the first line that
reaches them.

```
covering_lines(product) = current lines L whose covered_outcome_ids ⊇ product.delivered_outcome_ids
population(product)     = product.persona_ids, or every persona when untagged (org-wide)
applies(L, product)     = L.persona_ids ∩ population, or population when L is untagged

for product with delivered_outcome_ids ≠ ∅ and covering_lines non-empty:
    unmet(P) = P.headcount for each P in population(product)

    # 1. Lines that cover whole personas: tenant-wide first, then tagged per-user
    #    lines with quantity_assigned > 0, fewest personas first.
    for L in those covering_lines:
        unmet(P) = 0 for each P in applies(L, product)

    # 2. Untagged per-user lines: finite pools, for the people nothing else covers.
    for L in covering_lines where L is PerUser and untagged:
        seats = max(L.quantity_assigned, 0)
        for P in sorted(population(product)):
            take   = min(seats, unmet(P));  unmet(P) −= take;  seats −= take

    displaced_today = Σ (P.headcount − unmet(P)) over P in population(product)
                      # no cap at the tool's seats: each person is priced per user (D32)
    credited_annual = displaced_today * product.per_unit_annual_cost   # effective basis
    residual_today  = max(covered_count - displaced_today, 0)
quick_win_savings_annual = Σ credited_annual over quick-win products (credited > 0)
```

Each quick win also reports the allocation behind `displaced_today` as
`covered_by`: one `(persona, licence sku_reference, seats)` entry per seat grant
above — a tenant-wide or tagged line granting a persona's remaining unmet headcount,
an untagged pool granting its `take`. It is explanatory only (it feeds no money) and
answers "which personas already have this, through which licence". Its seats sum
to `Σ (P.headcount − unmet(P))`, i.e. to `displaced_today`.

Whole-persona lines go first, so the untagged pools are left for personas that have
nothing of their own; sorting makes the result independent of input order.

Worked example: a $60-per-user tool that everyone uses, and a licence that covers it.

| Licence line | Seats | People | Covered today | Saved today |
| --- | ---: | ---: | ---: | ---: |
| tagged to one persona | 800 | 1,000 | 1,000 | $60,000 |
| tagged to one persona | 1,000 or 1,200 | 1,000 | 1,000 | $60,000 |
| tagged to two personas | 1,200 | 1,500 | 1,500 | $90,000 |
| untagged | 800 | 1,000 | 800 | $48,000 |
| untagged | 1,000 or 1,200 | 1,000 | 1,000 | $60,000 |
| tenant-wide | any | 1,000 | 1,000 | $60,000 |
| untagged | 46 | 3,150 | 46 | $2,760 |

> There is one path for tagged and untagged tools alike. An untagged (org-wide)
> tool is scored against every persona, exactly as if tagged to all of them —
> never against the raw seat count of covering lines, which would credit a
> persona that holds nothing because a different line has spare seats.

> The finite pool governs **seat counts**, not which personas can see a
> capability. The capability views (persona coverage gaps) and
> §6.2's org-wide cost pool still treat an untagged
> line as org-wide — those guards are deliberately conservative: over-counting
> there withholds a move, while over-counting seats here would assert savings the
> customer cannot realize.

Quick wins are surfaced as their own readout section and as the "save today"
headline. In the spend bridge, each freed third-party product is tagged
`already_covered` (it's a quick win) so the "existing third-party freed up" line
splits into *already covered by current licensing* vs *additionally freed by the
move* — the two sum to the same total, so the bridge still builds to the net delta.

> Presentation note (no engine math): the readout surfaces render the bridge
> **per persona** — one column per in-scope scenario plus a Total — by regrouping
> the same per-scenario values the rollup already sums (`target_spend_annual`,
> `current_microsoft_annual`, the per-product `offsets`, `delta_annual`). The
> bridge identity therefore holds per column as well as in total; the engine
> emits no separate per-persona bridge structure, so there is nothing to keep
> in sync. The readout **headline** is no longer a presentation multiplication:
> it is the timed headline of §6.11, computed once here. Every other engine
> quantity remains annualized.

## The headline: the run rate, then the ramp (6.11)

One headline, made of three sub-lines. It **leads with the full run rate over the
horizon** (`run_rate_horizon_amount`, "over 36 months at full run rate"), with the
**run rate** beside it: what the customer saves (or invests) each year once every
contract has renewed. Then the
**ramp**: each amount timed by the contract that unlocks it and summed over the
modelling horizon, year by year. Amounts here are **savings-positive** (a positive
amount is money saved, a negative one money added) — the opposite sign of `delta`,
because this is the number a customer reads.

```
H = horizon_years × 12                      # months in the headline
month 0 = workshop_date

start(d):                                   # the month an amount timed by date d starts
    if d is missing or workshop_date is missing:  return 0, no date
                                            # month-to-month with no lock-in: day one
    while d < workshop_date:  d = d + 12 months     # a past renewal: next anniversary
    return the smallest whole m with workshop_date + m months ≥ d
           (month arithmetic clamps the day to the month's length)

item(annual, s):  months = max(0, H − s);  amount = round_cents(annual × months / 12)
                                            # round_cents: half a cent rounds away from zero

# 1. Duplicate spend today — each quick win (6.10), from the tool's renewal.
for q in quick_wins:
    item(q.credited_annual, start(tool(q).renewal_date))

# 2. Consolidation — each IN-SCOPE scenario r (its move value, 6.8a, split by when
#    each part can happen).
for r in in-scope scenarios:
    for o in r.offsets:                                     # the move's own tool credit
        item(o.move_unlocked_annual, start(tool(o).renewal_date))
    ms_change = r.target_spend_annual − r.current_microsoft_annual
    if ms_change > 0:    # an INCREASE: Microsoft lets a customer add or upgrade mid-term,
                         # so it starts when there is something only the move can
                         # retire — the first tool whose credit the move itself
                         # unlocks (a quick win retires without it) — else on day one
        item(−ms_change, min(start(tool(o).renewal_date)
                             for o in r.offsets if o.move_unlocked_annual > 0) or 0)
    if ms_change < 0:    # a REDUCTION waits for every line it touches to renew
        lines = the licence lines r's move retires (6.2b): one it keeps, or a
                one-off part, changes nothing and waits for nothing
        item(−ms_change, max(start(L.renewal_date or microsoft_renewal_date) for L in lines))

# 2b. Extra seats retired (6.0a, D32) — in the consolidation sub-line, in no
#     scenario: each tool's or licence line's extra-seats amount, from its renewal.
for x in extra seats retired:
    item(x.annual, start(x.renewal_date))     # a licence line: or microsoft_renewal_date

# 3. Over-licensing — unused seats the customer confirmed are not needed.
for L in current lines with unused = quantity_purchased − quantity_assigned > 0:
    list L (unused, unused × unit_price_paid_annual, its answer)   # shown either way
    if L.unused_seats_answer = NotNeeded:
        item(unused × L.unit_price_paid_annual, start(L.renewal_date or microsoft_renewal_date))
    # Intended (kept on purpose) and unanswered seats are never counted.

# The headline: the run rate.
run_rate_annual = Σ item annual amounts      # each year once everything has renewed
duplicate_spend_annual, consolidation_annual, overlicensing_annual = Σ item annual amounts per sub-line
direction = saved | added | none by the sign of run_rate_annual

# The headline figure: the run rate over the whole horizon.
run_rate_horizon_amount = round_cents(run_rate_annual × H / 12)

# Each saving sub-line's share of the savings, in whole percents.
pool = Σ sub-line annual amounts that are > 0       # never the net
share[s] = for each sub-line s with annual > 0: floor(100 × annual[s] / pool),
           then +1 to the largest remainders (ties: duplicate spend, consolidation,
           over-licensing order) until the shares sum to 100
           # a cost or zero sub-line has no share; no savings → no shares

# The ramp: the same items over the horizon.
duplicate_spend_amount, consolidation_amount, overlicensing_amount = Σ item amounts per sub-line
headline_amount = their sum
through(i, m) = round_cents(i.annual × min(max(m − i.start, 0), i.months) / 12)
for y in 1 … horizon_years:                  # each modelled year
    year[y] = Σ over items (through(i, 12y) − through(i, 12(y − 1)));  cumulative[y] = Σ year[1..y]
full_run_rate_month = max(i.start over items), or none when there are no items
```

**The ramp reconciles.** Each item's years add up to its own rounded amount
(`through(i, H) = i.amount`), so the years add up to `headline_amount` and the last
cumulative equals it. Every year that begins at or after `full_run_rate_month`
equals `run_rate_annual` exactly: a whole year adds a whole-cent amount of the same
sign, which never changes how half a cent rounds. When `full_run_rate_month` is at
or beyond the horizon, the full run rate is reached after the modelled years.

**Two horizon figures, never confused.** `run_rate_horizon_amount` is the run rate's
value over the horizon once at full rate — the headline. `headline_amount` is what
the timing actually lands inside the horizon — shown with the ramp. A tool that
renews in month 30 counts 12 months in the first and 6 in the second; with every
amount starting at month 0 the two are equal.

**Run-rate identity.** With no unused-seat answers, the run rate is today's untimed
total opportunity: `run_rate_annual = quick_win_savings_annual −
move_incremental_delta_annual + extra_seats_retired_annual`. With every date at the workshop, or no dates at all
(month-to-month), every item starts at month 0 and
`headline_amount = run_rate_annual × horizon_years`. Duplicate spend is exactly
the quick wins, consolidation exactly the moves' own value (6.8a), so timing never
counts a dollar in two sub-lines; it only decides from which month each dollar
counts.

Every item is returned (sub-line, kind, label, annual amount, start month, the
date it was timed by, whether no date was given, months counted, amount), so a
readout can show exactly how the headline was built and which amounts count from
day one for want of a date. An item that starts after the horizon is listed with
`months = 0`.

**Out-of-scope licence lines** (TARGET_SCHEMA D23) are not inputs to the engine:
the hydrator leaves them out, so they are in no number: not current spend, not
retired by a move, delivering nothing, and not over-licensing.

## Recompute is total, not incremental (6.7)

Toggling a scenario in/out of scope recomputes **all** dispositions from scratch.
A product can flip FullyEliminated → PartiallyReduced when a persona is removed.

## Worked example (Okta: price per user, D32)

Okta costs $50,000 a year. 450 Knowledge Workers hold it and their move displaces it.

**500 seats.** Price per user = `$50,000 / 500 = $100`. The persona's share, today
and in its offset, is `450 × $100 = $45,000` ($8.33 per user per month). The other
50 seats are the extra-seats line, `50 × $100 = $5,000`:

- unanswered, or `PeopleWhoStay`: they stay. `residual_count = 50`, disposition
  `PartiallyReduced`, `residual_cost = $5,000`; the renewal is **not** eliminated.
- `ExtraSeats`: they go with the tool. Disposition `FullyEliminated`, and
  `extra_seats_retired_annual = $5,000` is its own bridge row and headline item. The
  persona's offset is still $45,000: the answer never changes the price per user.

**400 seats.** Price per user = `$50,000 / 400 = $125`. The persona's share is
`450 × $125 = $56,250`, today and in its offset, which is $6,250 more than the
invoice; Review's `tool_seats_short` names the 50 people and the $6,250.

These cases are covered by the unit tests in `backend/tests/test_engine.py`.

## Invariants — how the math is verified (not by examples)

Worked examples check the cases someone thought of. The failure mode they miss
is structural: an over-credit that only appears when a particular tagging shape
meets a particular seat count. `backend/tests/sweep.py` enumerates that space —
1 to 3 personas; licence lines tagged to **any** subset (including none =
org-wide), at seat counts below / at / above the population they apply to,
per-user or tenant-wide, covering or not; tools tagged to any subset, at covered
counts below / at / above their population, managed or not; and each persona's
scenario absent / in-scope displacing / in-scope non-displacing / out-of-scope.
Every case has a workshop date, and the renewal dates of the tool, the licence lines
and the agreement are cycled across cases (none, at the workshop, mid-horizon, past,
beyond the horizon) so the timing and the ramp see every shape. Then it asserts the
properties below on every result. ~1.27M engagements:

    cd backend && python -m tests.sweep            # the full space (~10 min)
    cd backend && python -m tests.sweep --level ci # the slice every test run does

| Invariant | Claim |
| --- | --- |
| `bridge` | `net = target_MS − existing_MS − existing_3P − extra_seats_retired` (§6.8) |
| `headline-decomposition` | `net = move value − free-today − extra seats retired` (§6.8a) |
| `delta-sum` | the in-scope scenario deltas, less the extra seats retired, sum to the net |
| `price-per-user` *(D32)* | every persona's share of a tool or licence line is its price per user × headcount; no answer changes a price per user |
| `extra-seats-separate` *(D32)* | the extra seats are in no persona's share or delta, and are retired only when every persona holding the tool or line retires it |
| `quick-win-total` | the credited quick wins sum to the headline |
| `qw-seat-bounds` / `qw-residual` | `0 ≤ displaced ≤` the people who use the tool; residual is `max(covered − displaced, 0)` |
| `qw-population` | never more redundant seats than people who use the tool |
| `qw-entitlement` | covered people are exactly those in personas a tagged or tenant-wide covering line reaches, plus at most the untagged seats (6.10) |
| `qw-credit-cap` / `freed-cap` | credit never exceeds the price per user × the people who hold the tool (D32: it exceeds the tool's cost only by the seats Review names as short) |
| `freed-split` | free-today + move-unlocked = credited, both ≥ 0 |
| `freed-free-today` | the "free today" portion never exceeds the quick win |
| `offset-units` / `offset-dollars` | a persona's offset is exactly its share: headcount × price per user (D32) |
| `disposition-displaced` | displaced users = the displacing personas' headcount |
| `current-ms-conservation` | attributed Microsoft spend is the price per user × the people on each line; it exceeds actual licence spend only by lines with fewer seats than people (D32) |
| `one-off-neutral` *(D31)* | marking a line, or its extra seats, one-off changes no delta and no headline, only the expected total Microsoft spend |
| `ms-total-bridge` *(D31)* | expected Microsoft after − expected Microsoft today = target_MS − existing_MS |
| `ms-retire-like-for-like` *(D31)* | no non-base line is retired for a persona whose plan doesn't cover it, unless its answer is Drop |
| `restore-covers` *(D31)* | every kept dropped outcome is covered by the plan plus its restoring add-ons, or the scenario is incomplete |
| `recommended-unchanged` *(D31)* | for a recommended plan (D28), retiring Microsoft lines like for like changes no delta |
| `order-dependence` | shuffling the input lists changes no output |
| `timed-runrate` | untimed, the headline is the quick wins plus the moves' own value (§6.11) |
| `timed-sum` | the headline is the sum of its sub-lines, each the sum of its timed items |
| `timed-bounds` | timing only shortens a saving or a cost: never longer than the horizon, never a flipped sign |
| `timed-nodate` | an item with no date starts at month 0 and names no date (month-to-month) |
| `runrate-parts` | the run rate is its three sub-lines' yearly amounts |
| `runrate-direction` | the headline's direction is the sign of the run rate |
| `ramp-years` | the ramp has one entry per modelled year |
| `ramp-sum` | the years add up to the horizon total, and the last running total equals it |
| `ramp-full-month` | full run rate starts at the latest item start month |
| `ramp-full-year` | every year that begins at or after that month is exactly the run rate |

The two decision surfaces above the engine — recommend-a-path and the Business
carve-out — get the same treatment in `backend/tests/sweep_services.py`, built
through the HTTP API so a violation is one a user can hit:

    cd backend && python -m tests.sweep_services            # the full space
    cd backend && python -m tests.sweep_services --level ci # the slice every test run does

| Invariant | Claim |
| --- | --- |
| `opt-engine-agreement` | applying a recommendation yields the delta it advertised |
| `opt-offset-cap` / `opt-offset-phantom` | never credit more than the engine's offset (headcount × price per user, D32), nor credit nothing displaced |
| `opt-persona-attribution` | only tools this persona holds |
| `opt-recommend-eligible` / `opt-recommend-best` | the recommendation is eligible, and the best eligible |
| `carve-population-conserved` | carving moves seats, it never mints or loses them |
| `carve-parent-reduced` / `carve-seats-moved` | the parent loses exactly what the child gains |
| `carve-current-spend-conserved` / `carve-covers-conserved` | today's bill and tool coverage are untouched |
| `carve-inherits-associations` | the child holds the licences, tools and requirements those people already held |
| `carve-spend-splits` | ...so today's spend splits between them, rather than the carved seats reading as holding nothing |
| `carve-lineage` / `carve-has-scenario` / `carve-target-applied` | the child records its origin and has a real, costed future state |
| `carve-undo-restores` / `carve-bounded` | deleting the child puts the seats back; carving a whole persona is refused |

> Why a carve-out and not an automatic swap: the engagement used to carry a
> "swap eligible personas to Business Premium" toggle that substituted the
> effective target for whole personas, filling the 300-seat Business cap. A persona
> is the licensing unit, so a persona larger than the cap could never move — and at
> enterprise scale every persona exceeds it, making the toggle inert on exactly the
> engagements it was meant to help, silently. Carving says the same thing as data
> the engine already costs: 300 seats become a child persona targeting Business
> Premium, the seats move out of the parent, and the cap counts them like any other
> scenario. The invariants above are conservation laws over that operation, and each
> one is mutation-tested — the guard has been shown to fail when the behaviour it
> protects is removed.

These are claims about reality, not about the code: when one fails, the engine is
wrong until proven otherwise. Two over-credits were found this way and fixed in
§6.10 — a per-user line tagged to several personas granting each of them its full
`quantity_assigned`, and an untagged tool credited from raw covering-seat counts
regardless of who held them. Any change to the math must leave the sweep clean;
`backend/tests/test_engine_invariants.py` fails the build otherwise.
