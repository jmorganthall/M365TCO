"""How a tool is compared is the customer's answer (TARGET_SCHEMA D33, G27): by
its uses, no Microsoft equivalent (counted, never retired), or out of scope (in no
figure). A tool with no uses and no answer is asked in Review."""

from decimal import Decimal as D

from tco_engine import compute
from tco_engine.interpret import RawEngagement, RawPersona, RawScenario, RawTool, interpret, to_engine


def _raw(**tool):
    t = dict(id="t", name="Design Suite", raw_cost=D("12000"), cost_period="Annual", is_managed=False,
             tooling_pct=None, covered_count_override=None, persona_ids=())
    t.update(tool)
    return RawEngagement(
        id="e", personas=(RawPersona("p", "Staff", 100),), licence_lines=(), tools=(RawTool(**t),),
        scenarios=(RawScenario(id="s", persona_id="p", target_sku_reference="e5", list_price_annual=D("0"),
                               discount_pct=None, price_override=False, overridden_price_annual=None,
                               in_scope=True, resolved_bundle_id="e5"),),
        microsoft_coverage={"e5": frozenset({"edr"})}, tool_coverage={"t": frozenset({"edr"})})


def _codes(i):
    return {f.code for f in i.findings if f.tool_id == "t"}


def test_by_outcome_is_retired_when_the_plan_covers_it():
    r = compute(to_engine(interpret(_raw())))
    assert r.scenarios[0].current_third_party_offset_annual == D("12000.00")


def test_no_microsoft_equivalent_is_counted_and_never_retired():
    i = interpret(_raw(comparison="NoMicrosoftEquivalent"))
    assert i.tool_shares[("t", "p")] == D("12000")            # counted today ($10 a user a month)
    assert "tool_comparison_unanswered" not in _codes(i)
    r = compute(to_engine(i))
    assert r.scenarios[0].offsets == []                       # E5 covers EDR, still never retired
    assert r.rollup.quick_wins == []


def test_out_of_scope_is_in_no_figure():
    i = interpret(_raw(comparison="OutOfScope"))
    assert ("t", "p") not in i.tool_shares
    assert i.baselines[0].tools_annual == 0 and not _codes(i)
    assert i.tool("t").delivered_outcome_ids == frozenset()   # known, delivers nothing
    assert to_engine(i).third_party_products == []


def test_no_uses_and_no_answer_is_asked_not_reported_incomplete():
    raw = _raw()
    i = interpret(RawEngagement(**{**raw.__dict__, "tool_coverage": {}}))
    assert "tool_comparison_unanswered" in _codes(i) and "tool_incomplete" not in _codes(i)
    assert i.tool_shares[("t", "p")] == D("12000")            # counted meanwhile


def test_the_answer_round_trips_and_shows_in_review_and_the_pdf(client):
    eid = client.post("/api/engagements", json={"customer_name": "Compare Co"}).json()["id"]
    p = client.post(f"/api/engagements/{eid}/personas", json={"name": "Staff", "headcount": 100}).json()
    tools = {n: client.post(f"/api/engagements/{eid}/third-party", json={
        "name": n, "raw_cost": 12000, "persona_ids": [p["id"]]}).json() for n in ("Design Suite", "ERP")}
    review = client.get(f"/api/engagements/{eid}/review").json()["checks"]
    asked = [c for c in review if c["code"] == "tool_comparison_unanswered"]
    assert {c["tool_id"] for c in asked} == {t["id"] for t in tools.values()}
    assert "Is it comparable (tick its uses), with no Microsoft equivalent, or out of scope?" in asked[0]["message"]

    for name, answer in (("Design Suite", "NoMicrosoftEquivalent"), ("ERP", "OutOfScope")):
        row = client.patch(f"/api/engagements/{eid}/third-party/{tools[name]['id']}",
                           json={"comparison": answer}).json()
        assert row["comparison"] == answer
    review = client.get(f"/api/engagements/{eid}/review").json()["checks"]
    assert not [c for c in review if c["code"] == "tool_comparison_unanswered"]

    client.post(f"/api/engagements/{eid}/scenarios", json={
        "persona_id": p["id"], "target_sku_reference": "Microsoft 365 E3",
        "target_unit_price_annual": 432, "in_scope": True})
    html = client.get(f"/api/engagements/{eid}/readout.html").text
    inventory = html.split("<h1>Your Third-Party Tools</h1>")[1].split("</section>")[0]
    assert "<td>No Microsoft equivalent</td>" in inventory and "ERP" not in inventory
    page = html.split("<h1>Staff</h1>")[1].split("</section>")[0]
    assert "Design Suite <span class='muted small'>· stays: no Microsoft equivalent</span>" in page
    assert "ERP" not in page
    assert "<b>Not in this review or any figure:</b> ERP." in html
    # Today: only the counted tool, $12,000 for 100 people = $10 a user a month.
    today = client.get(f"/api/engagements/{eid}/result").json()["views"]["personas"][0]
    assert today["today_per_user_monthly"] == 10.0

    # Clearing the answer asks again.
    client.patch(f"/api/engagements/{eid}/third-party/{tools['ERP']['id']}", json={"comparison": None})
    review = client.get(f"/api/engagements/{eid}/review").json()["checks"]
    assert [c["tool_id"] for c in review if c["code"] == "tool_comparison_unanswered"] == [tools["ERP"]["id"]]
