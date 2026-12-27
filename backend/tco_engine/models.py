"""Pure input dataclasses for the reconciliation engine.

These are framework-free value objects. The data/persistence layer (SQLAlchemy)
hydrates these from the database; the engine consumes only these types. Keeping
them separate from the ORM is what lets the engine port to another platform.

Money is Decimal, annualized USD. All period normalization (monthly->annual)
happens at the data layer on input, never here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional

from .money import cost_per_person, managed_effective_cost


class Coverage(str, Enum):
    FULL = "Full"
    PARTIAL = "Partial"


class CoverageScope(str, Enum):
    """Who a current license line actually covers (Section 6.10).

    PER_USER — the line is a per-seat purchase. Tagged to personas, it covers
    everyone in them, as it is priced (D32). Untagged, the operator did not
    attribute its seats to a persona, so it covers exactly `quantity_assigned`
    people; it does NOT mean everyone has one.
    TENANT_WIDE — a tenant-level entitlement that applies to every user it
    covers regardless of the seat count on the line.
    """

    PER_USER = "PerUser"
    TENANT_WIDE = "TenantWide"


class Disposition(str, Enum):
    FULLY_ELIMINATED = "FullyEliminated"
    PARTIALLY_REDUCED = "PartiallyReduced"
    UNCHANGED = "Unchanged"


class UnusedSeatsAnswer(str, Enum):
    """The customer's answer about a licence line's unused seats (purchased −
    assigned). INTENDED: kept on hand on purpose (e.g. quick onboarding) — noted,
    never counted. NOT_NEEDED: over-licensing, a saving at the line's Microsoft
    renewal (Section 6.11). No answer (None) = left out."""

    INTENDED = "Intended"
    NOT_NEEDED = "NotNeeded"


@dataclass(frozen=True)
class CurrentLicenseLine:
    """An existing Microsoft license holding (already normalized).

    Model on assigned, not purchased — shelfware is a savings source. A line may
    apply to several personas (`persona_ids`); each carries the line's price per
    user × its headcount (engine §6.0, D32): a per-user line's price per seat, a
    tenant-wide line's cost ÷ the people it applies to.
    """

    quantity_assigned: int
    unit_price_paid_annual: Decimal
    sku_reference: str = ""
    persona_ids: tuple[str, ...] = ()
    # How many seats this line entitles (§6.10). PER_USER (the default) means
    # `quantity_assigned` seats and no more — an untagged per-user line is
    # unattributed, not held by everyone. TENANT_WIDE means the whole population
    # the line applies to. Read by the quick-win seat math, which must never
    # credit more redundant seats than the customer actually holds.
    coverage_scope: CoverageScope = CoverageScope.PER_USER
    # Outcomes this existing license already delivers (its bundle's ratified
    # coverage). Drives quick-win detection: a third-party product whose outcomes
    # are all already covered here is a duplicate the customer can drop today.
    covered_outcome_ids: frozenset[str] = field(default_factory=frozenset)
    # Over-licensing and timing inputs (Section 6.11). `id` names the line in the
    # timed headline; `quantity_purchased` − `quantity_assigned` is the line's
    # unused seats; `renewal_date` is this line's own Microsoft renewal (None =
    # the engagement's agreement date); `unused_seats_answer` is the customer's
    # answer about those unused seats (None = not answered → left out).
    id: str = ""
    quantity_purchased: int = 0
    renewal_date: Optional[date] = None
    unused_seats_answer: Optional[UnusedSeatsAnswer] = None


@dataclass
class Persona:
    id: str
    name: str
    headcount: int


@dataclass
class ThirdPartyProduct:
    """Non-Microsoft spend, with the outcomes it delivers (ratified ids only).

    `delivered_outcome_ids` is the set of outcome ids this product covers per
    the ratified coverage map. Unratified AI suggestions must be excluded by
    the caller before hydration.
    """

    id: str
    name: str
    annual_cost: Decimal
    covered_count: int
    is_managed: bool = False
    tooling_pct: Decimal = Decimal("0.30")
    renewal_date: Optional[str] = None
    delivered_outcome_ids: frozenset[str] = field(default_factory=frozenset)
    # Personas that actually USE this tool (the ThirdPartyPersona tags). A move
    # can only retire the tool for a persona that holds it, so displacement is
    # scoped to these (Section 6.3a). Empty = untagged / org-wide (applies to
    # everyone), preserving the pre-tag headcount spread.
    persona_ids: frozenset[str] = field(default_factory=frozenset)
    # GUIDED_PLAN G4 / ENGINE_SPEC 6.0a: the customer said the seats beyond the
    # people holding the tool are just extra, so they go with the tool once every
    # persona holding it moves off it. Never changes the price per user (D32).
    extra_seats_go: bool = False

    @property
    def effective_annual_cost(self) -> Decimal:
        """Section 6.5 managed split. The only cost basis used in the math."""
        return managed_effective_cost(self.annual_cost, self.is_managed, self.tooling_pct)

    @property
    def per_unit_annual_cost(self) -> Decimal:
        """Section 6.3 linear-by-user unit cost on the effective basis: the tool's
        price per user (D32), cost ÷ its seats (`covered_count`)."""
        return cost_per_person(self.effective_annual_cost, self.covered_count)


@dataclass
class PersonaScenario:
    """One target-state plan per persona.

    `target_covered_outcome_ids` is the set of outcome ids the target SKU covers
    (Full or Partial, ratified) per the coverage map. The engine uses it for the
    Section 6.6 displacement test.
    """

    id: str
    persona_id: str
    target_sku_reference: str
    target_unit_price_annual: Decimal
    in_scope: bool = True
    target_covered_outcome_ids: frozenset[str] = field(default_factory=frozenset)
    # The practice's services in this persona's future state (GUIDED_PLAN G13), per
    # user per year. Part of the target's cost, never of the Microsoft totals.
    services_unit_price_annual: Decimal = Decimal("0")


@dataclass
class Engagement:
    """A fully hydrated engagement: the engine's sole input."""

    id: str
    personas: list[Persona] = field(default_factory=list)
    third_party_products: list[ThirdPartyProduct] = field(default_factory=list)
    scenarios: list[PersonaScenario] = field(default_factory=list)
    # Existing MS licenses as a flat list; each line carries the personas it
    # applies to. The engine allocates each line across its personas by headcount.
    current_licenses: list[CurrentLicenseLine] = field(default_factory=list)
    # ECIF ROI ratios (N:1). The engine projects Microsoft co-investment funding
    # as ~1/N of the annual Microsoft-spend uplift, presented as a range between a
    # conservative end and a more generous end. Policy inputs, like tooling_pct.
    ecif_roi_conservative: Decimal = Decimal("10")
    ecif_roi_generous: Decimal = Decimal("5")
    # Headline timing (Section 6.11). Month 0 of the headline is the workshop
    # date; the headline counts horizon_years × 12 months. microsoft_renewal_date
    # is the agreement's renewal, the default for every licence line. With no
    # workshop date no renewal can be placed, so every date reads as missing.
    workshop_date: Optional[date] = None
    microsoft_renewal_date: Optional[date] = None
    horizon_years: int = 3
