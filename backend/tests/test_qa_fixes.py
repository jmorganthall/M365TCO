"""Regressions from the licensing-variation QA pass: deleting a group, tags that
point at a deleted group, today's licences over a seat cap, and a tool given only
to an empty group."""

from tco_engine.interpret import RawEngagement, RawLicenseLine, RawLimit, RawPersona, RawTool, interpret
from decimal import Decimal as D


def _eng(client, name):
    eid = client.post("/api/engagements", json={"customer_name": name}).json()["id"]
    return f"/api/engagements/{eid}"


def test_deleting_a_group_cleans_up_or_refuses(client):
    b = _eng(client, "Delete Group Co")
    keep = client.post(f"{b}/personas", json={"name": "Keep", "headcount": 900}).json()
    gone = client.post(f"{b}/personas", json={"name": "Contractors", "headcount": 100}).json()
    client.post(f"{b}/current-licenses", json={"sku_reference": "Office 365 E1", "quantity_assigned": 100,
                                               "unit_price_paid_annual": 126, "persona_ids": [gone["id"]]})
    shared = client.post(f"{b}/third-party", json={"name": "Shared", "raw_cost": 10000,
                                                    "persona_ids": [keep["id"], gone["id"]]}).json()
    # Refused while a licence belongs only to that group: it would become everyone's.
    r = client.delete(f"{b}/personas/{gone['id']}")
    assert r.status_code == 409 and "Office 365 E1" in r.json()["detail"]
    line = client.get(f"{b}/current-licenses").json()[0]
    client.patch(f"{b}/current-licenses/{line['id']}", json={"persona_ids": [keep["id"]]})
    client.post(f"{b}/scenarios", json={"persona_id": gone["id"], "target_sku_reference": "Microsoft 365 E3",
                                        "target_unit_price_annual": 400, "in_scope": True})
    assert client.delete(f"{b}/personas/{gone['id']}").status_code == 204
    tool = next(t for t in client.get(f"{b}/third-party").json() if t["id"] == shared["id"])
    assert tool["persona_ids"] == [keep["id"]]
    assert client.get(f"{b}/scenarios").json() == []


def test_a_licence_tagged_only_to_a_deleted_group_is_flagged():
    raw = RawEngagement(id="e", personas=(RawPersona("a", "A", 10),), tools=(
        RawTool(id="t", name="Orphan tool", raw_cost=D("100"), cost_period="Annual", is_managed=False,
                tooling_pct=None, covered_count_override=None, persona_ids=("gone",)),),
        licence_lines=(RawLicenseLine(id="l", sku_reference="Office 365 E1", quantity_assigned=5,
                                      quantity_purchased=5, list_price_annual=D("126"), price_override=False,
                                      overridden_price_annual=None, persona_ids=("gone",)),),
        scenarios=())
    codes = [(f.code, f.licence_id or f.tool_id) for f in interpret(raw).findings]
    assert ("tagged_to_missing_group", "l") in codes and ("tagged_to_missing_group", "t") in codes
    assert not [c for c in codes if c[0] == "tool_incomplete"]


def test_todays_licences_over_a_seat_cap_are_flagged():
    cap = RawLimit(key="business", name="Microsoft 365 Business", limit_type="max_total_seats",
                   max_quantity=300, member_bundle_ids=frozenset({"bs"}))
    line = RawLicenseLine(id="l", sku_reference="Business Standard", quantity_assigned=1500,
                          quantity_purchased=1500, list_price_annual=D("150"), price_override=False,
                          overridden_price_annual=None, persona_ids=(), resolved_bundle_id="bs")
    raw = RawEngagement(id="e", personas=(RawPersona("a", "A", 1500),), licence_lines=(line,), tools=(),
                        scenarios=(), licence_limits=(cap,))
    [f] = [f for f in interpret(raw).findings if f.code == "current_over_cap"]
    assert f.facts == {"cap_name": "Microsoft 365 Business", "cap": 300, "seats": 1500}


def test_a_tool_given_only_to_an_empty_group_names_the_group(client):
    b = _eng(client, "Empty Group Co")
    ghost = client.post(f"{b}/personas", json={"name": "Ghost", "headcount": 0}).json()
    client.post(f"{b}/third-party", json={"name": "GhostTool", "raw_cost": 12000, "persona_ids": [ghost["id"]]})
    [c] = [c for c in client.get(f"{b}/review").json()["checks"] if c["code"] == "tool_incomplete"]
    assert "no people in Ghost" in c["message"]


def test_two_full_plans_on_one_group_are_flagged(client):
    b = _eng(client, "Double Licence Co")
    g = client.post(f"{b}/personas", json={"name": "Office", "headcount": 300}).json()
    for name in ("Office 365 E3", "Microsoft 365 Business Standard"):
        client.post(f"{b}/current-licenses", json={"sku_reference": name, "quantity_assigned": 300,
                                                   "unit_price_paid_annual": 100, "persona_ids": [g["id"]]})
    client.post(f"{b}/current-licenses", json={"sku_reference": "Microsoft 365 E5 Security", "quantity_assigned": 300,
                                               "unit_price_paid_annual": 100, "persona_ids": [g["id"]]})
    [c] = [c for c in client.get(f"{b}/review").json()["checks"] if c["code"] == "two_base_plans"]
    assert "Office 365 E3" in c["message"] and "Business Standard" in c["message"]
    assert "E5 Security" not in c["message"]          # an add-on is not a second plan


def _plans(client, b, names, people=200):
    g = client.post(f"{b}/personas", json={"name": "Clinic", "headcount": people}).json()
    for name, price in names:
        client.post(f"{b}/current-licenses", json={"sku_reference": name, "quantity_assigned": people,
                                                   "unit_price_paid_annual": price, "persona_ids": [g["id"]]})
    return g


def _two_plans(client, b):
    return [c for c in client.get(f"{b}/review").json()["checks"] if c["code"] == "two_base_plans"]


def test_apps_for_enterprise_beside_a_plan_without_desktop_office_is_not_a_double(client):
    """Business Basic and Office 365 E1 have no desktop Office; Apps for enterprise
    adds it. That pairing is deliberate, not two full plans."""
    for plan in ("Microsoft 365 Business Basic", "Office 365 E1"):
        b = _eng(client, f"Complement Co {plan}")
        _plans(client, b, [(plan, 72), ("Microsoft 365 Apps for enterprise", 144)])
        assert _two_plans(client, b) == [], plan
    b = _eng(client, "Complement Co business apps")
    _plans(client, b, [("Microsoft 365 Business Basic", 72), ("Microsoft 365 Apps for business", 99)])
    assert _two_plans(client, b) == []


def test_apps_for_enterprise_beside_a_plan_with_desktop_office_is_still_a_double(client):
    for plan in ("Office 365 E3", "Microsoft 365 E3", "Microsoft 365 Business Standard",
                 "Microsoft 365 Business Premium"):
        b = _eng(client, f"Double Apps Co {plan}")
        _plans(client, b, [(plan, 300), ("Microsoft 365 Apps for enterprise", 144)])
        [c] = _two_plans(client, b)
        assert "Apps for enterprise" in c["message"], plan


def test_apps_for_enterprise_is_costed_today_and_retired_by_a_move(client):
    """The Apps line still counts in today's cost (its price per seat × people) and
    goes with the group's move to a plan that includes the desktop apps — with
    desktop software not reported as given up."""
    b = _eng(client, "Apps Cost Co")
    g = _plans(client, b, [("Microsoft 365 Business Basic", 72), ("Microsoft 365 Apps for enterprise", 144)])
    client.post(f"{b}/scenarios", json={"persona_id": g["id"], "target_sku_reference": "Microsoft 365 E3",
                                        "target_unit_price_annual": 432, "in_scope": True})
    r = client.post(f"{b}/compute").json()
    sc = r["scenarios"][0]
    assert sc["current_microsoft_annual"] == 200 * (72 + 144)       # both lines, today
    assert sc["delta_annual"] == 200 * 432 - 200 * (72 + 144)       # both retired by the move
    dropped = [o["name"] for d in r.get("dropped_capability") or [] for o in d["outcomes"]]
    assert "Desktop Software" not in dropped


def test_m365_shorthand_reads_as_the_plan(client):
    b = _eng(client, "Alias Co")
    g = client.post(f"{b}/personas", json={"name": "Office", "headcount": 10}).json()
    client.post(f"{b}/current-licenses", json={"sku_reference": "M365 E3", "quantity_assigned": 10,
                                               "unit_price_paid_annual": 100, "persona_ids": [g["id"]]})
    [line] = client.get(f"{b}/interpreted").json()["licence_lines"]
    assert line["read_state"] == "resolved"


def test_no_gap_questions_for_out_of_scope_plans_or_empty_groups(client):
    b = _eng(client, "Quiet Review Co")
    g = client.post(f"{b}/personas", json={"name": "Empty", "headcount": 0}).json()
    h = client.post(f"{b}/personas", json={"name": "Parked", "headcount": 50}).json()
    client.post(f"{b}/scenarios", json={"persona_id": g["id"], "target_sku_reference": "Microsoft 365 E5",
                                        "target_unit_price_annual": 600, "in_scope": True})
    s = client.post(f"{b}/scenarios", json={"persona_id": h["id"], "target_sku_reference": "Microsoft 365 E5",
                                            "target_unit_price_annual": 600, "in_scope": True}).json()
    client.patch(f"{b}/scenarios/{s['id']}", json={"in_scope": False})
    assert not [c for c in client.get(f"{b}/review").json()["checks"] if c["code"] == "gap_unanswered"]


def test_zero_cost_tools_are_left_out_of_the_disposition_tables(client):
    b = _eng(client, "Zero Tool Co")
    g = client.post(f"{b}/personas", json={"name": "Office", "headcount": 10}).json()
    real = client.post(f"{b}/third-party", json={"name": "Real", "raw_cost": 1000, "persona_ids": [g["id"]]}).json()
    client.post(f"{b}/third-party", json={"name": "Nothing", "raw_cost": 0, "persona_ids": [g["id"]]})
    assert client.get(f"{b}/result").json()["views"]["dispositions_shown"] == [real["id"]]


def test_deleting_a_workshop_needs_the_customer_name(client):
    eid = client.post("/api/engagements", json={"customer_name": "Contoso Ltd"}).json()["id"]
    url = f"/api/engagements/{eid}"
    assert client.delete(url).status_code == 409
    assert client.delete(url, params={"confirm_name": "contoso ltd"}).status_code == 409   # exact, case and all
    assert client.delete(url, params={"confirm_name": "Contoso"}).status_code == 409
    assert client.get(url).status_code == 200
    assert client.delete(url, params={"confirm_name": " Contoso Ltd "}).status_code == 204
    assert client.get(url).status_code == 404
    blank = client.post("/api/engagements", json={"customer_name": ""}).json()["id"]
    assert client.delete(f"/api/engagements/{blank}", params={"confirm_name": "delete"}).status_code == 204
