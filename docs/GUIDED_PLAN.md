# Persona-guided walkthrough — the plan

The agreed design for a simpler, persona-first walkthrough that an account executive
or the SA team runs with a customer, and the order it is built in. It refines
[`WALKTHROUGH.md`](WALKTHROUGH.md); where the two differ, this document wins and the
change is recorded below. The data contract changes are in
[`TARGET_SCHEMA.md`](TARGET_SCHEMA.md) §17 and [`ENGINE_SPEC.md`](ENGINE_SPEC.md) §6.0a.

## 1. The idea in one paragraph

A persona is **a number of people**. A third-party tool is **a cost that covers a
number of people and delivers some outcomes**, and it is always given to personas.
From that, every persona has one all-in **cost per user per month today**: the price
per user of each of its Microsoft licences plus that of every tool it holds (G26). That is the baseline.
The future state is modelled per persona against it, like outcome for like outcome:
if a persona's future Microsoft plan delivers every outcome a tool delivers, that
persona's share of the tool goes away; if it doesn't, the share stays. Nothing about
the future is asked of the customer except one thing: when a tool that is being
replaced covers **more seats than the personas who hold it**, are the extra seats
just extra (the whole cost goes) or people who will stay on the tool?
Microsoft licensing is read the same way (G23–G25): a move replaces a licence only as
far as the future plan replaces what it delivers, and a licence no persona holds is a
one-off that is carried forward.

## 2. Decisions

| # | Decision |
| --- | --- |
| G1 | **Persona-first.** Every licence and every tool is answered in terms of the personas defined first. "Everyone" is stored as Org-wide (`applies_to = OrgWide`, shown as "All groups"), so a group added later is included. |
| G2 | **One costing rule** *(revised by G26)*. A tool's cost lands on the personas that hold it, exactly as a licence line's does: price per user × headcount. Its seat count no longer silently leaves part of the cost on nobody. |
| G3 | **A baseline per persona.** The interpreter returns, for every persona and with no future state needed: Microsoft annual, tools annual, total annual and cost per user per month. Screens and the PDF read it; none computes it. |
| G4 | **The seat-mismatch question** is the only future-facing question about a tool (G24 and G25 ask about Microsoft licences). It is asked once per tool, only when the tool covers more seats than its personas hold **and** at least one persona's future plan replaces it. Answers: *extra seats* (the extra seats go with the tool once every group holding it moves off: a saving of its own) or *people who stay* (those seats' cost stays). Either way the price per user is the cost ÷ the seats (G26). Unanswered is read as *people who stay*, so a saving is never overstated, and is listed in Review. The answer describes today, so it is stored on the tool. |
| G5 | **Fewer seats than people** (a tool covering 1,000 tagged to a group of 1,200) is not asked. *(Revised by G26.)* Each person is priced at the tool's price per user, so the group's cost is more than the invoice by the 200 missing seats; Review warns with that amount, and the fix (the seat count, or who has it) is made in the GUI. |
| G6 | **A tool with no seat count** covers its personas (all personas when Org-wide). The seat count is a confirmation the AE gives, never written back by code. |
| G7 | **No keep-or-retire decision.** Displacement is like for like. The per-tool forced retirement and intended residual (`product_dispositions`) are retired; G4 replaces the one real question they asked. A tool that does something the customer doesn't use is corrected by unticking that outcome on the tool. |
| G8 | **Headcount from the groups.** The walkthrough asks first whether everyone gets the same licensing: yes asks how many people and creates one group; no collects the groups and shows their sum. `engagements.supported_headcount` stays as an optional cross-check on the detail view's Customer card; when set, a mismatch is a Review finding, never fixed by code. |
| G9 | **Outcome areas.** Library outcomes carry an `area` ("Email security", "Endpoint", …) so the walkthrough asks broad questions first and the specific outcomes beneath them. |
| G10 | **Outcome-first tool collection, then group by group.** The walk shows each outcome as two side-by-side answers: **Microsoft licensing** (read-only, derived: the groups whose licences entered include it, and those they don't) and **other tools** (the tools named for it, a box to add one, and — while no tool is named and some group lacks it — *Not delivered today* when Microsoft covers no group, or *No other tool* when it covers some). Either confirms every group nothing delivers it to as not having it (`coverage_gap_answers` NotDeliveredToday). A tool's outcomes build up as it is picked again. After pricing (which sets who holds each tool), a **group-by-group review** lists, per group, the outcomes neither its Microsoft licences nor its tools deliver, each with: a tool it does have (gives the group the tool and ticks the outcome on it), a new tool, *covered outside of this analysis* (CoveredOutsideInventory), or *not currently delivered*; answers can be undone. |
| G11 | **Price after naming.** Tools are named during the outcome walk; cost, period, seats, renewal and managed-service yes/no are asked afterwards, one tool at a time. |
| G12 | **Contracts and cost lines.** A vendor contract (one invoice, one renewal) can be broken down into cost lines, each with its own cost, seats, personas and outcomes. Displacement is tested per line. What the lines don't account for is kept as a "not broken down" line that carries all of the contract's outcomes. A contract that isn't broken down simply has one line. |
| G13 | **Practice services.** The practice's own services (for example a managed detection and response service or a Teams calling service) are a library object an admin enters in Settings: a name, a kind, a price per user per month and the outcomes they deliver. **Names are runtime data and are never seeded or hard-coded (CLAUDE.md white-label rule).** A service is added to a persona's future state beside the Microsoft plan, and its outcomes count in the replacement test. |
| G13a | **A service quote per customer.** The practice delivering a service quotes a cost and the users it covers; it is entered on Future state beside the groups that get the service (`service_quotes`). The backend spreads the quote over the people in those groups (G2), so the per-user price is derived, never typed. Without a quote the Settings price per user applies. A "Replacing your MDR" panel (Future state and PDF) sets today's managed tools, and what the move retires of each, against the managed security services that replace them. |
| G14 | **Managed tools count in full today.** The software share (tooling %) is what Microsoft can replace; the rest is a line of its own that only a practice managed-security service replaces (ENGINE_SPEC 6.5). A service's price is locked into the engagement when it's added; a later change in Settings is offered with "apply the new price". |
| G15 | **Three result sections**: Microsoft 365 consolidation, managed security, calling, each with its own number, plus a combined total. |
| G16 | **One question per screen.** Large type, Enter to continue, Back always available, a side rail with the groups and their cost per user per month (from the backend). The existing steps stay as the detail view. Uses the practice branding record. |
| G17 | **AI is optional.** The walkthrough works fully with AI off. |
| G18 | **Recommendations at list price.** The recommender prices plans from the catalog at list; the existing scenario discount and price override stay available in the detail view. |
| G20 | **A licence covers the whole group.** In the guided flow every Microsoft licence line is for all of the group's people (seats = headcount); people who get something extra are a separate group. The detail view still takes a typed seat count (bought but unassigned seats, or an Org-wide line), and Review flags any mismatch. |
| G21 | **The guided flow only collects data.** It ends with "Check the data": Review's checks for groups, licences and tools that the customer answers, each with a button to the screen that fixes it (the tool's own pricing screen for a tool), then "Continue to recommendations". Checks about reading the data (what a licence includes, what's set aside) are for the SA team on the detail view's Review; the guided step only counts them. The recommendation, "What's new", the seats question, practice services and the summary live in the detail view (Future state, Summary & PDF). |
| G22 | **One seat plan for the Business cap.** The 300 Business seats are shared across every group where each seat saves the most (cost per seat on the best capped plan vs the best uncapped plan, tools included), not offered group by group. One card on Future state shows each group's seats on each plan and the saving; one Apply sets the plans and splits at most one group. Every cost is per person, so handing seats out in order of saving per seat is the cheapest split. |
| G23 | **One-off Microsoft licences** (TARGET_SCHEMA D31). On the current licensing step a licence can be marked *one-off: not part of any persona* (shared mailboxes, service accounts, a single specialist seat). A line with more seats than its personas asks the G4 question in Microsoft's words: do these people hold all of it (the extra seats go with them) or are the extra seats one-off licences? Unanswered is read as one-off. *(Revised by G26: an Org-wide or untagged line with fewer seats than the people is no longer asked or set aside; it is priced per user and Review flags the seats.)* A one-off costs the same before and after, so it never changes a delta; the result shows it in an *expected total Microsoft spend* line, today and after. |
| G24 | **Microsoft add-ons are replaced like for like** (D31). An add-on or standalone licence a persona holds (Copilot, Teams Phone, Power BI and the like) goes with the move only when the future plan covers everything it delivers. Otherwise it is kept and carried forward, unless the customer answers that it goes. Fewer people on it is a carve-out. |
| G25 | **A dropped capability is asked** (D31). When a persona's future base plan delivers less than its current one, each outcome it loses is asked: *not needed* (the saving stands, shown as a trade-off) or *keep*. Keep, or no answer, prices the cheapest eligible add-on that restores it as a remaining cost of the plan; nothing is added to the plan itself. A recommended plan never drops anything, so it is never asked. |
| G26 | *(Revised by G29 for a tool only some people have.)* **A price per user, never a spread** (TARGET_SCHEMA D32, ENGINE_SPEC 6.0a). Every tool and Microsoft licence has one price per user, read from what was entered: a licence's price per seat, a tool's cost ÷ its seats (÷ its groups' people when no seat count is given). Each group costs that price × its people, today and in the future state; "All groups" is every group, priced the same way. A seat count that doesn't match the people never moves a group's number: extra seats are a separate line (kept, or retired by the G4/G23 answer once every group holding them moves off), and fewer seats than people is priced per user and flagged in Review. The seat questions are asked in the GUI; the PDF only reports the answers. |
| G27 | **Some tools aren't comparable, and the customer says so** (TARGET_SCHEMA D33). Review asks, for each tool with no uses ticked: comparable (tick its uses), no Microsoft equivalent (counted per user today and after, never replaced), or out of scope (in no figure). The same answer is on the tool's pricing screen and in the detail view. The PDF reports the answer: "No Microsoft equivalent" in the inventory and "stays: no Microsoft equivalent" on the group pages; out-of-scope tools are named once in the appendix. A tool whose ticked uses no Microsoft plan delivers is said so from the data ("stays: no Microsoft 365 plan includes it"), with nothing asked. |
| G28 | **An outcome view of the change: three pillars.** For every outcome a third party delivers today or after: the outcome (a pill in the practice's accent colour); the third-party vendors that deliver it today; and who delivers it with the plans (Microsoft, a vendor, or one of the practice's services). Vendor boxes are as tall as their yearly spend, today in the middle and after on the right (Microsoft shows today's spend beside it). What moves to Microsoft is at the top and converges on one point on Microsoft's edge; what stays is at the bottom, unchanged. An outcome moves when a third-party vendor that delivers it today goes. A tool's vendor is the vendor entered, else its name without a trailing "(…)". Built from the interpreter's sources and the result (`views.outcome_vendors`). |
| G29 | **"100 of our 650 people use it" is an answer** (TARGET_SCHEMA D34, ENGINE_SPEC 6.0b). The tool's pricing screen asks who uses it: everyone in these groups, or some people (how many). Some people are spread over the groups by size, so the groups' cost today adds up to what the customer pays; that split gives the *most likely* figure, and placing them where they cost the most gives the *worst case*; the result reads "at least X, most likely Y". Only when that range is worth showing is one more question asked: roughly how many are in each group? No user list, and no question about who uses two tools. Each group still has one plan. Revises G26 for a tool with fewer seats than its groups' people. |
| G19 | **Later** (a carve-out's needs already follow its parent; it is shown indented under it with └): a carve-out linked to its parent that inherits everything except what it adds ("this sub-group gets Visio too"), so shared licensing is entered once; a phased recommendation driven by tool renewal dates; customer self-service; a session file the customer downloads and uploads; custom outcomes in the walk. |

## 3. Changes to the agreed walkthrough

- **W4** ("one set of screens, two depths, no separate expert mode") is replaced by
  G16: a guided flow plus today's steps as the detail view, over the same data.
- **Step 4's keep-or-retire question** is removed (G7). Its place is taken by the
  seat-mismatch question (G4).
- **Step 3** collects tools outcome-first (G10, G11) in the guided flow; the detail
  view keeps the tool table.

## 4. The guided steps

1. Customer: name, workshop date, and how they buy (segment, term, payment; blank
   = the install defaults in Settings, options from the loaded price list).
2. (Removed: the headcount comes from the groups, G8.)
3. Groups: does everyone get the same Microsoft licensing? Yes → one group and its
   size. No → name each group and its size; the screen shows their sum.
4. Microsoft licensing per group: pick the plan, confirm the seats.
5. Outcome walk, area by area (G10).
6. Price your tools, with "Break this down" for contracts (G11, G12).
6a. Group by group: what each group doesn't get today, corrected or confirmed (G10).
7. Today: each group's people × cost per user per month (G3).
8. Check the data: what's missing or doesn't line up, with a way back to fix it (G21).

The recommendation and everything after it (per-group change, what's new, seat
mismatches, managed security, calling, summary and PDF) are on the detail view.

## 5. As built (phase 5)

- Route `#/e/<id>/guide/<step>/<n>`; opening or creating an engagement lands on the
  guided flow, and the header's **Guided / Detail** switch moves between the two.
- The outcome walk is **one screen per area**, with each outcome in the area as a
  row: the Microsoft groups that already have it (from the persona × outcome
  table), the tools named for it, a button to add a tool already named, and a field
  for a new one. A new tool starts on **all groups**; who has it is set on the
  pricing screen. The per-group follow-up is the group-by-group review.
- Every number shown comes from the backend: the interpreter's `baselines` and
  `summary` (count-down, totals, standing seats) and the result's
  `views.personas` (today, after and change per user per month).
- Each capability in the outcome walk is two columns (one on narrow screens):
  "Microsoft licensing" lists the groups whose licences include it and those they
  don't, read-only; "Other tools" has the "+ Add a tool" box and, while no tool is
  named and some group lacks it, a "Not delivered today" button (no Microsoft
  group has it) or "No other tool" (some do). Either button
  confirms, for every group nothing delivers it to, that they don't have it
  (`coverage_gap_answers` NotDeliveredToday), so a plan that adds it counts it as
  gained; ↺ undoes. Hidden once a tool is picked. Groups that differ are corrected on the group-by-group
  review, one screen per group, after pricing.
- The Groups step asks what each group needs whatever plan it's on: Full-Size Mailbox,
  Full-Size Cloud Storage and Desktop Software (library outcomes by key, saved as the
  persona's required outcomes). A new group starts with all three ticked; untick one
  only if the group doesn't need it. The recommender keeps them.
- The Microsoft step takes line items per group: the main plan, then "+ Add another
  licence" for add-ons and products, each with its own seats and price; each adds to
  the group's cost per user; every line covers the whole group (G20). It uses the same searchable plan picker as the detail view (catalog
  pick = name and list price from the server). When a group's size no longer matches
  its licence's seats, the step offers "Set seats to N" (one click, never automatic).
- Review also flags a group holding two full plans (`two_base_plans`), and skips the
  "not confirmed" question for out-of-scope plans and empty groups. Disposition
  tables leave out $0 lines (`views.dispositions_shown`).
- "+ New customer" in the top bar opens `#/new`; "‹ All customers" goes to the search.
- "What's new" comes after the Recommendation (not before Today): one block per group
  listing only what its new plan adds that nothing delivers today, with "These are all
  new for <group>" and a ✕ for one they already have another way. Only these answers
  change a number (a confirmed one counts as gained).
- The Recommendation table shows each group's change per user per month, per year and
  over the engagement's modelling horizon (full yearly rate), with a total row from
  the backend (`views.persona_totals`).
- The Recommendation screen shows Review's future-state checks (for example a
  Business seat cap) beside the plans.

## 6. Build order

Each phase is one pull request to `main`, with its tests.

| Phase | What | Status |
| --- | --- | --- |
| 1 | This plan and the contract changes | done |
| 2 | Interpretation: one splitting rule (G2, G5, G6), the seat-mismatch answer (G4), the persona baseline (G3), total headcount (G8) | done |
| 3 | Retire `product_dispositions` (G7) | done |
| 4 | Outcome areas (G9) | done |
| 5 | The guided walkthrough GUI, steps 1–10 and 13 (G10, G11, G16) | done |
| 6 | Contracts and cost lines (G12) | done |
| 7 | Practice services and result sections, steps 11–12 (G13–G15) | done |
| 8 | Service quotes and "Replacing your MDR" (G13a) | done |
| 9 | Microsoft licences like for like: this contract change (D31, G23–G25) | in review |
| 10 | One-off licences and the extra-seats question for Microsoft lines; expected total Microsoft spend (G23) | planned |
| 11 | Add-on and standalone lines replaced like for like, with the keep-or-go answer (G24) | planned |
| 12 | Dropped capabilities asked, restoring add-ons priced; the trade-offs view and exports follow (G25) | planned |
| 13 | A price per user, never a spread: this contract change (G26, D32) | in review |
| 14 | The interpreter and engine priced per user; the extra-seats line in the result, the bridge and the headline (G26). Microsoft lines' extra seats stay carried forward until phase 10 adds their `seats_answer` | done |
| 15 | The customer PDF rebuilt per user per month (below) | done |
| 16 | The customer PDF as a Minto pyramid, fewest words (below) | done |
| 17 | How a tool is compared: this contract change (G27, D33) | done |
| 18 | The comparison answer: field, interpreter, Review, GUI and PDF (G27) | done |
| 19 | The outcome view in the PDF: vendors today → with the plans (G28) | done |
| 21 | Tools only some people have: this contract change (G29, D34) | in review |
| 22 | The "some people" answer and the count per group: fields, interpreter, engine run on both splits, recommender, sweep invariants (G29) | planned |
| 23 | The range in Review, the Summary, the PDF and the spreadsheet (G29) | planned |

**Phase 15, the customer PDF.** It reports answers and asks nothing. It opens on the
headline and one table of every group: people, today, future and change per user per
month, and the change per year, then how the groups' change adds up to the run rate
(`views.run_rate_parts`) and the ramp. Next, a page listing every third-party tool:
the users it covers, its price per user per month (a managed tool's managed part
included) and the outcomes it covers. Then what each person costs today (G3). Then
one page per group, read top to bottom: *today's spend* (each Microsoft licence and
each tool, per user per month), *our recommendation* (the plan and the tools it
replaces), *future spend* (the plan, any practice service, and the tools that stay,
per user per month), and *the change*, with any new capabilities
(`views.persona_ledgers`; a managed tool is one row, unless only its managed part
stays). Seats outside the groups follow as their own short section, stating each
answer (`views.seats_outside`, replaced in phase 16).

**Phase 16, the PDF as a pyramid.** Fewest words that still let a reader follow
the numbers. Page 2 states the answer in one sentence ("Retire $X of tools for $Y
more on Microsoft: Z% less than today"), proves it with a waterfall (today → tools
retired → Microsoft → with the plans → changes outside the groups → each year,
`views.run_rate_parts`), then every group per user per month; the ramp shows only
when renewals stagger it. Each group page: today, the recommendation with what moves
to it (outcome and the tool it leaves; `persona_ledgers.moved`), the plan with each
remaining tool's reason in a few words (an outcome the plan doesn't cover, or a
managed part only a managed service replaces), and the change on one line.
Capabilities show only what the customer confirmed (gains) or gives up; data gaps
stay with the team in Review. One table, *Where seats and people differ*, reports
every seat mismatch with its answer and how far the figures sit from what is bought
(`views.seat_differences`), acknowledging the per-user method's difference from
the invoices. The change per user is after − today as shown, so the columns subtract.
One-time implementation cost is deliberately out of this document: the engagement
compares running cost by outcome and group; implementation is a separate
conversation. The "already covered by your
licences" split leaves the headline: it only times when a saving can start. Long
detail tables (each timed item, each tool's disposition) move to the spreadsheet
export.
