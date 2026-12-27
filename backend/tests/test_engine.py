"""Unit tests for the pure reconciliation engine (PRD Section 6 + 12).

Covers the mandated cases:
  - the worked Okta 500-versus-450 partial-displacement case
  - the renewal-elimination gating rule
  - the override disclosure rule
plus the managed split, in-scope toggle recompute, and negative-delta honesty.
"""

from dataclasses import replace
from decimal import Decimal

import pytest

from tco_engine import (
    CandidateBundle,
    Coverage,
    CoverageScope,
    CurrentLicenseLine,
    Disposition,
    Engagement,
    Persona,
    PersonaScenario,
    ThirdPartyProduct,
    analyze_bundles,
    compute,
)

D = Decimal

# Outcome ids used across tests
IDENTITY = "identity-mfa"
EMAIL_SEC = "email-security"
ENDPOINT = "endpoint-mgmt"
# A second identity outcome, so a test can model the real split: Office 365
# delivers SSO but not Conditional Access, which needs Entra P1.
MFA = "identity-conditional-access"


def _engagement(personas, products, scenarios, current=None):
    # `current` stays a {persona_id: [lines]} map for test convenience; flatten it
    # into the engine's tagged-line list, tagging each line with its persona.
    lines = []
    for pid, pls in (current or {}).items():
        for pl in pls:
            lines.append(replace(pl, persona_ids=(pid,)))
    return Engagement(
        id="eng-1",
        personas=personas,
        third_party_products=products,
        scenarios=scenarios,
        current_licenses=lines,
    )


def test_untagged_current_license_counts_orgwide_and_is_retired():
    """An untagged current Microsoft license (the operator didn't attribute it to
    a persona) must still count as current spend and be retired when the persona
    moves — not silently vanish. Mirrors the reported Business Premium -> E5 case."""
    kw = Persona(id="kw", name="All Employees", headcount=250)
    # 255 Business Premium @ $211.20/yr, entered WITHOUT a persona tag.
    bp = CurrentLicenseLine(
        quantity_assigned=255, unit_price_paid_annual=D("211.20"), persona_ids=()
    )
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E5",
        target_unit_price_annual=D("720"),  # 250 * 720 = 180000
    )
    eng = Engagement(
        id="e", personas=[kw], third_party_products=[], scenarios=[scenario],
        current_licenses=[bp],
    )
    res = compute(eng)
    sc = res.scenarios[0]
    # Price per user × headcount (D32): 250 * 211.20 = 52800. The 5 seats beyond
    # the people are in no persona's share (carried forward, D31).
    assert sc.current_microsoft_annual == D("52800.00")
    assert sc.current_spend_annual == D("52800.00")
    assert sc.target_spend_annual == D("180000.00")
    # cost increase: 180000 - 52800 = 127200 (positive = costs more)
    assert sc.delta_annual == D("127200.00")
    r = res.rollup
    assert r.existing_microsoft_annual == D("52800.00")  # the "retired" line, non-zero
    assert r.net_tco_delta_annual == D("127200.00")


def test_untagged_licence_is_shared_by_every_persona_not_only_the_movers():
    """Org-wide means every persona (TARGET_SCHEMA D12, ENGINE_SPEC 6.2). 255 untagged
    seats, one persona of 100 moving and one of 155 with no plan: the mover's share
    is 100/255 of the line, so its move retires only that share. The other 155/255
    stays with the people who aren't moving, on both sides, and is in no delta.
    (The pool used to be only personas with a scenario, so the 100 movers were
    credited with retiring all 255 seats.)"""
    movers = Persona(id="m", name="Movers", headcount=100)
    stay = Persona(id="s", name="Staying", headcount=155)
    bp = CurrentLicenseLine(
        quantity_assigned=255, unit_price_paid_annual=D("264"), persona_ids=()
    )
    scenario = PersonaScenario(
        id="sc", persona_id="m", target_sku_reference="E3",
        target_unit_price_annual=D("432"),
    )
    eng = Engagement(
        id="e", personas=[movers, stay], third_party_products=[], scenarios=[scenario],
        current_licenses=[bp],
    )
    res = compute(eng)
    sc = res.scenarios[0]
    # 255 × 264 = 67,320 for the line; the movers' share is 100/255 = 26,400.
    assert sc.current_microsoft_annual == D("26400.00")
    assert sc.target_spend_annual == D("43200.00")          # 100 × 432
    assert sc.delta_annual == D("16800.00")                 # 43,200 − 26,400
    assert res.rollup.existing_microsoft_annual == D("26400.00")


def test_quick_wins_flags_duplicates_current_licensing_already_covers():
    """A third-party product whose outcomes the CURRENT licensing already delivers
    is a quick win — droppable today, with no scenario move. Save-$X-today."""
    kw = Persona(id="kw", name="All Employees", headcount=250)
    # Current Business Premium already delivers Identity (255 seats).
    bp = CurrentLicenseLine(
        quantity_assigned=255, unit_price_paid_annual=D("211.20"),
        covered_outcome_ids=frozenset({IDENTITY}),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("45000"), covered_count=250,
        delivered_outcome_ids=frozenset({IDENTITY}),  # duplicated today
    )
    sophos = ThirdPartyProduct(
        id="sophos", name="Sophos XDR", annual_cost=D("10800"), covered_count=300,
        delivered_outcome_ids=frozenset({ENDPOINT}),  # NOT covered by current BP
    )
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E5",
        target_unit_price_annual=D("0"),  # isolate quick-win logic from the move
    )
    res = compute(Engagement(
        id="e", personas=[kw], third_party_products=[okta, sophos],
        scenarios=[scenario], current_licenses=[bp],
    ))
    r = res.rollup
    # Okta duplicates current Identity coverage -> $45k quick win; Sophos does not.
    assert {q.third_party_product_id for q in r.quick_wins} == {"okta"}
    assert r.quick_win_savings_annual == D("45000.00")
    qw = r.quick_wins[0]
    assert qw.displaced_today == 250 and qw.residual_today == 0
    assert qw.credited_annual == D("45000.00")
    assert qw.duplicated_outcome_ids == [IDENTITY]


def test_okta_500_vs_450_partial_displacement():
    """Section 6.3 worked example. Okta covers 500; 450 Knowledge Workers
    displace it; 50 units remain and surface as a residual."""
    kw = Persona(id="kw", name="Knowledge Worker", headcount=450)
    okta = ThirdPartyProduct(
        id="okta",
        name="Okta",
        annual_cost=D("50000"),  # 500 * 100/yr
        covered_count=500,
        is_managed=False,
        delivered_outcome_ids=frozenset({IDENTITY}),
        renewal_date="2026-09-01",
    )
    scenario = PersonaScenario(
        id="kw-e3",
        persona_id="kw",
        target_sku_reference="E3",
        target_unit_price_annual=D("0"),  # isolate the offset math
        target_covered_outcome_ids=frozenset({IDENTITY}),
    )
    res = compute(_engagement([kw], [okta], [scenario]))

    disp = res.dispositions[0]
    assert disp.displaced_users == 450
    assert disp.residual_count == 50
    assert disp.disposition == Disposition.PARTIALLY_REDUCED
    # per-unit = 50000 / 500 = 100/yr; residual = 50 * 100 = 5000
    assert disp.per_unit_annual_cost == D("100")
    assert disp.residual_annual_cost == D("5000.00")

    # offset credited to the persona = 450 * 100 = 45000
    sc = res.scenarios[0]
    assert sc.current_third_party_offset_annual == D("45000.00")
    assert sc.current_spend_annual == D("45000.00")
    assert sc.delta_annual == D("-45000.00")  # all saving (negative = saving), target price 0

    # residual surfaces in rollup
    assert res.rollup.residual_third_party_cost_annual == D("5000.00")
    # NOT fully eliminated -> renewal NOT eligible for elimination
    assert res.rollup.eliminated_renewal_cycles == []


def test_full_elimination_when_displaced_covers_population():
    kw = Persona(id="kw", name="Knowledge Worker", headcount=500)
    okta = ThirdPartyProduct(
        id="okta",
        name="Okta",
        annual_cost=D("50000"),
        covered_count=500,
        delivered_outcome_ids=frozenset({IDENTITY}),
        renewal_date="2026-09-01",
    )
    scenario = PersonaScenario(
        id="kw-e3",
        persona_id="kw",
        target_sku_reference="E3",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({IDENTITY}),
    )
    res = compute(_engagement([kw], [okta], [scenario]))
    disp = res.dispositions[0]
    assert disp.disposition == Disposition.FULLY_ELIMINATED
    assert disp.residual_count == 0
    assert res.rollup.fully_eliminated_tools == ["Okta"]
    # Rule 1: renewal eligible only on full elimination
    assert len(res.rollup.eliminated_renewal_cycles) == 1
    assert res.rollup.eliminated_renewal_cycles[0].renewal_date == "2026-09-01"


def test_renewal_gating_partial_does_not_eliminate_cycle():
    """Section 6.9 rule 1: a product with any residual still renews."""
    kw = Persona(id="kw", name="KW", headcount=100)
    tool = ThirdPartyProduct(
        id="t",
        name="Tool",
        annual_cost=D("20000"),
        covered_count=200,
        delivered_outcome_ids=frozenset({EMAIL_SEC}),
        renewal_date="2026-12-01",
    )
    scenario = PersonaScenario(
        id="s",
        persona_id="kw",
        target_sku_reference="E5",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({EMAIL_SEC}),
    )
    res = compute(_engagement([kw], [tool], [scenario]))
    assert res.dispositions[0].disposition == Disposition.PARTIALLY_REDUCED
    assert res.rollup.eliminated_renewal_cycles == []


def test_managed_split_uses_tooling_pct():
    """Section 6.5. A managed product counts at tooling_pct of cost."""
    kw = Persona(id="kw", name="KW", headcount=100)
    mdr = ThirdPartyProduct(
        id="r7",
        name="Rapid7 MDR",
        annual_cost=D("100000"),
        covered_count=100,
        is_managed=True,
        tooling_pct=D("0.20"),  # heavily managed
        delivered_outcome_ids=frozenset({ENDPOINT}),
    )
    scenario = PersonaScenario(
        id="s",
        persona_id="kw",
        target_sku_reference="E5",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({ENDPOINT}),
    )
    res = compute(_engagement([kw], [mdr], [scenario]))
    disp = res.dispositions[0]
    # effective = 100000 * 0.20 = 20000; per unit = 200
    assert disp.effective_annual_cost == D("20000.00")
    assert disp.per_unit_annual_cost == D("200")
    # full elimination, offset credited = 100 * 200 = 20000
    assert res.scenarios[0].current_third_party_offset_annual == D("20000.00")


def test_unmanaged_product_counts_full_cost():
    kw = Persona(id="kw", name="KW", headcount=100)
    tool = ThirdPartyProduct(
        id="t",
        name="Tool",
        annual_cost=D("10000"),
        covered_count=100,
        is_managed=False,
        delivered_outcome_ids=frozenset({EMAIL_SEC}),
    )
    scenario = PersonaScenario(
        id="s",
        persona_id="kw",
        target_sku_reference="E5",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({EMAIL_SEC}),
    )
    res = compute(_engagement([kw], [tool], [scenario]))
    assert res.dispositions[0].effective_annual_cost == D("10000")


def test_displacement_requires_all_outcomes_covered():
    """Section 6.6: product delivers an outcome the SKU lacks -> not displaced."""
    kw = Persona(id="kw", name="KW", headcount=100)
    tool = ThirdPartyProduct(
        id="t",
        name="MultiTool",
        annual_cost=D("10000"),
        covered_count=100,
        delivered_outcome_ids=frozenset({EMAIL_SEC, ENDPOINT}),
    )
    scenario = PersonaScenario(
        id="s",
        persona_id="kw",
        target_sku_reference="E3",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({EMAIL_SEC}),  # missing ENDPOINT
    )
    res = compute(_engagement([kw], [tool], [scenario]))
    disp = res.dispositions[0]
    assert disp.disposition == Disposition.UNCHANGED
    assert disp.displaced_users == 0
    assert res.scenarios[0].current_third_party_offset_annual == D("0.00")


def test_in_scope_toggle_recompute_flips_disposition():
    """Section 6.7: removing a persona recomputes dispositions totally."""
    kw = Persona(id="kw", name="KW", headcount=300)
    fl = Persona(id="fl", name="Frontline", headcount=200)
    tool = ThirdPartyProduct(
        id="t",
        name="Tool",
        annual_cost=D("50000"),
        covered_count=500,
        delivered_outcome_ids=frozenset({IDENTITY}),
        renewal_date="2027-01-01",
    )
    kw_s = PersonaScenario(
        id="kw-s",
        persona_id="kw",
        target_sku_reference="E3",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({IDENTITY}),
    )
    fl_s = PersonaScenario(
        id="fl-s",
        persona_id="fl",
        target_sku_reference="F3",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({IDENTITY}),
    )
    # both in scope -> 500 displaced -> fully eliminated
    res_all = compute(_engagement([kw, fl], [tool], [kw_s, fl_s]))
    assert res_all.dispositions[0].disposition == Disposition.FULLY_ELIMINATED
    assert len(res_all.rollup.eliminated_renewal_cycles) == 1

    # toggle frontline out -> only 300 displaced -> partially reduced, renewal back
    fl_s.in_scope = False
    res_one = compute(_engagement([kw, fl], [tool], [kw_s, fl_s]))
    assert res_one.dispositions[0].disposition == Disposition.PARTIALLY_REDUCED
    assert res_one.dispositions[0].residual_count == 200
    assert res_one.rollup.eliminated_renewal_cycles == []


def test_negative_delta_shown_honestly():
    """Section 6.2: M365 uplift can exceed the offset; show it as a cost."""
    kw = Persona(id="kw", name="KW", headcount=100)
    # current MS spend small, no third party; target SKU expensive
    current = {
        "kw": [CurrentLicenseLine(quantity_assigned=100, unit_price_paid_annual=D("100"))]
    }
    scenario = PersonaScenario(
        id="s",
        persona_id="kw",
        target_sku_reference="E5",
        target_unit_price_annual=D("600"),  # big uplift
    )
    res = compute(_engagement([kw], [], [scenario], current))
    sc = res.scenarios[0]
    # current = 100*100 = 10000; target = 100*600 = 60000; delta = +50000 (cost increase)
    assert sc.current_spend_annual == D("10000.00")
    assert sc.target_spend_annual == D("60000.00")
    assert sc.delta_annual == D("50000.00")
    assert res.rollup.net_tco_delta_annual == D("50000.00")


def test_line_shared_by_personas_splits_cost_by_headcount():
    """A license tagged to two personas distributes its total cost across their
    combined headcount — no double counting (Section 6.2)."""
    kw = Persona(id="kw", name="KW", headcount=500)
    fl = Persona(id="fl", name="FL", headcount=200)
    # One line of 700 seats @ 100 = 70000 total, applied to both personas.
    line = CurrentLicenseLine(quantity_assigned=700, unit_price_paid_annual=D("100"),
                              persona_ids=("kw", "fl"))
    s_kw = PersonaScenario(id="skw", persona_id="kw", target_sku_reference="E3",
                           target_unit_price_annual=D("0"))
    s_fl = PersonaScenario(id="sfl", persona_id="fl", target_sku_reference="F3",
                           target_unit_price_annual=D("0"))
    eng = Engagement(id="e", personas=[kw, fl], scenarios=[s_kw, s_fl],
                     current_licenses=[line])
    res = compute(eng)
    by = {r.persona_id: r for r in res.scenarios}
    # 70000 split 500:200 -> 50000 / 20000; the two sum back to the line total.
    assert by["kw"].current_microsoft_annual == D("50000.00")
    assert by["fl"].current_microsoft_annual == D("20000.00")
    # Both targets are $0, so the move retires all $70k of current spend: a saving.
    assert res.rollup.net_tco_delta_annual == D("-70000.00")


def test_rollup_excludes_out_of_scope_scenarios():
    kw = Persona(id="kw", name="KW", headcount=100)
    fl = Persona(id="fl", name="FL", headcount=50)
    s1 = PersonaScenario(
        id="s1", persona_id="kw", target_sku_reference="E3",
        target_unit_price_annual=D("0"), in_scope=True,
    )
    s2 = PersonaScenario(
        id="s2", persona_id="fl", target_sku_reference="F3",
        target_unit_price_annual=D("0"), in_scope=False,
    )
    current = {
        "kw": [CurrentLicenseLine(100, D("100"))],
        "fl": [CurrentLicenseLine(50, D("50"))],
    }
    res = compute(_engagement([kw, fl], [], [s1, s2], current))
    # only kw counted in rollup and headcount (target $0 -> retires $10k = saving)
    assert res.rollup.net_tco_delta_annual == D("-10000.00")
    assert res.rollup.in_scope_persona_headcount == 100


def test_spend_bridge_components_build_to_net_delta():
    """Section 6.8 spend bridge: existing Microsoft + freed-up third-party −
    target Microsoft == net delta, over the in-scope set only."""
    kw = Persona(id="kw", name="KW", headcount=100)
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("50000"), covered_count=100,
        delivered_outcome_ids=frozenset({IDENTITY}),
    )
    current = {"kw": [CurrentLicenseLine(quantity_assigned=100, unit_price_paid_annual=D("300"))]}
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E5",
        target_unit_price_annual=D("500"),
        target_covered_outcome_ids=frozenset({IDENTITY}),
    )
    res = compute(_engagement([kw], [okta], [scenario], current))
    r = res.rollup
    # existing MS = 100*300 = 30000; freed-up third-party (offset) = full 50000;
    # target = 100*500 = 50000; net = 30000 + 50000 - 50000 = 30000.
    assert r.existing_microsoft_annual == D("30000.00")
    assert r.existing_third_party_annual == D("50000.00")
    assert r.target_microsoft_annual == D("50000.00")
    assert (
        r.target_microsoft_annual
        - r.existing_microsoft_annual
        - r.existing_third_party_annual
        == r.net_tco_delta_annual
    )
    # one freed-up product, crediting the full offset
    assert len(r.freed_third_party) == 1
    assert r.freed_third_party[0].third_party_product_name == "Okta"
    assert r.freed_third_party[0].credited_annual == D("50000.00")


def test_ecif_projected_funding_from_microsoft_uplift():
    """Section 6.8b: ECIF funding = the Microsoft-only uplift (target − existing
    Microsoft, excluding the third-party offset) divided by the ROI ratios. With
    the default 10:1 / 5:1, that's 1/10 and 1/5 of the annual uplift."""
    kw = Persona(id="kw", name="KW", headcount=100)
    # current MS = 100*300 = 30000; target = 100*500 = 50000; uplift = 20000.
    current = {"kw": [CurrentLicenseLine(quantity_assigned=100, unit_price_paid_annual=D("300"))]}
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E5",
        target_unit_price_annual=D("500"),
    )
    r = compute(_engagement([kw], [], [scenario], current)).rollup
    assert r.msft_uplift_annual == D("20000.00")
    assert r.ecif_funding_low == D("2000.00")   # 20000 / 10
    assert r.ecif_funding_high == D("4000.00")  # 20000 / 5


def test_ecif_funding_zero_when_no_microsoft_uplift():
    """A move that does not grow Microsoft spend projects no ECIF funding — a
    non-positive uplift funds nothing rather than a negative number."""
    kw = Persona(id="kw", name="KW", headcount=100)
    current = {"kw": [CurrentLicenseLine(quantity_assigned=100, unit_price_paid_annual=D("500"))]}
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E5",
        target_unit_price_annual=D("300"),  # cheaper target → negative uplift
    )
    r = compute(_engagement([kw], [], [scenario], current)).rollup
    assert r.msft_uplift_annual == D("-20000.00")
    assert r.ecif_funding_low == D("0.00")
    assert r.ecif_funding_high == D("0.00")


def test_ecif_funding_honors_custom_roi_ratios():
    """The ROI ratios are engagement policy inputs; a richer 4:1 / 2:1 pair funds
    a larger slice of the same uplift."""
    kw = Persona(id="kw", name="KW", headcount=100)
    current = {"kw": [CurrentLicenseLine(quantity_assigned=100, unit_price_paid_annual=D("300"))]}
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E5",
        target_unit_price_annual=D("500"),
    )
    eng = replace(
        _engagement([kw], [], [scenario], current),
        ecif_roi_conservative=D("4"), ecif_roi_generous=D("2"),
    )
    r = compute(eng).rollup
    assert r.msft_uplift_annual == D("20000.00")
    assert r.ecif_funding_low == D("5000.00")    # 20000 / 4
    assert r.ecif_funding_high == D("10000.00")  # 20000 / 2


def test_freed_third_party_zero_credit_when_covered_count_zero():
    """A displaced/eliminated product with covered_count 0 has per-unit cost 0,
    so it frees $0 — surfaced honestly rather than as silent savings."""
    kw = Persona(id="kw", name="KW", headcount=200)
    edr = ThirdPartyProduct(
        id="edr", name="EDR Tool", annual_cost=D("102000"), covered_count=0,
        delivered_outcome_ids=frozenset({ENDPOINT}),
    )
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E5",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({ENDPOINT}),
    )
    res = compute(_engagement([kw], [edr], [scenario]))
    # displaced (covers ENDPOINT) and fully eliminated, but $0 freed
    assert res.dispositions[0].disposition == Disposition.FULLY_ELIMINATED
    assert res.rollup.existing_third_party_annual == D("0.00")
    assert len(res.rollup.freed_third_party) == 1
    assert res.rollup.freed_third_party[0].credited_annual == D("0.00")


def test_freed_third_party_excludes_out_of_scope_scenarios():
    """The bridge and freed-up list count in-scope scenarios only."""
    kw = Persona(id="kw", name="KW", headcount=100)
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("50000"), covered_count=100,
        delivered_outcome_ids=frozenset({IDENTITY}),
    )
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E3",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({IDENTITY}), in_scope=False,
    )
    res = compute(_engagement([kw], [okta], [scenario]))
    assert res.rollup.existing_third_party_annual == D("0.00")
    assert res.rollup.freed_third_party == []


def test_product_with_no_outcomes_is_never_displaced():
    kw = Persona(id="kw", name="KW", headcount=100)
    tool = ThirdPartyProduct(
        id="t", name="Mystery", annual_cost=D("1000"), covered_count=100,
        delivered_outcome_ids=frozenset(),
    )
    scenario = PersonaScenario(
        id="s", persona_id="kw", target_sku_reference="E3",
        target_unit_price_annual=D("0"),
        target_covered_outcome_ids=frozenset({IDENTITY}),
    )
    res = compute(_engagement([kw], [tool], [scenario]))
    assert res.dispositions[0].disposition == Disposition.UNCHANGED


# ---- Best-bundle optimizer (tco_engine.optimizer) ----
A, B, C = "outcome-a", "outcome-b", "outcome-c"


def test_analyze_bundles_recommends_max_savings_no_gap():
    # One third-party product P delivers A at $100/user/yr effective.
    p = ThirdPartyProduct(
        id="p", name="P", annual_cost=D("10000"), covered_count=100,
        delivered_outcome_ids=frozenset({A}),
    )
    candidates = [
        # E5-like: covers A+B, $60/seat
        CandidateBundle("E5", frozenset({A, B}), D("60")),
        # F-like: covers A only, $30/seat (cheaper, still displaces P)
        CandidateBundle("F", frozenset({A}), D("30")),
        # G-like: covers C only -> gap on required A, $10/seat
        CandidateBundle("G", frozenset({C}), D("10")),
    ]
    res = analyze_bundles(
        headcount=100,
        current_microsoft_annual=D("0"),
        required_outcome_ids=frozenset({A}),
        current_capability_outcome_ids=frozenset({A}),
        candidates=candidates,
        third_party_products=[p],
    )
    by_ref = {b.sku_reference: b for b in res}

    # F: target 3000, offset 10000, delta -7000 (biggest saving, best no-gap)
    assert by_ref["F"].delta_annual == D("-7000.00")
    # E5: target 6000, offset 10000, delta -4000; adds outcome B
    assert by_ref["E5"].delta_annual == D("-4000.00")
    assert B in by_ref["E5"].added_outcome_ids
    # G: does not cover required A -> gap, not recommended
    assert by_ref["G"].covers_all_required is False
    assert A in by_ref["G"].gap_outcome_ids
    assert by_ref["G"].recommended is False

    # Recommended = biggest-saving (lowest-delta), no-gap, priced bundle = F, sorted first.
    assert res[0].sku_reference == "F"
    assert res[0].recommended is True


def test_analyze_bundles_credits_the_engines_share():
    """A recommendation is a promise about what the engine will compute once it is
    applied, so the optimizer credits displacement by the ENGINE's rule (6.3a,
    D32): headcount × the tool's price per user. A 200-person persona on a 50-seat
    tool is credited 200 × $600 — four times the invoice, which Review warns about
    (tool_seats_short) — exactly as the engine will once the plan is applied."""
    tool = ThirdPartyProduct(
        id="p", name="P", annual_cost=D("30000"), covered_count=50,
        delivered_outcome_ids=frozenset({A}),
    )
    res = analyze_bundles(
        headcount=200,
        current_microsoft_annual=D("0"),
        required_outcome_ids=frozenset({A}),
        current_capability_outcome_ids=frozenset({A}),
        candidates=[CandidateBundle("E5", frozenset({A, B}), D("60"))],
        third_party_products=[tool],
    )
    # 200 people x $600 a user (30,000 / 50 seats).
    assert res[0].third_party_offset_annual == D("120000.00")
    assert res[0].delta_annual == D("-108000.00")   # 200 x 60 target − 120,000 offset


def test_analyze_bundles_ignores_tools_another_persona_holds():
    """Same rule as 6.3a: a tool tagged to other personas is not this persona's to
    retire. Crediting it would recommend a move whose savings belong to someone
    else — and which the engine will refuse to reproduce."""
    theirs = ThirdPartyProduct(
        id="theirs", name="Theirs", annual_cost=D("30000"), covered_count=100,
        delivered_outcome_ids=frozenset({A}), persona_ids=frozenset({"other"}),
    )
    mine = ThirdPartyProduct(
        id="mine", name="Mine", annual_cost=D("10000"), covered_count=100,
        delivered_outcome_ids=frozenset({A}), persona_ids=frozenset({"me"}),
    )
    res = analyze_bundles(
        headcount=100,
        current_microsoft_annual=D("0"),
        required_outcome_ids=frozenset({A}),
        current_capability_outcome_ids=frozenset({A}),
        candidates=[CandidateBundle("E5", frozenset({A, B}), D("60"))],
        third_party_products=[theirs, mine],
        persona_id="me",
    )
    assert res[0].displaced_product_ids == ["mine"]
    assert res[0].third_party_offset_annual == D("10000.00")


def test_analyze_bundles_seat_cap_flags_over_cap_and_excludes_only_with_no_seats():
    # Two gapless, priced candidates. "Business" is the biggest saver but is a
    # seat-capped family; "Enterprise" is not capped (ENGINE_SPEC 6.13).
    candidates = [
        CandidateBundle("Business", frozenset({A}), D("20")),    # cheapest
        CandidateBundle("Enterprise", frozenset({A}), D("40")),  # not capped
    ]

    def run(seats_left):
        res = analyze_bundles(
            headcount=100, current_microsoft_annual=D("0"),
            required_outcome_ids=frozenset({A}), current_capability_outcome_ids=frozenset({A}),
            candidates=candidates, third_party_products=[],
            cap_headroom_by_reference={"Business": seats_left})
        return {b.sku_reference: b for b in res}

    # 50 seats left for a 100-person persona: Business stays the recommendation,
    # 50 over the cap — the caller offers a split, never a silent swap.
    by = run(50)
    assert by["Business"].recommended is True and by["Business"].cap_limited is False
    assert by["Business"].over_cap_by == 50 and by["Business"].cap_headroom == 50
    # Ample seats: recommended, not over.
    by = run(300)
    assert by["Business"].recommended is True and by["Business"].over_cap_by == 0
    # No seats left: nothing to split, so it is cap-limited and Enterprise wins.
    by = run(0)
    assert by["Business"].cap_limited is True and by["Business"].recommended is False
    assert by["Enterprise"].recommended is True and by["Enterprise"].over_cap_by == 0


def test_analyze_bundles_net_increase_still_shows_added_outcomes():
    # No third party; current MS cheap; bundle pricier but adds capabilities.
    candidates = [CandidateBundle("E5", frozenset({A, B, C}), D("50"))]
    res = analyze_bundles(
        headcount=100,
        current_microsoft_annual=D("1000"),  # they pay little today
        required_outcome_ids=frozenset({A}),
        current_capability_outcome_ids=frozenset({A}),
        candidates=candidates,
        third_party_products=[],
    )
    b = res[0]
    # target 5000 > current 1000 -> positive delta (net cost increase), shown honestly
    assert b.delta_annual == D("4000.00")
    # but new capabilities B and C surface as the upside
    assert set(b.added_outcome_ids) == {B, C}
    # net increase with no no-gap-priced... it still covers required A (no gap)
    assert b.covers_all_required is True


def test_offset_credit_is_price_per_user_times_headcount():
    """Section 6.3a, D32: each displacing persona is credited its headcount × the
    tool's price per user, with no cap at the tool's seats. Two personas (1000 +
    250) both hold and displace a tool with 1000 seats at $43/seat: they are
    credited 1000 × 43 and 250 × 43 — $6,750 more than the invoice, the 250
    short seats Review names."""
    base = Persona(id="base", name="Baseline", headcount=1000)
    ctr = Persona(id="ctr", name="Contractor", headcount=250)
    jamf = ThirdPartyProduct(
        id="jamf", name="JAMF", annual_cost=D("43000"), covered_count=1000,
        delivered_outcome_ids=frozenset({ENDPOINT}),
    )
    s1 = PersonaScenario(id="s1", persona_id="base", target_sku_reference="E5",
                         target_unit_price_annual=D("0"),
                         target_covered_outcome_ids=frozenset({ENDPOINT}))
    s2 = PersonaScenario(id="s2", persona_id="ctr", target_sku_reference="BP",
                         target_unit_price_annual=D("0"),
                         target_covered_outcome_ids=frozenset({ENDPOINT}))
    res = compute(_engagement([base, ctr], [jamf], [s1, s2]))

    freed = res.rollup.freed_third_party[0]
    assert freed.credited_annual == D("53750.00")
    by_scen = {r.scenario_id: r for r in res.scenarios}
    assert by_scen["s1"].offsets[0].credited_units == D("1000")
    assert by_scen["s2"].offsets[0].credited_units == D("250")
    assert by_scen["s1"].offsets[0].credited_offset_annual == D("43000.00")
    assert by_scen["s2"].offsets[0].credited_offset_annual == D("10750.00")
    # Everyone holding it moves off, so nothing remains.
    assert res.dispositions[0].residual_count == 0
    # The bridge identity holds.
    r = res.rollup
    assert r.net_tco_delta_annual == (
        r.target_microsoft_annual - r.existing_microsoft_annual
        - r.existing_third_party_annual
    )


def test_freed_credit_splits_redundant_today_vs_move_unlocked():
    """The already-covered credit splits into the quick-win portion (seats whose
    CURRENT licensing already duplicates the tool — 'free today') and what the
    move unlocks, so a readout's 'free today' line reconciles exactly with the
    Quick Wins total. Okta covers 1250; 1000 Baseline seats hold covering
    licenses today (quick win), the 250 Contractor seats only displace via the
    move: $172,000 today + $43,000 move-unlocked = $215,000 credited."""
    base = Persona(id="base", name="Baseline", headcount=1000)
    ctr = Persona(id="ctr", name="Contractor", headcount=250)
    lic = CurrentLicenseLine(
        quantity_assigned=1000, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("base",),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("215000"), covered_count=1250,
        delivered_outcome_ids=frozenset({IDENTITY}),
    )
    s1 = PersonaScenario(id="s1", persona_id="base", target_sku_reference="E5",
                         target_unit_price_annual=D("0"),
                         target_covered_outcome_ids=frozenset({IDENTITY}))
    s2 = PersonaScenario(id="s2", persona_id="ctr", target_sku_reference="BP",
                         target_unit_price_annual=D("0"),
                         target_covered_outcome_ids=frozenset({IDENTITY}))
    res = compute(Engagement(
        id="e", personas=[base, ctr], third_party_products=[okta],
        scenarios=[s1, s2], current_licenses=[lic],
    ))
    r = res.rollup
    assert r.quick_win_savings_annual == D("172000.00")  # 1000 × $172
    freed = r.freed_third_party[0]
    assert freed.already_covered is True
    assert freed.credited_annual == D("215000.00")
    # 'Free today' on the bridge == the Quick Wins total, to the cent.
    assert freed.redundant_today_annual == r.quick_win_savings_annual
    assert freed.move_unlocked_annual == D("43000.00")
    assert freed.redundant_today_annual + freed.move_unlocked_annual == freed.credited_annual


def test_unchanged_tool_carries_its_full_cost_as_residual():
    """A tool the move doesn't touch is not $0: the customer keeps paying it.
    Unchanged dispositions carry covered_count × per_unit as residual cost and
    the rollup's residual total includes them."""
    kw = Persona(id="kw", name="KW", headcount=100)
    snowflake = ThirdPartyProduct(
        id="snow", name="Snowflake", annual_cost=D("50000"), covered_count=100,
        delivered_outcome_ids=frozenset({EMAIL_SEC}),  # target doesn't cover it
    )
    s = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E5",
                        target_unit_price_annual=D("0"),
                        target_covered_outcome_ids=frozenset({IDENTITY}))
    res = compute(_engagement([kw], [snowflake], [s]))
    d = res.dispositions[0]
    assert d.disposition == Disposition.UNCHANGED
    assert d.residual_annual_cost == D("50000.00")
    assert res.rollup.residual_third_party_cost_annual == D("50000.00")


def test_headline_decomposition_never_double_counts_quick_wins():
    """Section 6.8a: the headline splits into 'retire today' (quick wins) and
    the moves' OWN value, reconciling exactly to the end-state net delta:
    net = move_incremental − freed_redundant_today. Per persona likewise."""
    base = Persona(id="base", name="Baseline", headcount=1000)
    ctr = Persona(id="ctr", name="Contractor", headcount=250)
    lic = CurrentLicenseLine(
        quantity_assigned=1000, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("base",),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("215000"), covered_count=1250,
        delivered_outcome_ids=frozenset({IDENTITY}),
    )
    s1 = PersonaScenario(id="s1", persona_id="base", target_sku_reference="E5",
                         target_unit_price_annual=D("600"),
                         target_covered_outcome_ids=frozenset({IDENTITY}))
    s2 = PersonaScenario(id="s2", persona_id="ctr", target_sku_reference="BP",
                         target_unit_price_annual=D("264"),
                         target_covered_outcome_ids=frozenset({IDENTITY}))
    res = compute(Engagement(
        id="e", personas=[base, ctr], third_party_products=[okta],
        scenarios=[s1, s2], current_licenses=[lic],
    ))
    r = res.rollup
    assert r.freed_redundant_today_annual == D("172000.00")  # == quick wins here
    assert r.move_incremental_delta_annual == _round2(
        r.net_tco_delta_annual + r.freed_redundant_today_annual)
    # Per persona: delta + its own redundant-today credit = its move value.
    for s in res.scenarios:
        today = sum(o.redundant_today_annual for o in s.offsets)
        assert s.move_incremental_delta_annual == _round2(s.delta_annual + today)


def _round2(v):
    return v.quantize(D("0.01"))


def test_displacement_respects_third_party_persona_tags():
    """A tool tagged to only one persona must credit only that persona's move —
    not any persona whose target happens to cover the tool's outcomes. Slack
    (tagged Baseline, 1000 seats, delivers chat) with BOTH E5 and BP covering
    chat: all $24k goes to Baseline, $0 to the Contractor who never held it."""
    base = Persona(id="base", name="Baseline", headcount=1000)
    ctr = Persona(id="ctr", name="Contractor", headcount=250)
    slack = ThirdPartyProduct(
        id="slack", name="Slack", annual_cost=D("24000"), covered_count=1000,
        delivered_outcome_ids=frozenset({EMAIL_SEC}),
        persona_ids=frozenset({"base"}),                 # tagged to Baseline only
    )
    s1 = PersonaScenario(id="s1", persona_id="base", target_sku_reference="E5",
                         target_unit_price_annual=D("0"),
                         target_covered_outcome_ids=frozenset({EMAIL_SEC}))
    s2 = PersonaScenario(id="s2", persona_id="ctr", target_sku_reference="BP",
                         target_unit_price_annual=D("0"),
                         target_covered_outcome_ids=frozenset({EMAIL_SEC}))  # also covers it
    res = compute(_engagement([base, ctr], [slack], [s1, s2]))
    by = {r.scenario_id: r for r in res.scenarios}
    # Baseline gets the full credit; the Contractor gets nothing.
    assert by["s1"].offsets[0].credited_offset_annual == D("24000.00")
    assert by["s2"].offsets == []
    # An untagged tool is every persona's, each at the price per user (D32):
    # $24,000 / 1000 seats = $24 × 1000 and × 250.
    slack_org = replace(slack, persona_ids=frozenset())
    res2 = compute(_engagement([base, ctr], [slack_org], [s1, s2]))
    by2 = {r.scenario_id: r for r in res2.scenarios}
    assert by2["s1"].offsets[0].credited_offset_annual == D("24000.00")
    assert by2["s2"].offsets[0].credited_offset_annual == D("6000.00")


def test_move_of_untagging_persona_does_not_retire_others_tool():
    """A tool tagged to Baseline is NOT displaced when only the Contractor moves —
    the Contractor doesn't hold it, so it stays Unchanged with its full carrying
    cost, instead of being falsely credited as reduced."""
    base = Persona(id="base", name="Baseline", headcount=1000)
    ctr = Persona(id="ctr", name="Contractor", headcount=250)
    slack = ThirdPartyProduct(
        id="slack", name="Slack", annual_cost=D("24000"), covered_count=1000,
        delivered_outcome_ids=frozenset({EMAIL_SEC}), persona_ids=frozenset({"base"}),
    )
    # Only the Contractor is in scope; Baseline stays put.
    s2 = PersonaScenario(id="s2", persona_id="ctr", target_sku_reference="BP",
                         target_unit_price_annual=D("0"),
                         target_covered_outcome_ids=frozenset({EMAIL_SEC}))
    res = compute(_engagement([base, ctr], [slack], [s2]))
    d = res.dispositions[0]
    assert d.disposition == Disposition.UNCHANGED
    assert d.residual_annual_cost == D("24000.00")


def test_quick_win_requires_same_persona_holds_covering_license():
    """A tool is redundant TODAY only where the SAME persona both uses it and
    holds covering licensing (6.3a). Okta used by Contractors (no license) is
    NOT a quick win just because Sales holds a covering E3 — retiring it would
    strand the Contractors who actually use it."""
    sales = Persona(id="sales", name="Sales", headcount=100)
    ctr = Persona(id="ctr", name="Contractor", headcount=50)
    e3 = CurrentLicenseLine(
        quantity_assigned=100, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("sales",),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("25000"), covered_count=50,
        delivered_outcome_ids=frozenset({IDENTITY}), persona_ids=frozenset({"ctr"}),
    )
    res = compute(Engagement(
        id="e", personas=[sales, ctr], third_party_products=[okta],
        scenarios=[], current_licenses=[e3],
    ))
    assert res.rollup.quick_wins == []
    assert res.rollup.quick_win_savings_annual == D("0.00")


def test_untagged_per_user_line_credits_only_its_assigned_seats():
    """An UNTAGGED per-user line is unattributed, not universal: 46 org-wide E3
    seats cannot make 3,150 tool users redundant today. The credit is capped at
    the seats on the line (ENGINE_SPEC 6.10)."""
    ops = Persona(id="ops", name="Operations", headcount=2518)
    cor = Persona(id="cor", name="Corporate", headcount=632)
    # Office 365 E3 covers SSO but NOT MFA/Conditional Access -> not a covering line.
    o365 = CurrentLicenseLine(
        quantity_assigned=2518, unit_price_paid_annual=D("327.60"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("ops",),
    )
    # 46 seats of a SKU that does cover it, entered org-wide (untagged, per-user).
    m365e3 = CurrentLicenseLine(
        quantity_assigned=46, unit_price_paid_annual=D("491.40"),
        covered_outcome_ids=frozenset({IDENTITY, MFA}), persona_ids=(),
    )
    okta_mfa = ThirdPartyProduct(
        id="okta-mfa", name="Okta (MFA)", annual_cost=D("211100.90"),
        covered_count=3150, delivered_outcome_ids=frozenset({MFA}),
        persona_ids=frozenset({"ops", "cor"}),
    )
    res = compute(Engagement(
        id="e", personas=[ops, cor], third_party_products=[okta_mfa],
        scenarios=[], current_licenses=[o365, m365e3],
    ))
    q = res.rollup.quick_wins[0]
    assert q.displaced_today == 46            # the 46 entitled seats, not 3150
    assert q.residual_today == 3104
    # 46 x (211100.90 / 3150) = 3082.74 — not the whole $211k.
    assert q.credited_annual == D("3082.74")


def test_tenant_wide_line_covers_every_user_it_applies_to():
    """A TenantWide line is a tenant-level entitlement: it covers the whole
    population it applies to, whatever seat count the line carries."""
    ops = Persona(id="ops", name="Operations", headcount=2518)
    cor = Persona(id="cor", name="Corporate", headcount=632)
    entra = CurrentLicenseLine(
        quantity_assigned=46, unit_price_paid_annual=D("72.00"),
        covered_outcome_ids=frozenset({IDENTITY, MFA}), persona_ids=(),
        coverage_scope=CoverageScope.TENANT_WIDE,
    )
    okta_mfa = ThirdPartyProduct(
        id="okta-mfa", name="Okta (MFA)", annual_cost=D("211100.90"),
        covered_count=3150, delivered_outcome_ids=frozenset({MFA}),
        persona_ids=frozenset({"ops", "cor"}),
    )
    res = compute(Engagement(
        id="e", personas=[ops, cor], third_party_products=[okta_mfa],
        scenarios=[], current_licenses=[entra],
    ))
    q = res.rollup.quick_wins[0]
    assert q.displaced_today == 3150          # 2518 + 632, the full population
    assert q.credited_annual == D("211100.90")


def test_untagged_per_user_pool_fills_unmet_need_once():
    """The unattributed seats are ONE pool, not a per-persona allowance: A's own
    line covers all 500 of A (its 400 seats never move the number), and 100
    untagged seats cover 100 of B."""
    a = Persona(id="a", name="A", headcount=500)
    b = Persona(id="b", name="B", headcount=500)
    tagged_a = CurrentLicenseLine(
        quantity_assigned=400, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("a",),
    )
    pool = CurrentLicenseLine(
        quantity_assigned=100, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=(),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("100000"), covered_count=1000,
        delivered_outcome_ids=frozenset({IDENTITY}),
        persona_ids=frozenset({"a", "b"}),
    )
    res = compute(Engagement(
        id="e", personas=[a, b], third_party_products=[okta],
        scenarios=[], current_licenses=[tagged_a, pool],
    ))
    q = res.rollup.quick_wins[0]
    assert q.displaced_today == 600           # all of A + 100 from the untagged pool
    assert q.residual_today == 400


def test_tenant_wide_untagged_tool_uses_the_population_not_the_seat_count():
    """For an UNTAGGED tool the covering population is each line's entitled
    seats — a tenant-wide line contributes the whole headcount it applies to,
    a per-user line only its assigned seats."""
    kw = Persona(id="kw", name="All Employees", headcount=250)
    tenant = CurrentLicenseLine(
        quantity_assigned=10, unit_price_paid_annual=D("72.00"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=(),
        coverage_scope=CoverageScope.TENANT_WIDE,
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("45000"), covered_count=250,
        delivered_outcome_ids=frozenset({IDENTITY}),
    )
    res = compute(Engagement(
        id="e", personas=[kw], third_party_products=[okta],
        scenarios=[], current_licenses=[tenant],
    ))
    assert res.rollup.quick_wins[0].displaced_today == 250

    per_user = replace(tenant, coverage_scope=CoverageScope.PER_USER)
    res2 = compute(Engagement(
        id="e", personas=[kw], third_party_products=[okta],
        scenarios=[], current_licenses=[per_user],
    ))
    assert res2.rollup.quick_wins[0].displaced_today == 10


def test_a_line_tagged_to_several_personas_covers_each_in_full():
    """A tagged line covers the personas it is given to, as their cost does (D32):
    everyone in both, once each. Its 25 seats don't cap it; Review flags them."""
    p1 = Persona(id="p1", name="P1", headcount=100)
    p2 = Persona(id="p2", name="P2", headcount=50)
    shared = CurrentLicenseLine(
        quantity_assigned=25, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("p1", "p2"),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("15000"), covered_count=150,
        delivered_outcome_ids=frozenset({IDENTITY}),
        persona_ids=frozenset({"p1", "p2"}),
    )
    res = compute(Engagement(
        id="e", personas=[p1, p2], third_party_products=[okta],
        scenarios=[], current_licenses=[shared],
    ))
    q = res.rollup.quick_wins[0]
    assert q.displaced_today == 150           # 100 + 50, not the 25 seats
    assert q.credited_annual == D("15000.00")  # 150 x (15000 / 150)


def test_dedicated_seats_are_allocated_before_an_org_wide_pool():
    """A persona's own tagged line covers it before the unattributed org-wide pool
    is drawn on, so the pool is left for the personas that have nothing of their
    own: all 500 of A, then 100 of B, whatever the input order."""
    a = Persona(id="a", name="A", headcount=500)
    b = Persona(id="b", name="B", headcount=500)
    dedicated = CurrentLicenseLine(
        quantity_assigned=400, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("a",),
    )
    org_wide = CurrentLicenseLine(
        quantity_assigned=100, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=(),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("100000"), covered_count=1000,
        delivered_outcome_ids=frozenset({IDENTITY}),
        persona_ids=frozenset({"a", "b"}),
    )
    for lines in ([dedicated, org_wide], [org_wide, dedicated]):  # order must not matter
        res = compute(Engagement(
            id="e", personas=[a, b], third_party_products=[okta],
            scenarios=[], current_licenses=lines,
        ))
        q = res.rollup.quick_wins[0]
        assert q.displaced_today == 600
        assert [(c.persona_id, c.seats) for c in q.covered_by] == [("a", 500), ("b", 100)]


def test_untagged_tool_is_credited_per_persona_not_by_raw_seat_count():
    """An UNTAGGED tool is org-wide, so it is scored against the personas that
    exist — not against whatever seat count the covering lines carry. 200 seats
    held by one 100-strong persona cannot make 200 people redundant."""
    p1 = Persona(id="p1", name="P1", headcount=100)
    p2 = Persona(id="p2", name="P2", headcount=50)
    lic = CurrentLicenseLine(
        quantity_assigned=200, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("p1",),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("20000"), covered_count=200,
        delivered_outcome_ids=frozenset({IDENTITY}),
    )
    res = compute(Engagement(
        id="e", personas=[p1, p2], third_party_products=[okta],
        scenarios=[], current_licenses=[lic],
    ))
    q = res.rollup.quick_wins[0]
    # Only P1 holds covering licensing; P2 (and the 50 unmodelled seats) do not.
    assert q.displaced_today == 100
    assert q.residual_today == 100


def test_quick_win_credits_the_persona_that_holds_its_own_coverage():
    """When the tool-using persona DOES hold covering licensing, it is a real
    quick win for everyone in it, as they are priced (D32): 30 seats tagged to 50
    Contractors cover all 50 (Review asks to fix the seats or split the persona)."""
    ctr = Persona(id="ctr", name="Contractor", headcount=50)
    e3 = CurrentLicenseLine(
        quantity_assigned=30, unit_price_paid_annual=D("380"),
        covered_outcome_ids=frozenset({IDENTITY}), persona_ids=("ctr",),
    )
    okta = ThirdPartyProduct(
        id="okta", name="Okta", annual_cost=D("25000"), covered_count=50,
        delivered_outcome_ids=frozenset({IDENTITY}), persona_ids=frozenset({"ctr"}),
    )
    res = compute(Engagement(
        id="e", personas=[ctr], third_party_products=[okta],
        scenarios=[], current_licenses=[e3],
    ))
    q = res.rollup.quick_wins[0]
    assert q.displaced_today == 50
    assert q.credited_annual == D("25000.00")            # 50 × $500 per user
    assert q.residual_today == 0


_U, _T = CoverageScope.PER_USER, CoverageScope.TENANT_WIDE


@pytest.mark.parametrize("tags,scope,seats,covered", [
    # Tagged: everyone in the persona, whether seats are below, at or above it.
    (("a",), _U, 800, 1000), (("a",), _U, 1000, 1000), (("a",), _U, 1200, 1000),
    (("a",), _U, 0, 0),                       # no seats at all covers nobody
    # Untagged: exactly the seats there are, never more than the people.
    ((), _U, 800, 800), ((), _U, 1000, 1000), ((), _U, 1200, 1000), ((), _U, 46, 46),
    # Tenant-wide: everyone, whatever the seat count.
    ((), _T, 800, 1000), ((), _T, 1200, 1000), (("a",), _T, 1, 1000),
])
def test_quick_win_when_seats_and_headcount_differ(tags, scope, seats, covered):
    """ENGINE_SPEC 6.10's worked example: a $60-per-user tool, 1,000 people."""
    line = CurrentLicenseLine(
        quantity_assigned=seats, unit_price_paid_annual=D("400"), persona_ids=tags,
        coverage_scope=scope, covered_outcome_ids=frozenset({IDENTITY}))
    tool = ThirdPartyProduct(id="t", name="T", annual_cost=D("60000"), covered_count=1000,
                             delivered_outcome_ids=frozenset({IDENTITY}))
    r = compute(Engagement(
        id="e", personas=[Persona(id="a", name="A", headcount=1000)],
        third_party_products=[tool], scenarios=[], current_licenses=[line])).rollup
    assert sum(q.displaced_today for q in r.quick_wins) == covered
    assert r.quick_win_savings_annual == r.headline.run_rate_annual == D(60 * covered)


# ---------------------------------------------------------------------------
# Section 6.11 — the headline, timed by renewals
# ---------------------------------------------------------------------------

from datetime import date  # noqa: E402

from tco_engine import UnusedSeatsAnswer, start_month  # noqa: E402
from tco_engine.timing import add_months  # noqa: E402

WORKSHOP = date(2026, 10, 8)


def _timed(personas, products, scenarios, lines, *, horizon=3, ms_renewal=None,
           workshop=WORKSHOP):
    return compute(Engagement(
        id="e", personas=personas, third_party_products=products,
        scenarios=scenarios, current_licenses=lines, workshop_date=workshop,
        microsoft_renewal_date=ms_renewal, horizon_years=horizon,
    )).rollup.headline


@pytest.mark.parametrize("when,expected", [
    (date(2026, 10, 8), (0, date(2026, 10, 8), False)),    # renews at the workshop
    (date(2026, 10, 9), (1, date(2026, 10, 9), False)),    # a day later: next month
    (date(2027, 3, 5), (5, date(2027, 3, 5), False)),      # before the 8th: month 5
    (date(2027, 3, 20), (6, date(2027, 3, 20), False)),    # after the 8th: month 6
    (date(2025, 12, 1), (2, date(2026, 12, 1), False)),    # past: next anniversary
    (date(2024, 2, 29), (5, date(2027, 2, 28), False)),    # leap day rolls to the 28th
    (None, (0, None, True)),                               # missing: month-to-month
])
def test_start_month_counts_whole_months_from_the_workshop(when, expected):
    assert start_month(WORKSHOP, when) == expected


def test_add_months_clamps_to_the_month_length():
    assert add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)


def test_no_workshop_date_counts_every_amount_from_day_one():
    assert start_month(None, date(2027, 1, 1)) == (0, None, True)


def _identity_quick_win(renewal):
    """kw (100) already holds E3 covering identity; Okta ($12,000, 100 seats)
    duplicates it — a $12,000/yr quick win."""
    kw = Persona(id="kw", name="KW", headcount=100)
    e3 = CurrentLicenseLine(quantity_assigned=100, unit_price_paid_annual=D("100"),
                            persona_ids=("kw",), covered_outcome_ids=frozenset({IDENTITY}))
    okta = ThirdPartyProduct(id="okta", name="Okta", annual_cost=D("12000"),
                             covered_count=100, renewal_date=renewal,
                             delivered_outcome_ids=frozenset({IDENTITY}),
                             persona_ids=frozenset({"kw"}))
    return kw, e3, okta


def test_duplicate_spend_starts_at_the_tools_renewal():
    kw, e3, okta = _identity_quick_win("2027-04-08")      # month 6
    h = _timed([kw], [okta], [], [e3])
    assert h.horizon_months == 36
    assert h.run_rate_annual == D("12000.00")
    # 30 of 36 months: 12,000 × 30 / 12.
    assert h.duplicate_spend_amount == D("30000.00")
    assert h.consolidation_amount == D("0.00")
    assert h.overlicensing_amount == D("0.00")
    assert h.amount == D("30000.00") and h.direction == "saved"
    (item,) = h.items
    assert (item.kind, item.start_month, item.months_counted, item.date_missing) == \
        ("quick_win", 6, 30, False)


def test_a_missing_tool_renewal_is_month_to_month():
    # No date = no lock-in: the tool can go now, so all 36 months count.
    kw, e3, okta = _identity_quick_win(None)
    h = _timed([kw], [okta], [], [e3])
    assert h.duplicate_spend_amount == D("36000.00")
    (item,) = h.items
    assert (item.start_month, item.date_missing, item.timed_by) == (0, True, None)


def test_a_renewal_past_the_horizon_counts_nothing_but_is_listed():
    kw, e3, okta = _identity_quick_win("2028-01-08")      # month 15
    h = _timed([kw], [okta], [], [e3], horizon=1)          # 12 months
    # Nothing inside the horizon, but the run rate (the headline) is a saving.
    assert h.amount == D("0.00") and h.run_rate_annual == D("12000.00")
    assert h.direction == "saved"
    assert h.items[0].months_counted == 0 and h.items[0].start_month == 15
    # The full run rate is reached after the modelled year, and the ramp is empty.
    assert h.full_run_rate_month == 15
    assert [(y.year, y.amount) for y in h.years] == [(1, D("0.00"))]


def _upgrade_case(edr_renewal="2027-06-08", mail_renewal="2028-06-08", tools=True):
    """kw (100) on O365 E3 ($240/yr, covers nothing mapped) moves to E5 ($480/yr),
    which replaces an EDR tool ($6,000) and a mail-security tool ($3,000)."""
    kw = Persona(id="kw", name="KW", headcount=100)
    o365 = CurrentLicenseLine(quantity_assigned=100, unit_price_paid_annual=D("240"),
                              persona_ids=("kw",))
    products = [
        ThirdPartyProduct(id="edr", name="EDR", annual_cost=D("6000"), covered_count=100,
                          renewal_date=edr_renewal,
                          delivered_outcome_ids=frozenset({ENDPOINT}),
                          persona_ids=frozenset({"kw"})),
        ThirdPartyProduct(id="mail", name="Mail", annual_cost=D("3000"), covered_count=100,
                          renewal_date=mail_renewal,
                          delivered_outcome_ids=frozenset({EMAIL_SEC}),
                          persona_ids=frozenset({"kw"})),
    ] if tools else []
    e5 = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E5",
                         target_unit_price_annual=D("480"),
                         target_covered_outcome_ids=frozenset({ENDPOINT, EMAIL_SEC}))
    return [kw], products, [e5], [o365]


def test_a_microsoft_increase_starts_when_the_first_replaced_tool_renews():
    h = _timed(*_upgrade_case())
    by_kind = {i.kind: i for i in h.items if i.kind != "tool_credit"}
    ms = by_kind["microsoft_increase"]
    # +$24,000/yr of Microsoft from month 8 (the EDR renewal, the earlier of the two).
    assert (ms.annual_amount, ms.start_month, ms.amount) == \
        (D("-24000.00"), 8, D("-56000.00"))
    credits = {i.third_party_product_id: i for i in h.items if i.kind == "tool_credit"}
    assert (credits["edr"].start_month, credits["edr"].amount) == (8, D("14000.00"))
    assert (credits["mail"].start_month, credits["mail"].amount) == (20, D("4000.00"))
    assert h.consolidation_amount == D("-38000.00")
    assert h.run_rate_annual == D("-15000.00")
    assert h.direction == "added"


def test_a_microsoft_increase_replacing_no_tool_starts_on_day_one():
    h = _timed(*_upgrade_case(tools=False))
    (ms,) = h.items
    assert (ms.kind, ms.start_month, ms.amount) == ("microsoft_increase", 0, D("-72000.00"))


def _reduction_case(line_b_renewal=None):
    """kw (100) holds two lines ($400 and $200/yr) and moves to a $300/yr plan: a
    $30,000/yr Microsoft reduction."""
    kw = Persona(id="kw", name="KW", headcount=100)
    a = CurrentLicenseLine(id="a", quantity_assigned=100, unit_price_paid_annual=D("400"),
                           persona_ids=("kw",), renewal_date=date(2027, 1, 8))  # month 3
    b = CurrentLicenseLine(id="b", quantity_assigned=100, unit_price_paid_annual=D("200"),
                           persona_ids=("kw",), renewal_date=line_b_renewal)
    s = PersonaScenario(id="s", persona_id="kw", target_sku_reference="P",
                        target_unit_price_annual=D("300"))
    return [kw], [], [s], [a, b]


def test_a_microsoft_reduction_waits_for_the_latest_line_renewal():
    # Line b inherits the agreement's renewal (month 9), later than line a's (3).
    h = _timed(*_reduction_case(), ms_renewal=date(2027, 7, 8))
    (ms,) = h.items
    assert (ms.kind, ms.annual_amount, ms.start_month) == \
        ("microsoft_reduction", D("30000.00"), 9)
    assert ms.amount == D("67500.00") and ms.timed_by == "2027-07-08"
    assert not ms.date_missing


def test_a_reduction_with_no_agreement_date_counts_from_day_one():
    # Line a renews at month 3; line b has no date of its own and the agreement
    # none either, so b is month-to-month (month 0). The latest of the two wins.
    h = _timed(*_reduction_case())
    (ms,) = h.items
    assert (ms.start_month, ms.date_missing, ms.amount) == (3, False, D("82500.00"))


def test_a_reduction_with_no_date_anywhere_counts_from_day_one():
    personas, products, scenarios, (a, b) = _reduction_case()
    h = _timed(personas, products, scenarios, [replace(a, renewal_date=None), b])
    (ms,) = h.items
    assert (ms.start_month, ms.date_missing, ms.amount) == (0, True, D("90000.00"))


def test_a_lines_own_renewal_overrides_the_agreement():
    h = _timed(*_reduction_case(line_b_renewal=date(2026, 12, 8)),
               ms_renewal=date(2027, 7, 8))
    # a: month 3, b: month 2 (its own date wins over the agreement's month 9).
    assert h.items[0].start_month == 3


def test_out_of_scope_moves_are_not_in_the_headline():
    personas, products, scenarios, lines = _upgrade_case()
    scenarios = [replace(scenarios[0], in_scope=False)]
    h = _timed(personas, products, scenarios, lines)
    assert h.items == [] and h.amount == D("0.00")


def test_overlicensing_counts_only_seats_confirmed_not_needed():
    lines = [
        CurrentLicenseLine(id="l1", sku_reference="E3", quantity_purchased=120,
                           quantity_assigned=100, unit_price_paid_annual=D("240"),
                           unused_seats_answer=UnusedSeatsAnswer.NOT_NEEDED),
        CurrentLicenseLine(id="l2", sku_reference="F3", quantity_purchased=50,
                           quantity_assigned=40, unit_price_paid_annual=D("100"),
                           unused_seats_answer=UnusedSeatsAnswer.INTENDED),
        CurrentLicenseLine(id="l3", sku_reference="BP", quantity_purchased=30,
                           quantity_assigned=30, unit_price_paid_annual=D("264")),
        CurrentLicenseLine(id="l4", sku_reference="E5", quantity_purchased=15,
                           quantity_assigned=10, unit_price_paid_annual=D("100")),
    ]
    h = _timed([], [], [], lines, ms_renewal=date(2027, 4, 8))   # month 6
    # Only l1: 20 seats × $240 = $4,800/yr for 30 of 36 months.
    assert h.overlicensing_amount == D("12000.00") and h.amount == D("12000.00")
    (item,) = h.items
    assert (item.kind, item.license_id, item.start_month) == ("unused_seats", "l1", 6)
    listed = {u.license_id: (u.unused_seats, u.annual_value, u.answer)
              for u in h.unused_seat_lines}
    # Intended and unanswered seats are shown, never counted; l3 has none unused.
    assert listed == {"l1": (20, D("4800.00"), "NotNeeded"),
                      "l2": (10, D("1000.00"), "Intended"),
                      "l4": (5, D("500.00"), None)}


def test_timed_headline_equals_run_rate_when_everything_renews_at_the_workshop():
    """With every date at the workshop, nothing waits: the headline is the untimed
    total opportunity (quick wins − move value) × the horizon."""
    kw, e3, okta = _identity_quick_win(WORKSHOP.isoformat())
    edr = ThirdPartyProduct(id="edr", name="EDR", annual_cost=D("6000"), covered_count=100,
                            renewal_date=WORKSHOP.isoformat(),
                            delivered_outcome_ids=frozenset({ENDPOINT}),
                            persona_ids=frozenset({"kw"}))
    s = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E5",
                        target_unit_price_annual=D("150"),
                        target_covered_outcome_ids=frozenset({IDENTITY, ENDPOINT}))
    res = compute(Engagement(id="e", personas=[kw], third_party_products=[okta, edr],
                             scenarios=[s], current_licenses=[e3],
                             workshop_date=WORKSHOP, microsoft_renewal_date=WORKSHOP))
    r, h = res.rollup, res.rollup.headline
    untimed = r.quick_win_savings_annual - r.move_incremental_delta_annual
    assert h.run_rate_annual == untimed
    assert h.amount == untimed * 3
    assert h.duplicate_spend_amount == r.quick_win_savings_annual * 3


def test_a_microsoft_increase_is_not_pulled_forward_by_a_quick_win():
    """A duplicate tool the CURRENT licensing already covers retires without the
    move, so its earlier renewal must not start the upgrade's added cost."""
    kw, e3, okta = _identity_quick_win("2026-12-08")          # quick win, month 2
    edr = ThirdPartyProduct(id="edr", name="EDR", annual_cost=D("6000"), covered_count=100,
                            renewal_date="2027-06-08",          # month 8
                            delivered_outcome_ids=frozenset({ENDPOINT}),
                            persona_ids=frozenset({"kw"}))
    e5 = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E5",
                         target_unit_price_annual=D("400"),
                         target_covered_outcome_ids=frozenset({IDENTITY, ENDPOINT}))
    h = _timed([kw], [okta, edr], [e5], [e3])
    ms = next(i for i in h.items if i.kind == "microsoft_increase")
    assert ms.start_month == 8 and ms.annual_amount == D("-30000.00")


def test_a_microsoft_increase_whose_move_retires_only_quick_wins_starts_on_day_one():
    kw, e3, okta = _identity_quick_win("2027-06-08")
    e5 = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E5",
                         target_unit_price_annual=D("400"),
                         target_covered_outcome_ids=frozenset({IDENTITY}))
    h = _timed([kw], [okta], [e5], [e3])
    ms = next(i for i in h.items if i.kind == "microsoft_increase")
    assert ms.start_month == 0


# ---- The run rate leads; the ramp follows (6.11) ----

def test_the_run_rate_and_each_sub_line_per_year():
    h = _timed(*_upgrade_case())
    # EDR +6,000 and mail +3,000 retired, Microsoft +24,000: −15,000 a year.
    assert h.run_rate_annual == D("-15000.00") and h.direction == "added"
    assert (h.duplicate_spend_annual, h.consolidation_annual, h.overlicensing_annual) == \
        (D("0.00"), D("-15000.00"), D("0.00"))


def test_the_ramp_splits_the_horizon_total_into_years():
    h = _timed(*_upgrade_case())
    # Year 1: EDR 4 months (2,000), Microsoft 4 months (−8,000).
    # Year 2: EDR 6,000, mail 4 months (1,000), Microsoft −24,000.
    # Year 3: the full run rate, −15,000.
    assert [(y.year, y.amount, y.cumulative) for y in h.years] == [
        (1, D("-6000.00"), D("-6000.00")),
        (2, D("-17000.00"), D("-23000.00")),
        (3, D("-15000.00"), D("-38000.00")),
    ]
    assert h.years[-1].cumulative == h.amount
    assert h.full_run_rate_month == 20                    # the mail tool's renewal


def test_ramp_years_reconcile_to_the_cent():
    # 1,000/yr from month 1: 35 months = 2,916.67. Rounding each year on its own
    # would give 916.67 + 1,000 + 1,000 = 2,916.67 here, but the cumulative rule
    # guarantees it for every amount.
    kw, e3, okta = _identity_quick_win("2026-11-08")       # month 1
    okta = replace(okta, annual_cost=D("1000"))
    h = _timed([kw], [okta], [], [e3])
    assert h.amount == D("2916.67")
    assert [y.amount for y in h.years] == [D("916.67"), D("1000.00"), D("1000.00")]
    assert sum(y.amount for y in h.years) == h.amount


def test_with_no_dates_the_horizon_total_is_the_run_rate_times_the_years():
    kw, e3, okta = _identity_quick_win(None)
    edr = ThirdPartyProduct(id="edr", name="EDR", annual_cost=D("6000"), covered_count=100,
                            delivered_outcome_ids=frozenset({ENDPOINT}),
                            persona_ids=frozenset({"kw"}))
    s = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E5",
                        target_unit_price_annual=D("150"),
                        target_covered_outcome_ids=frozenset({IDENTITY, ENDPOINT}))
    h = _timed([kw], [okta, edr], [s], [e3])
    assert h.full_run_rate_month == 0
    assert h.amount == h.run_rate_annual * 3
    assert all(y.amount == h.run_rate_annual for y in h.years)
    assert all(i.date_missing for i in h.items)


def test_an_empty_headline_has_no_run_rate_month():
    h = _timed([], [], [], [])
    assert h.run_rate_annual == D("0.00") and h.direction == "none"
    assert h.full_run_rate_month is None
    assert [y.amount for y in h.years] == [D("0.00")] * 3


# ---- The headline figure and savings shares (ENGINE_SPEC 6.11) ---------------

def test_headline_figure_is_the_run_rate_over_the_horizon():
    h = _timed(*_upgrade_case())
    # −15,000 a year at full rate × 3 years; the timing lands only −38,000 inside
    # the horizon (the ramp), and the headline figure is never that.
    assert h.run_rate_horizon_amount == D("-45000.00")
    assert h.amount == D("-38000.00")
    assert h.savings_shares == {}                          # nothing is a saving


def test_savings_shares_are_of_the_savings_never_the_net():
    from tco_engine.timing import savings_shares
    # Every sub-line a saving: shares of the total, summing to 100.
    assert savings_shares({"duplicate_spend": D("789000"), "consolidation": D("82680"),
                           "overlicensing": D("0")}) == {"duplicate_spend": 91, "consolidation": 9}
    # A cost sub-line has no share; the savings split the 100 between them.
    assert savings_shares({"duplicate_spend": D("46725"), "consolidation": D("-107175"),
                           "overlicensing": D("13800")}) == {"duplicate_spend": 77, "overlicensing": 23}
    # Thirds round by largest remainder, ties to the earlier sub-line.
    assert savings_shares({"duplicate_spend": D("1"), "consolidation": D("1"),
                           "overlicensing": D("1")}) == {"duplicate_spend": 34, "consolidation": 33,
                                                         "overlicensing": 33}
    assert savings_shares({"duplicate_spend": D("0"), "consolidation": D("-5"),
                           "overlicensing": D("0")}) == {}


# ----- Who the covered population is (Section 6.4a) -----

def _population_case(covered_count):
    """Three personas hold an EDR tool: one moves to a plan that covers it, one to
    a plan that misses it, one has its plan set out of scope; a fourth has none."""
    personas = [
        Persona(id="office", name="Office", headcount=300),
        Persona(id="plant", name="Plant", headcount=26),
        Persona(id="lab", name="Lab", headcount=10),
        Persona(id="new", name="New hires", headcount=4),
    ]
    edr = ThirdPartyProduct(
        id="edr", name="EDR tool", annual_cost=D(covered_count * 100),
        covered_count=covered_count, delivered_outcome_ids=frozenset({ENDPOINT, IDENTITY}),
    )
    scenarios = [
        PersonaScenario(id="s-office", persona_id="office", target_sku_reference="Full",
                        target_unit_price_annual=D("400"),
                        target_covered_outcome_ids=frozenset({ENDPOINT, IDENTITY})),
        PersonaScenario(id="s-plant", persona_id="plant", target_sku_reference="Lite",
                        target_unit_price_annual=D("120"),
                        target_covered_outcome_ids=frozenset({IDENTITY})),
        PersonaScenario(id="s-lab", persona_id="lab", target_sku_reference="Full",
                        target_unit_price_annual=D("400"), in_scope=False,
                        target_covered_outcome_ids=frozenset({ENDPOINT, IDENTITY})),
    ]
    return compute(_engagement(personas, [edr], scenarios)).dispositions[0]


def test_population_traces_the_residual_to_personas_and_uncounted_people():
    d = _population_case(390)
    by = {p.persona_id: p for p in d.population}
    assert by["office"].status == "Replaced"
    assert by["plant"].status == "PlanGap"
    assert by["plant"].missing_outcome_ids == (ENDPOINT,)
    assert by["lab"].status == "OutOfScope"
    assert by["new"].status == "NoPlan"
    # 390 users, 340 in the personas holding it → 50 the personas don't account for.
    assert d.unassigned_count == 50
    # Reconciles exactly with the residual: 26 + 10 + 4 + 50 = 90 = 390 − 300.
    left = sum(p.headcount for p in d.population if p.status != "Replaced")
    assert left + d.unassigned_count == d.covered_count - d.displaced_users == d.residual_count == 90


def test_population_unassigned_goes_negative_when_tool_counts_fewer_users():
    d = _population_case(320)
    assert d.unassigned_count == -20
    # Fewer seats than people is priced per user (D32): what stays is the 40
    # people no move retires it for, each at the price per user.
    left = sum(p.headcount for p in d.population if p.status != "Replaced")
    assert d.residual_count == left == 40
    assert d.residual_annual_cost == 40 * d.per_unit_annual_cost


def test_population_lists_only_the_personas_a_tagged_tool_applies_to():
    personas = [Persona(id="a", name="A", headcount=10), Persona(id="b", name="B", headcount=5)]
    tool = ThirdPartyProduct(id="t", name="T", annual_cost=D("1000"), covered_count=10,
                             delivered_outcome_ids=frozenset({ENDPOINT}),
                             persona_ids=frozenset({"a"}))
    d = compute(_engagement(personas, [tool], [])).dispositions[0]
    assert [(p.persona_id, p.status) for p in d.population] == [("a", "NoPlan")]
    assert d.unassigned_count == 0


# ----- Quick wins: who already has it, through what (Section 6.10 covered_by) -----

def test_quick_win_reports_which_licence_covers_which_persona():
    """Office is covered in full by its own licence, Plant by a tenant-wide line, and
    an untagged pool covers part of Field, which has neither. covered_by names each
    grant, and its seats add up to displaced_today."""
    office = Persona(id="office", name="Office", headcount=300)
    plant = Persona(id="plant", name="Plant", headcount=26)
    field = Persona(id="field", name="Field", headcount=80)
    tool = ThirdPartyProduct(id="mail", name="Mail filter", annual_cost=D("40600"),
                             covered_count=406, delivered_outcome_ids=frozenset({EMAIL_SEC}))
    lines = [
        CurrentLicenseLine(quantity_assigned=280, unit_price_paid_annual=D("264"),
                           sku_reference="Business Premium", persona_ids=("office",),
                           covered_outcome_ids=frozenset({EMAIL_SEC})),
        CurrentLicenseLine(quantity_assigned=50, unit_price_paid_annual=D("432"),
                           sku_reference="E3", covered_outcome_ids=frozenset({EMAIL_SEC})),
        CurrentLicenseLine(quantity_assigned=1, unit_price_paid_annual=D("0"),
                           sku_reference="Tenant filter", persona_ids=("plant",),
                           coverage_scope=CoverageScope.TENANT_WIDE,
                           covered_outcome_ids=frozenset({EMAIL_SEC})),
    ]
    eng = Engagement(id="e", personas=[office, plant, field], third_party_products=[tool],
                     scenarios=[], current_licenses=lines)
    q = compute(eng).rollup.quick_wins[0]
    got = sorted((c.persona_name, c.sku_reference, c.seats) for c in q.covered_by)
    assert got == [("Field", "E3", 50), ("Office", "Business Premium", 300),
                   ("Plant", "Tenant filter", 26)]
    assert sum(c.seats for c in q.covered_by) == q.displaced_today == 376


def test_population_summary_for_the_keep_or_retire_question():
    """6.4a summed: a 500-seat tool held by one 450-person persona that moves. The
    50 left are seats beyond our headcount, so the question is over-licensing."""
    kw = Persona(id="kw", name="KW", headcount=450)
    okta = ThirdPartyProduct(id="okta", name="Okta", annual_cost=D("50000"), covered_count=500,
                             delivered_outcome_ids=frozenset({IDENTITY}), persona_ids=frozenset({"kw"}))
    sc = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E5",
                         target_unit_price_annual=D("0"), target_covered_outcome_ids=frozenset({IDENTITY}))
    [d] = compute(Engagement(id="e", personas=[kw], third_party_products=[okta],
                             scenarios=[sc])).dispositions
    assert d.uncovered_count == 50 and d.uncovered_annual == D("5000.00")   # 50 × $100
    assert d.replaced_count == 450 and d.remaining_persona_count == 0
    assert d.held_count == 450 and d.over_licensed_only


def test_practice_services_are_target_cost_but_never_microsoft():
    """ENGINE_SPEC 6.2 / GUIDED_PLAN G13."""
    e = Engagement(id="e", personas=[Persona(id="p", name="P", headcount=10)], scenarios=[
        PersonaScenario(id="s", persona_id="p", target_sku_reference="E5",
                        target_unit_price_annual=D("100"), services_unit_price_annual=D("50"))])
    r = compute(e)
    s = r.scenarios[0]
    assert s.target_spend_annual == D("1500.00") and s.target_services_annual == D("500.00")
    assert r.rollup.target_microsoft_annual == D("1000.00")
    assert r.rollup.target_services_annual == D("500.00")
    assert r.rollup.msft_uplift_annual == D("1000.00")
    assert r.rollup.net_tco_delta_annual == (r.rollup.target_microsoft_annual + r.rollup.target_services_annual
                                             - r.rollup.existing_microsoft_annual
                                             - r.rollup.existing_third_party_annual)


# ---- Price per user (ENGINE_SPEC 6.0a worked example, D32) -------------------

def _okta(seats, *, extra_go=False):
    kw = Persona(id="kw", name="Knowledge Workers", headcount=450)
    okta = ThirdPartyProduct(id="okta", name="Okta", annual_cost=D("50000"),
                             covered_count=seats, extra_seats_go=extra_go,
                             delivered_outcome_ids=frozenset({IDENTITY}),
                             persona_ids=frozenset({"kw"}))
    s = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E3",
                        target_unit_price_annual=D("0"),
                        target_covered_outcome_ids=frozenset({IDENTITY}))
    return compute(_engagement([kw], [okta], [s]))


def test_extra_seats_kept_when_unanswered():
    res = _okta(500)
    sc, d, r = res.scenarios[0], res.dispositions[0], res.rollup
    assert d.per_unit_annual_cost == D("100")
    assert sc.offsets[0].credited_offset_annual == D("45000.00")
    assert (d.disposition, d.residual_count, d.residual_annual_cost) == (
        Disposition.PARTIALLY_REDUCED, 50, D("5000.00"))
    assert r.extra_seats_retired == [] and r.extra_seats_retired_annual == 0
    assert r.net_tco_delta_annual == D("-45000.00")


def test_extra_seats_retired_is_its_own_line_and_never_moves_the_price():
    res = _okta(500, extra_go=True)
    sc, d, r = res.scenarios[0], res.dispositions[0], res.rollup
    # The persona's share is unchanged: the answer never moves the price per user.
    assert d.per_unit_annual_cost == D("100")
    assert sc.offsets[0].credited_offset_annual == D("45000.00")
    assert sc.delta_annual == D("-45000.00")
    assert d.disposition == Disposition.FULLY_ELIMINATED and d.residual_count == 0
    (x,) = r.extra_seats_retired
    assert (x.seats, x.annual) == (50, D("5000.00"))
    assert r.extra_seats_retired_annual == D("5000.00")
    assert r.net_tco_delta_annual == D("-50000.00")
    assert r.net_tco_delta_annual == (r.target_microsoft_annual - r.existing_microsoft_annual
                                      - r.existing_third_party_annual
                                      - r.extra_seats_retired_annual)
    items = {i.item_key: i for i in r.headline.items}
    assert items["extra:okta"].kind == "extra_seats"
    assert items["extra:okta"].annual_amount == D("5000.00")
    assert r.headline.run_rate_annual == D("50000.00")


def test_extra_seats_stay_while_any_holder_stays():
    a = Persona(id="a", name="A", headcount=300)
    b = Persona(id="b", name="B", headcount=150)
    okta = ThirdPartyProduct(id="okta", name="Okta", annual_cost=D("50000"),
                             covered_count=500, extra_seats_go=True,
                             delivered_outcome_ids=frozenset({IDENTITY}))
    s = PersonaScenario(id="s", persona_id="a", target_sku_reference="E3",
                        target_unit_price_annual=D("0"),
                        target_covered_outcome_ids=frozenset({IDENTITY}))
    res = compute(_engagement([a, b], [okta], [s]))
    assert res.rollup.extra_seats_retired == []
    # B's 150 people and the 50 extra seats stay, each at $100.
    assert res.dispositions[0].residual_annual_cost == D("20000.00")


def test_fewer_seats_than_people_is_priced_per_user():
    res = _okta(400)
    sc, d = res.scenarios[0], res.dispositions[0]
    assert d.per_unit_annual_cost == D("125")
    # 450 × $125 = $56,250: $6,250 above the invoice, which Review names.
    assert sc.offsets[0].credited_offset_annual == D("56250.00")
    assert d.disposition == Disposition.FULLY_ELIMINATED and d.residual_count == 0


def test_microsoft_line_is_price_per_seat_times_headcount():
    """A per-user line with fewer seats than the people still prices each person
    at its price per seat; a tenant-wide line spreads its cost over its people."""
    kw = Persona(id="kw", name="KW", headcount=100)
    lines = [CurrentLicenseLine(quantity_assigned=40, unit_price_paid_annual=D("120")),
             CurrentLicenseLine(quantity_assigned=1, unit_price_paid_annual=D("1000"),
                                coverage_scope=CoverageScope.TENANT_WIDE)]
    s = PersonaScenario(id="s", persona_id="kw", target_sku_reference="E3",
                        target_unit_price_annual=D("0"))
    eng = Engagement(id="e", personas=[kw], third_party_products=[], scenarios=[s],
                     current_licenses=lines)
    assert compute(eng).scenarios[0].current_microsoft_annual == D("13000.00")
