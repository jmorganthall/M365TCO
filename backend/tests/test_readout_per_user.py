"""The customer PDF's per-user views (GUIDED_PLAN phase 15, TARGET_SCHEMA D32):
each group's lines add up to its totals, how the groups' change adds up to the run
rate, and seats outside the groups reported with the answer given."""


def _setup(client):
    eid = client.post("/api/engagements", json={"customer_name": "Per User Co"}).json()["id"]
    outs = {o["seed_key"]: o["id"] for o in client.get(f"/api/engagements/{eid}/outcomes").json()}
    office = client.post(f"/api/engagements/{eid}/personas", json={"name": "Office", "headcount": 400}).json()
    field = client.post(f"/api/engagements/{eid}/personas", json={"name": "Field", "headcount": 900}).json()
    client.post(f"/api/engagements/{eid}/current-licenses", json={
        "sku_reference": "Office 365 E3", "quantity_assigned": 400, "quantity_purchased": 420,
        "unit_price_paid_annual": 253.20, "persona_ids": [office["id"]], "unused_seats_answer": "NotNeeded"})
    client.post(f"/api/engagements/{eid}/current-licenses", json={
        "sku_reference": "Office 365 F3", "quantity_assigned": 920, "quantity_purchased": 920,
        "unit_price_paid_annual": 43.92, "persona_ids": [field["id"]]})
    ids = {}
    for name, cost, seats, pids, keys, managed, answer in (
            ("Okta", 78000, 1500, [office["id"], field["id"]], ["identity-sso"], False, "ExtraSeats"),
            ("Awareness", 23000, 500, [office["id"]], ["security-awareness"], False, "PeopleWhoStay"),
            ("Device service", 9900, 1300, [office["id"], field["id"]], ["device-management"], True, None),
            ("Duo", 3600, 100, [field["id"]], ["identity-mfa"], False, None)):
        t = client.post(f"/api/engagements/{eid}/third-party", json={
            "name": name, "raw_cost": cost, "covered_count_override": seats, "persona_ids": pids,
            "is_managed": managed}).json()
        ids[name] = t["id"]
        for k in keys:
            client.post(f"/api/engagements/{eid}/coverage", json={
                "outcome_id": outs[k], "product_kind": "ThirdParty",
                "third_party_product_id": t["id"], "coverage": "Full", "ratified": True})
        if answer:
            client.patch(f"/api/engagements/{eid}/third-party/{t['id']}", json={"extra_seats_answer": answer})
    for pid, sku, price in ((office["id"], "Microsoft 365 E3", 433.20), (field["id"], "Microsoft 365 F3", 96)):
        client.post(f"/api/engagements/{eid}/scenarios", json={
            "persona_id": pid, "target_sku_reference": sku, "target_unit_price_annual": price, "in_scope": True})
    return eid, office, field, ids


def test_each_groups_lines_add_up_to_its_totals(client):
    eid, office, field, _ = _setup(client)
    views = client.get(f"/api/engagements/{eid}/result").json()["views"]
    by = {v["persona_id"]: v for v in views["personas"]}
    for pid in (office["id"], field["id"]):
        led = views["persona_ledgers"][pid]
        for side, total in (("today", "today_annual"), ("after", "after_annual")):
            rows = led[side]
            assert abs(sum(r["annual"] for r in rows) - led[total]) <= 0.01 * len(rows), (pid, side)
        # The page's totals are the table's (views.personas).
        for k in ("today_per_user_monthly", "after_per_user_monthly", "delta_per_user_monthly"):
            assert led[k] == by[pid][k]
    # Field: the device service's software goes with F3, its managed part stays.
    field_led = views["persona_ledgers"][field["id"]]
    device = next(r for r in field_led["today"] if r["name"] == "Device service")
    assert device["partly"] and not device["goes"]
    assert any(r["name"] == "Device service: the managed service" for r in field_led["after"])


def test_the_groups_change_adds_up_to_the_run_rate(client):
    eid, *_ = _setup(client)
    result = client.get(f"/api/engagements/{eid}/result").json()
    parts = result["views"]["run_rate_parts"]
    total = (parts["groups_annual"] + parts["extra_seats_annual"]
             + parts["untouched_quick_wins_annual"] + parts["unused_annual"])
    assert abs(total - parts["run_rate_annual"]) <= 0.01
    assert parts["run_rate_annual"] == result["rollup"]["headline"]["run_rate_annual"]
    # Okta's 200 extra seats at $52 a user go with it; 20 unused E3 seats are dropped.
    assert parts["extra_seats_annual"] == 10400.0
    assert parts["unused_annual"] == 5064.0


def test_seats_outside_the_groups_report_each_answer(client):
    eid, _, _, ids = _setup(client)
    rows = {r["id"]: r for r in client.get(f"/api/engagements/{eid}/result").json()["views"]["seats_outside"]}
    assert rows[ids["Okta"]]["state"] == "retired" and rows[ids["Okta"]]["retired_annual"] == 10400.0
    assert rows[ids["Awareness"]]["state"] == "kept" and rows[ids["Awareness"]]["annual"] == 4600.0
    licence = next(r for r in rows.values() if r["kind"] == "licence")
    assert (licence["name"], licence["extra_seats"], licence["state"]) == ("Office 365 F3", 20, "carried_forward")
    # Fewer seats than people (Duo) is not here: it is priced per user and flagged in Review.
    assert ids["Duo"] not in rows
    html = client.get(f"/api/engagements/{eid}/readout.html").text
    section = html.split("<h2>Seats Outside These Groups</h2>")[1].split("</section>")[0]
    assert "Extra seats: they go with the tool. Saves $10,400 a year." in section
