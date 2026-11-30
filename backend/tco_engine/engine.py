"""The reconciliation engine — PRD Section 6, implemented exactly.

Pure functions. No I/O. `compute(engagement)` returns an EngineResult.

The math is deterministic and total (not incremental): toggling a scenario in
or out triggers a full recompute so no stale dispositions survive (Section 6.7).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from .rules import applies_to, covers_tool, headcount_shares
from .models import (
    Coverage,
    CoverageScope,
    Disposition,
    Engagement,
    Persona,
    PersonaScenario,
    ThirdPartyProduct,
)
from .timing import Headline, timed_headline

CENTS = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENTS)


@dataclass
class OffsetDetail:
    """One displaced third-party product credited against a persona scenario.

    The credit is the persona's share (Section 6.3a, D32): its headcount × the
    product's price per user, exactly what its baseline carries. There is no cap
    at the product's seats. The credit further splits into the portion that is redundant TODAY (the
    quick-win seats — current licensing already covers them) and the portion
    the move itself unlocks, so readouts reconcile exactly with Quick Wins."""

    third_party_product_id: str
    third_party_product_name: str
    per_unit_annual_cost: Decimal
    credited_units: Decimal
    credited_offset_annual: Decimal
    redundant_today_annual: Decimal = Decimal("0")
    move_unlocked_annual: Decimal = Decimal("0")


@dataclass
class ScenarioResult:
    scenario_id: str
    persona_id: str
    persona_name: str
    headcount: int
    target_sku_reference: str
    in_scope: bool
    current_spend_annual: Decimal
    target_spend_annual: Decimal
    delta_annual: Decimal
    current_microsoft_annual: Decimal
    current_third_party_offset_annual: Decimal
    # The move's OWN value (Section 6.3a): delta_annual with the quick-win
    # (redundant-today) credit added back — what changing this persona's
    # licensing contributes beyond savings available with no move at all.
    move_incremental_delta_annual: Decimal = Decimal("0")
    offsets: list[OffsetDetail] = field(default_factory=list)
    # The practice services part of target_spend_annual (G13); the rest is Microsoft.
    target_services_annual: Decimal = Decimal("0")


@dataclass
class PopulationShare:
    """One persona's share of a product's users and what its plan does with them
    (Section 6.4a) — the persona-by-persona answer to "where do the residual
    users come from". Explanatory only: it never feeds the money."""

    persona_id: str
    persona_name: str
    headcount: int
    # "Replaced" — an in-scope plan displaces the tool for these people;
    # "PlanGap" — an in-scope plan that misses `missing_outcome_ids`;
    # "OutOfScope" — the persona's plan is set out of scope; "NoPlan" — none yet.
    status: str
    missing_outcome_ids: tuple[str, ...] = ()


@dataclass
class ProductDispositionResult:
    third_party_product_id: str
    third_party_product_name: str
    covered_count: int
    displaced_users: int
    disposition: Disposition
    residual_count: int
    residual_annual_cost: Decimal
    per_unit_annual_cost: Decimal
    effective_annual_cost: Decimal
    is_managed: bool
    tooling_pct: Decimal
    renewal_date: Optional[str]
    # Who the covered population is (Section 6.4a): each persona that holds the
    # tool, and the people the tool counts beyond them (negative when it counts
    # fewer). Σ non-Replaced headcount + unassigned_count = covered − displaced.
    population: list[PopulationShare] = field(default_factory=list)
    unassigned_count: int = 0
    # The population, summed (6.4a) — what the keep-or-retire question shows:
    # people the plans leave uncovered (covered − displaced, ≥ 0) and what they
    # cost at the per-person rate; people on non-Replaced personas; people on
    # Replaced personas; the personas' total holding the tool; and whether the
    # only remainder is seats beyond our headcount (over-licensing).
    uncovered_count: int = 0
    uncovered_annual: Decimal = Decimal("0")
    remaining_persona_count: int = 0
    replaced_count: int = 0
    held_count: int = 0
    over_licensed_only: bool = False


@dataclass
class ExtraSeatsRetired:
    """A tool's seats beyond the people holding it, retired with the tool
    (ENGINE_SPEC 6.0a, D32): the customer said they are just extra and every
    persona holding the tool moves off it. A saving of its own, in no persona."""

    third_party_product_id: str
    third_party_product_name: str
    seats: int
    per_unit_annual_cost: Decimal
    annual: Decimal
    renewal_date: Optional[str]


@dataclass
class EliminatedRenewal:
    third_party_product_id: str
    third_party_product_name: str
    renewal_date: Optional[str]


@dataclass
class FreedThirdParty:
    """A third-party product's credited savings, aggregated across the in-scope
    scenarios that displace it. This is the persona-allocated offset the engine
    credits — the "we retired SentinelOne, saving $X" line — capped at the
    product's covered population (6.3a). When `credited_annual` is 0 the
    product delivers a covered outcome but its `covered_count` (and thus
    per-unit cost) is 0, so no dollars are credited.

    `credited_annual = redundant_today_annual + move_unlocked_annual`:
    the first is the quick-win portion (seats whose CURRENT licensing already
    duplicates the tool — retirable with no move), the second is what the move
    itself unlocks. The split lets a readout show "free today" with exactly
    the Quick Wins total and never label move-dependent dollars as free."""

    third_party_product_id: str
    third_party_product_name: str
    credited_annual: Decimal
    # True when the customer's CURRENT licensing already covers this product's
    # outcomes — i.e. it's a quick win (redundant today), not value the move adds.
    already_covered: bool = False
    redundant_today_annual: Decimal = Decimal("0")
    move_unlocked_annual: Decimal = Decimal("0")


@dataclass
class QuickWinCover:
    """Which current licence covers how many of one persona's seats for a quick
    win (Section 6.10) — the "who already has this, through what" behind
    `displaced_today`. Explanatory only; it never feeds the money."""

    persona_id: str
    persona_name: str
    sku_reference: str
    seats: int


@dataclass
class QuickWin:
    """A third-party product whose every delivered outcome is ALREADY covered by
    the customer's current Microsoft licensing — a duplicate they can drop today,
    with no scenario move. `credited_annual` is the saving on the overlapping
    population (min of the product's covered_count and the seats that already hold
    a covering license), on the effective (managed-split) cost basis."""

    third_party_product_id: str
    third_party_product_name: str
    duplicated_outcome_ids: list[str]
    covered_count: int
    displaced_today: int
    residual_today: int
    credited_annual: Decimal
    # The seat allocation behind displaced_today, persona by licence (6.10).
    covered_by: list[QuickWinCover] = field(default_factory=list)


@dataclass
class RollupResult:
    net_tco_delta_annual: Decimal
    fully_eliminated_tools: list[str]
    eliminated_renewal_cycles: list[EliminatedRenewal]
    residual_third_party_cost_annual: Decimal
    in_scope_persona_headcount: int
    third_party_covered_population: int
    # Spend bridge (Section 6.8): the components that build to net_tco_delta_annual
    # over the IN-SCOPE set, so the readout can show the new target Microsoft cost
    # minus the existing spend it retires → the net change. By construction, with
    # the cost-change convention (delta = new − old):
    #   net_tco_delta_annual = target_microsoft_annual
    #                        - existing_microsoft_annual
    #                        - existing_third_party_annual
    #                        - extra_seats_retired_annual
    existing_microsoft_annual: Decimal
    existing_third_party_annual: Decimal
    target_microsoft_annual: Decimal
    freed_third_party: list[FreedThirdParty]
    # Quick wins: third-party spend already duplicated by the CURRENT licensing,
    # savable today without any move. quick_win_savings_annual is the "save $X
    # today" headline; quick_wins lists the redundant products.
    quick_win_savings_annual: Decimal
    quick_wins: list[QuickWin]
    # Headline decomposition (Section 6.8a): the quick-win portion of the freed
    # credit (seats redundant today — no move required) and the moves' OWN
    # value with that portion added back. By construction:
    #   net_tco_delta_annual = move_incremental_delta_annual
    #                        - freed_redundant_today_annual
    #                        - extra_seats_retired_annual
    # so "retire today" + "the moves" never double-count a dollar.
    freed_redundant_today_annual: Decimal = Decimal("0")
    move_incremental_delta_annual: Decimal = Decimal("0")
    # The extra seats retired with their tools (6.0a, D32): their own bridge row,
    # in no persona's delta. net_tco_delta_annual already subtracts them.
    extra_seats_retired_annual: Decimal = Decimal("0")
    extra_seats_retired: list[ExtraSeatsRetired] = field(default_factory=list)
    # ECIF projected funding (Section 6.8b). The net uplift in annual Microsoft
    # spend (target − current) is the ANNUAL basis; ECIF itself is a ONE-TIME fund
    # Microsoft may invest against that uplift to accelerate adoption, sized at ~1/N
    # of the annual uplift (N = the engagement's ROI ratios). The funding figures
    # are one-time amounts, NOT per-year — hence no `_annual` suffix on them.
    #   msft_uplift_annual = target_microsoft_annual − existing_microsoft_annual
    #   ecif_funding_low   = max(uplift, 0) / conservative_ratio   # e.g. 1/10 (less)
    #   ecif_funding_high  = max(uplift, 0) / generous_ratio       # e.g. 1/5  (more)
    msft_uplift_annual: Decimal = Decimal("0")
    # The practice services in the in-scope future state (G13). With them the bridge
    # reads: net = target_microsoft + target_services − existing_microsoft − existing_third_party.
    target_services_annual: Decimal = Decimal("0")
    ecif_funding_low: Decimal = Decimal("0")
    ecif_funding_high: Decimal = Decimal("0")
    # The headline (Section 6.11): duplicate spend today + consolidation +
    # over-licensing, each timed by the renewal that unlocks it and summed over
    # the horizon. Computed here once; every surface displays it, none computes it.
    headline: Optional[Headline] = None


@dataclass
class EngineResult:
    scenarios: list[ScenarioResult]
    dispositions: list[ProductDispositionResult]
    rollup: RollupResult


def _scenario_displaces_product(
    scenario: PersonaScenario, product: ThirdPartyProduct
) -> bool:
    """Section 6.6 displacement test.

    A target SKU displaces a product when, for every outcome the product
    delivers, the target SKU has a ratified Full or Partial coverage entry.
    Unratified AI suggestions are excluded by the caller (they never reach the
    hydrated sets). A product that delivers no outcomes is treated as NOT
    displaceable — there is nothing the SKU can be shown to cover.
    """
    return covers_tool(product.delivered_outcome_ids, scenario.target_covered_outcome_ids)


def _product_applies_to_persona(product: ThirdPartyProduct, persona_id: str) -> bool:
    """Section 6.3a: a move can only retire a tool for a persona that actually
    HOLDS it. A tool tagged to specific personas is used only by them; an
    untagged tool is org-wide (applies to everyone), which preserves the
    pre-tag headcount spread. Without this, displacement credit leaks to any
    persona whose target happens to cover the tool's outcomes — even one that
    was never assigned the tool."""
    return applies_to(product.persona_ids, persona_id)


def _quick_win_seats(
    product: ThirdPartyProduct,
    covering_lines: list,
    personas: dict[str, Persona],
) -> tuple[int, list[QuickWinCover]]:
    """Section 6.10: how many of a tool's seats the CURRENT licensing already
    covers — the seats retirable today, with no move — and the allocation behind
    it (which licence covered how many of which persona's seats).

    Seats are finite and personal. Each covering line entitles seats — its whole
    population when TENANT_WIDE, exactly its assigned seats when PER_USER — and
    those seats are matched against the headcount of the personas that actually
    USE the tool (its tags, or everyone when it is untagged). A seat is never
    counted twice: a per-user line shared by several personas is ONE pool, not a
    full allowance for each, and an untagged line is unattributed seats, not a
    universal entitlement.

    Per-user pools are allocated most-specific-first (fewest personas, then by
    persona id), so a persona's own dedicated line fills it before an org-wide
    pool is drawn on, and the result never depends on input order. With tag sets
    that overlap without nesting, this greedy pass can leave a seat unplaced that
    a perfect matching would use; it never places a seat that does not exist, so
    the error is always toward under-crediting.
    """
    pop = sorted(
        pid for pid in (product.persona_ids or personas.keys()) if pid in personas
    )
    if not pop:
        return 0, []
    # Headcount not yet shown to hold covering licensing.
    unmet = {pid: personas[pid].headcount for pid in pop}

    def applies_to(line) -> list[str]:
        """The tool-using personas this line covers (an untagged line is org-wide)."""
        return sorted(pid for pid in (line.persona_ids or pop) if pid in unmet)

    covers: list[QuickWinCover] = []

    def record(pid: str, line, seats: int) -> None:
        if seats > 0:
            covers.append(QuickWinCover(persona_id=pid, persona_name=personas[pid].name,
                                        sku_reference=line.sku_reference, seats=seats))

    for line in covering_lines:
        if line.coverage_scope is CoverageScope.TENANT_WIDE:
            for pid in applies_to(line):
                record(pid, line, unmet[pid])
                unmet[pid] = 0

    per_user = sorted(
        (l for l in covering_lines if l.coverage_scope is CoverageScope.PER_USER),
        # Untagged lines reach everyone, so they sort last (len(pop) + 1).
        key=lambda l: (len(l.persona_ids) or len(pop) + 1, sorted(l.persona_ids)),
    )
    for line in per_user:
        seats = max(line.quantity_assigned, 0)
        for pid in applies_to(line):
            if seats <= 0:
                break
            take = min(seats, unmet[pid])
            record(pid, line, take)
            unmet[pid] -= take
            seats -= take

    # No cap at the tool's seats: each person is priced per user (D32).
    covered = sum(personas[pid].headcount for pid in pop) - sum(unmet.values())
    return covered, covers


def compute(engagement: Engagement) -> EngineResult:
    personas: dict[str, Persona] = {p.id: p for p in engagement.personas}

    # ----- Per-product dispositions (Section 6.4), in-scope set only -----
    # Precompute, per product, the in-scope scenarios that displace it.
    dispositions: list[ProductDispositionResult] = []
    extra_retired: dict[str, int] = {}
    displacing_scenarios_by_product: dict[str, list[PersonaScenario]] = {}

    for product in engagement.third_party_products:
        displacing = [
            s
            for s in engagement.scenarios
            if s.in_scope
            and s.persona_id in personas
            and _product_applies_to_persona(product, s.persona_id)
            and _scenario_displaces_product(s, product)
        ]
        displacing_scenarios_by_product[product.id] = displacing

        displaced_users = sum(personas[s.persona_id].headcount for s in displacing)

        # Section 6.4a: the same test, persona by persona, so the residual can be
        # traced to the personas (and the uncounted people) it comes from.
        displacing_pids = {s.persona_id for s in displacing}
        population: list[PopulationShare] = []
        for persona in engagement.personas:
            if not _product_applies_to_persona(product, persona.id):
                continue
            own = [s for s in engagement.scenarios if s.persona_id == persona.id]
            in_scope = [s for s in own if s.in_scope]
            missing: tuple[str, ...] = ()
            if persona.id in displacing_pids:
                status = "Replaced"
            elif in_scope:
                status = "PlanGap"
                missing = tuple(sorted(
                    product.delivered_outcome_ids - in_scope[0].target_covered_outcome_ids))
            elif own:
                status = "OutOfScope"
            else:
                status = "NoPlan"
            population.append(PopulationShare(
                persona_id=persona.id, persona_name=persona.name,
                headcount=persona.headcount, status=status,
                missing_outcome_ids=missing))
        people_held = sum(p.headcount for p in population)
        unassigned_count = product.covered_count - people_held
        per_unit = product.per_unit_annual_cost
        remaining_persona_count = sum(p.headcount for p in population if p.status != "Replaced")
        replaced_count = sum(p.headcount for p in population if p.status == "Replaced")

        # Like for like (GUIDED_PLAN G7): no operator decision changes a tool's
        # disposition. What stays is priced per user (D32): the people no move
        # retires it for, plus the extra seats beyond the people holding it —
        # unless the customer said those are just extra and every holder moves off.
        extra_seats = max(product.covered_count - people_held, 0)
        extra_go = (product.extra_seats_go and extra_seats > 0 and population
                    and all(p.status == "Replaced" for p in population))
        if extra_go:
            extra_retired[product.id] = extra_seats
        residual_count = (people_held - displaced_users) + (0 if extra_go else extra_seats)
        uncovered_count = residual_count

        if displaced_users == 0:
            # The move doesn't touch this tool — the customer keeps paying it.
            # Its carrying cost is real residual spend (Section 6.4): $0 here
            # would understate what remains and inflate the savings story.
            disposition = Disposition.UNCHANGED
            residual_annual_cost = _money(Decimal(residual_count) * per_unit)
        elif residual_count == 0:
            disposition = Disposition.FULLY_ELIMINATED
            residual_annual_cost = Decimal("0")
        else:
            disposition = Disposition.PARTIALLY_REDUCED
            residual_annual_cost = _money(Decimal(residual_count) * per_unit)

        dispositions.append(
            ProductDispositionResult(
                third_party_product_id=product.id,
                third_party_product_name=product.name,
                covered_count=product.covered_count,
                displaced_users=displaced_users,
                disposition=disposition,
                residual_count=residual_count,
                residual_annual_cost=residual_annual_cost,
                per_unit_annual_cost=per_unit,
                effective_annual_cost=product.effective_annual_cost,
                is_managed=product.is_managed,
                tooling_pct=product.tooling_pct,
                renewal_date=product.renewal_date,
                population=population,
                unassigned_count=unassigned_count,
                uncovered_count=uncovered_count,
                uncovered_annual=_money(Decimal(uncovered_count) * per_unit),
                remaining_persona_count=remaining_persona_count,
                replaced_count=replaced_count,
                held_count=product.covered_count - unassigned_count,
                over_licensed_only=(remaining_persona_count == 0 and unassigned_count > 0
                                    and uncovered_count > 0),
            )
        )

    products_by_id = {p.id: p for p in engagement.third_party_products}

    # ----- Quick wins: duplicates the CURRENT licensing already covers (6.10) -----
    # Scenario-independent: a tool is redundant TODAY only for seats where the
    # SAME persona both USES the tool and already HOLDS a current license
    # covering all its outcomes (6.3a). Crediting a tool because a *different*
    # persona holds covering licensing would assert savings the customer can't
    # realize — retiring it would strand the personas who actually use it.
    quick_wins: list[QuickWin] = []
    for product in engagement.third_party_products:
        outs = product.delivered_outcome_ids
        if not outs:
            continue
        covering_lines = [
            line for line in engagement.current_licenses
            if set(outs) <= set(line.covered_outcome_ids)
        ]
        if not covering_lines:
            continue

        displaced_today, covered_by = _quick_win_seats(product, covering_lines, personas)

        credited = _money(Decimal(displaced_today) * product.per_unit_annual_cost)
        if credited <= 0:
            continue
        quick_wins.append(
            QuickWin(
                third_party_product_id=product.id,
                third_party_product_name=product.name,
                duplicated_outcome_ids=sorted(outs),
                covered_count=product.covered_count,
                displaced_today=displaced_today,
                residual_today=max(product.covered_count - displaced_today, 0),
                credited_annual=credited,
                covered_by=covered_by,
            )
        )
    quick_win_ids = {q.third_party_product_id for q in quick_wins}
    quick_win_savings = _money(
        sum((q.credited_annual for q in quick_wins), Decimal("0"))
    )

    # ----- Displacement credit allocation (Section 6.3a, D32) -----
    # Each displacing persona is credited its share: headcount × the product's
    # price per user, with no cap at the product's seats. Each credit also splits
    # into the portion redundant TODAY (the quick-win seats) vs what the move
    # unlocks, allocated cumulatively so every product's parts sum exactly (no
    # rounding drift).
    qw_today = {q.third_party_product_id: q.displaced_today for q in quick_wins}
    offset_alloc: dict[tuple[str, str], tuple[Decimal, Decimal, Decimal]] = {}
    for product in engagement.third_party_products:
        displacing = displacing_scenarios_by_product[product.id]
        if not displacing:
            continue
        per_unit = product.per_unit_annual_cost
        total_hc = Decimal(sum(personas[s.persona_id].headcount for s in displacing))
        today_units = min(Decimal(qw_today.get(product.id, 0)), total_hc)
        cum_units = Decimal(0)
        assigned_credit = Decimal(0)
        assigned_today = Decimal(0)
        for s in displacing:
            hc = Decimal(personas[s.persona_id].headcount)
            cum_units += hc
            credit_target = _money(cum_units * per_unit)
            credit = credit_target - assigned_credit
            assigned_credit = credit_target
            if total_hc > 0:
                today_target = _money(today_units * cum_units / total_hc * per_unit)
            else:
                today_target = Decimal("0.00")
            today = today_target - assigned_today
            assigned_today = today_target
            offset_alloc[(product.id, s.id)] = (hc, credit, today)

    # ----- Per-persona scenario math (Section 6.2 / 6.3) -----
    # An UNTAGGED current licence — entered without attributing it to a persona —
    # is Org-wide (TARGET_SCHEMA D12): it applies to EVERY persona, the same
    # reading the quick-win coverage (6.10), the seat cap and Review use. A
    # persona without a scenario keeps its share (it isn't moving), so a move
    # retires only its own share.
    #
    # Each persona's share is the line's price per user × its headcount (6.0,
    # D32): a per-user line's price per seat; a tenant-wide line's cost spread over
    # the people it applies to (the one definition, tco_engine/rules.headcount_shares,
    # shared with the interpreter). Seats beyond the people are in no share.
    hc = {pid: p.headcount for pid, p in personas.items()}
    line_shares = [
        headcount_shares(list(line.persona_ids) or list(personas), hc)
        if line.coverage_scope is CoverageScope.TENANT_WIDE else None
        for line in engagement.current_licenses
    ]

    scenario_results: list[ScenarioResult] = []
    for scenario in engagement.scenarios:
        persona = personas.get(scenario.persona_id)
        if persona is None:
            continue

        current_ms = Decimal("0")
        for line, shares in zip(engagement.current_licenses, line_shares):
            if not applies_to(line.persona_ids, persona.id):
                continue
            if shares is None:   # per user: price per seat × headcount
                current_ms += line.unit_price_paid_annual * Decimal(persona.headcount)
            else:
                line_total = Decimal(line.quantity_assigned) * line.unit_price_paid_annual
                current_ms += line_total * shares.get(persona.id, Decimal(0))

        # Linear-by-user offset (Sections 6.3 / 6.3a, D32): each product this
        # scenario displaces credits headcount × per_unit_annual_cost. In-scope
        # scenarios use the allocation precomputed above (it also splits off the
        # quick-win portion); an out-of-scope what-if row credits the same.
        offsets: list[OffsetDetail] = []
        offset_total = Decimal("0")
        for product in engagement.third_party_products:
            # A move only offsets a tool this persona actually holds (6.3a) AND
            # whose outcomes the target covers (6.6). Both gates, or no credit.
            if (
                _product_applies_to_persona(product, persona.id)
                and _scenario_displaces_product(scenario, product)
            ):
                per_unit = product.per_unit_annual_cost
                alloc = offset_alloc.get((product.id, scenario.id))
                if alloc is not None:
                    units, credited, today = alloc
                else:
                    units = Decimal(persona.headcount)
                    credited = _money(units * per_unit)
                    today = Decimal("0.00")
                offset_total += credited
                offsets.append(
                    OffsetDetail(
                        third_party_product_id=product.id,
                        third_party_product_name=product.name,
                        per_unit_annual_cost=per_unit,
                        credited_units=units,
                        credited_offset_annual=credited,
                        redundant_today_annual=today,
                        move_unlocked_annual=_money(credited - today),
                    )
                )

        current_spend = _money(current_ms + offset_total)
        target_services = _money(Decimal(persona.headcount) * scenario.services_unit_price_annual)
        target_spend = _money(
            Decimal(persona.headcount) * scenario.target_unit_price_annual
        ) + target_services
        # Cost-change convention (Section 6.7): delta = new − old.
        #   delta > 0  → spending MORE (a cost increase)
        #   delta < 0  → spending LESS (a hard-dollar saving)
        # Saving money is the good outcome, so a negative delta is the win.
        delta = _money(target_spend - current_spend)

        scenario_results.append(
            ScenarioResult(
                scenario_id=scenario.id,
                persona_id=persona.id,
                persona_name=persona.name,
                headcount=persona.headcount,
                target_sku_reference=scenario.target_sku_reference,
                in_scope=scenario.in_scope,
                current_spend_annual=current_spend,
                target_spend_annual=target_spend,
                delta_annual=delta,
                current_microsoft_annual=_money(current_ms),
                current_third_party_offset_annual=_money(offset_total),
                move_incremental_delta_annual=_money(
                    delta + sum((o.redundant_today_annual for o in offsets), Decimal("0"))
                ),
                offsets=offsets,
                target_services_annual=target_services,
            )
        )

    # ----- Rollup (Section 6.8) with integrity rules (Section 6.9) -----
    # The extra seats retired with their tools (6.0a, D32): in no persona.
    products = {p.id: p for p in engagement.third_party_products}
    extra_seats_retired = [
        ExtraSeatsRetired(
            third_party_product_id=pid, third_party_product_name=products[pid].name,
            seats=seats, per_unit_annual_cost=products[pid].per_unit_annual_cost,
            annual=_money(Decimal(seats) * products[pid].per_unit_annual_cost),
            renewal_date=products[pid].renewal_date)
        for pid, seats in extra_retired.items()
    ]
    extra_annual = _money(sum((x.annual for x in extra_seats_retired), Decimal("0")))
    moves_delta = _money(
        sum(
            (r.delta_annual for r in scenario_results if r.in_scope),
            Decimal("0"),
        )
    )
    net_delta = _money(moves_delta - extra_annual)

    fully_eliminated = [
        d for d in dispositions if d.disposition == Disposition.FULLY_ELIMINATED
    ]
    fully_eliminated_names = [d.third_party_product_name for d in fully_eliminated]

    # Rule 1: a renewal cycle is reported eliminated ONLY for fully-eliminated
    # products. A product with any residual still renews.
    eliminated_renewals = [
        EliminatedRenewal(
            third_party_product_id=d.third_party_product_id,
            third_party_product_name=d.third_party_product_name,
            renewal_date=d.renewal_date,
        )
        for d in fully_eliminated
        if d.renewal_date
    ]

    # What the customer keeps paying after the move: partial residuals PLUS the
    # carrying cost of tools the move doesn't touch (Unchanged). Excluding the
    # untouched tools would understate remaining spend (Section 6.8).
    residual_cost = _money(
        sum(
            (
                d.residual_annual_cost
                for d in dispositions
                if d.disposition
                in (Disposition.PARTIALLY_REDUCED, Disposition.UNCHANGED)
            ),
            Decimal("0"),
        )
    )

    in_scope_headcount = sum(
        personas[s.persona_id].headcount
        for s in engagement.scenarios
        if s.in_scope and s.persona_id in personas
    )
    covered_population = sum(
        p.covered_count for p in engagement.third_party_products
    )

    # Spend bridge over the in-scope set. The three totals build to net_delta:
    # target Microsoft − existing Microsoft − existing third-party (the credited
    # offset). Summing the same per-scenario numbers the rollup already sums keeps
    # the bridge exactly consistent with net_tco_delta_annual (delta = new − old).
    in_scope_results = [r for r in scenario_results if r.in_scope]
    existing_microsoft = _money(
        sum((r.current_microsoft_annual for r in in_scope_results), Decimal("0"))
    )
    existing_third_party = _money(
        sum((r.current_third_party_offset_annual for r in in_scope_results), Decimal("0"))
    )
    target_services = _money(
        sum((r.target_services_annual for r in in_scope_results), Decimal("0"))
    )
    target_microsoft = _money(
        sum((r.target_spend_annual for r in in_scope_results), Decimal("0"))
    ) - target_services

    # Aggregate the per-scenario offsets by product so the readout can name each
    # freed-up tool and its credited savings (summing to existing_third_party).
    freed_by_product: dict[str, FreedThirdParty] = {}
    for r in in_scope_results:
        for o in r.offsets:
            entry = freed_by_product.get(o.third_party_product_id)
            if entry is None:
                freed_by_product[o.third_party_product_id] = FreedThirdParty(
                    third_party_product_id=o.third_party_product_id,
                    third_party_product_name=o.third_party_product_name,
                    credited_annual=o.credited_offset_annual,
                    already_covered=o.third_party_product_id in quick_win_ids,
                    redundant_today_annual=o.redundant_today_annual,
                    move_unlocked_annual=o.move_unlocked_annual,
                )
            else:
                entry.credited_annual = _money(
                    entry.credited_annual + o.credited_offset_annual
                )
                entry.redundant_today_annual = _money(
                    entry.redundant_today_annual + o.redundant_today_annual
                )
                entry.move_unlocked_annual = _money(
                    entry.move_unlocked_annual + o.move_unlocked_annual
                )
    freed_third_party = sorted(
        freed_by_product.values(),
        key=lambda f: (-f.credited_annual, f.third_party_product_name),
    )

    # ECIF projected funding (Section 6.8b). Uplift is the pure Microsoft-spend
    # increase (target − existing Microsoft), excluding the third-party offset —
    # ECIF tracks incremental Microsoft revenue, not net customer TCO. The funding
    # is a ONE-TIME amount (~1/N of the annual uplift), not a recurring figure. A
    # non-positive uplift (no Microsoft growth) projects no funding. A funding end
    # with a non-positive ratio is treated as zero rather than dividing by zero.
    msft_uplift = _money(target_microsoft - existing_microsoft)
    fundable = msft_uplift if msft_uplift > 0 else Decimal("0")
    ecif_low = (
        _money(fundable / engagement.ecif_roi_conservative)
        if engagement.ecif_roi_conservative > 0
        else Decimal("0.00")
    )
    ecif_high = (
        _money(fundable / engagement.ecif_roi_generous)
        if engagement.ecif_roi_generous > 0
        else Decimal("0.00")
    )

    rollup = RollupResult(
        net_tco_delta_annual=net_delta,
        fully_eliminated_tools=fully_eliminated_names,
        eliminated_renewal_cycles=eliminated_renewals,
        residual_third_party_cost_annual=residual_cost,
        in_scope_persona_headcount=in_scope_headcount,
        third_party_covered_population=covered_population,
        existing_microsoft_annual=existing_microsoft,
        existing_third_party_annual=existing_third_party,
        target_microsoft_annual=target_microsoft,
        freed_third_party=freed_third_party,
        quick_win_savings_annual=quick_win_savings,
        quick_wins=quick_wins,
        freed_redundant_today_annual=_money(
            sum((f.redundant_today_annual for f in freed_third_party), Decimal("0"))
        ),
        move_incremental_delta_annual=_money(
            moves_delta
            + sum((f.redundant_today_annual for f in freed_third_party), Decimal("0"))
        ),
        extra_seats_retired_annual=extra_annual,
        extra_seats_retired=extra_seats_retired,
        msft_uplift_annual=msft_uplift,
        target_services_annual=target_services,
        ecif_funding_low=ecif_low,
        ecif_funding_high=ecif_high,
        headline=timed_headline(engagement, scenario_results, quick_wins,
                                extra_seats_retired),
    )

    return EngineResult(
        scenarios=scenario_results,
        dispositions=dispositions,
        rollup=rollup,
    )
