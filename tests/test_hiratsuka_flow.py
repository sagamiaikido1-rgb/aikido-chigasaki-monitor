from datetime import date
import hiratsuka_flow as hf

DAYS = hf.sundays(2027, 2)


def test_sundays_and_days():
    assert DAYS == ["2027-02-07", "2027-02-14", "2027-02-21", "2027-02-28"]
    assert hf.apply_month(date(2026, 12, 2)) == (2027, 2)
    assert hf.apply_month(date(2026, 12, 25), nxt=True) == (2027, 3)
    assert hf.apply_month_of("2027-02") == (2026, 12)


def test_last_open_day_december():
    # 12/29〜1/3 は年末年始、12/28 は第4月曜(保守日)
    assert hf.last_open_day(2026, 12) == date(2026, 12, 27)
    assert hf.closed_day(date(2026, 12, 28)) and hf.closed_day(date(2027, 1, 2))
    assert hf.last_open_day(2027, 1) == date(2027, 1, 31)


def test_pick_start_falls_back():
    half = {(2, 7, "15:00"): 0, (2, 14, "15:00"): "×", (2, 14, "17:00"): "×", (2, 14, "19:00"): 1}
    assert hf.pick_start(half, {}, 2, 7) == "15:00"
    assert hf.pick_start(half, {}, 2, 14) == "19:00"
    assert hf.pick_start({(2, 21, "15:00"): "休館"}, {}, 2, 21) is None


def test_base_plan_and_rest():
    slot = {"2027-02-07": "15:00", "2027-02-14": None, "2027-02-21": "15:00", "2027-02-28": "15:00"}
    plan = hf.base_plan([1, 2, 3, 4], {3}, DAYS, slot)
    assert plan["2027-02-07"] == ["1@half", "2@half", "3@full", "4@half"] and plan["2027-02-14"] == []
    rest = hf.rest_after([1, 2, 3, 4], {}, plan, {})
    assert rest == {1: 2, 2: 2, 3: 2, 4: 2}


def test_compete_adds_half_first_then_full():
    slot = {d: "15:00" for d in DAYS}
    plan = hf.base_plan([1, 2, 3, 4], {3}, DAYS, slot)
    rest = {1: 1, 2: 1, 3: 1, 4: 1}
    adds = hf.compete_adds(DAYS, plan, {}, {"2027-02-21": 2}, rest, {3})
    assert adds == {"2027-02-21": ["1@half", "2@half"]}
    # 1/2面の残りがなければ、全面の団体が2件目
    adds = hf.compete_adds(DAYS, plan, {}, {"2027-02-21": 1}, {1: 0, 2: 0, 3: 1, 4: 0}, {3})
    assert adds == {"2027-02-21": ["3@full"]}
    # もう足してあれば足さない
    cur = {"2027-02-21": plan["2027-02-21"] + ["1@half"]}
    assert hf.compete_adds(DAYS, plan, cur, {"2027-02-21": 1}, rest, {3}) == {}
    # 他団体0なら足さない
    assert hf.compete_adds(DAYS, plan, {}, {}, rest, {3}) == {}


def test_decided_and_missing():
    doc = {"days": {"2027-02-07": {"ok": True, "items": ["1@half", "1@half"]}, "2027-02-21": {"ok": False}}}
    ok, want = hf.decided(doc, DAYS)
    assert "2027-02-21" not in ok
    assert hf.missing(want, {"2027-02-07": ["1@half"]}) == {"2027-02-07": ["1@half"]}
    assert hf.decided(None, DAYS) == (None, {})
