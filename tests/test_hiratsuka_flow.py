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
    # 連盟(ID3)は毎週全面、ほかは1/2面を1件ずつ交代(×の日は飛ばす)。毎週2件 (2026-12-12)
    assert plan == {"2027-02-07": ["3@full", "1@half"], "2027-02-14": [],
                    "2027-02-21": ["3@full", "2@half"], "2027-02-28": ["3@full", "4@half"]}
    rest = hf.rest_after([1, 2, 3, 4], {}, plan, {})
    assert rest == {1: 4, 2: 4, 3: 2, 4: 4}
    # 次の月は、前の月の続きから
    mar = hf.sundays(2027, 3)
    assert hf.base_plan([1, 2, 3, 4], {3}, mar, {d: "15:00" for d in mar})["2027-03-07"] == ["3@full", "1@half"]
    apr = hf.sundays(2027, 4)
    assert hf.base_plan([1, 2, 3, 4], {3}, apr, {d: "15:00" for d in apr})["2027-04-04"] == ["3@full", "2@half"]


def test_compete_adds_max_per_day():
    slot = {d: "15:00" for d in DAYS}
    plan = hf.base_plan([1, 2, 3, 4], {3}, DAYS, slot)
    adds = hf.compete_adds(DAYS, plan, {}, {"2027-02-07": {"half": 5, "full": 2}}, {1: 4, 2: 4, 3: 4, 4: 4}, {3})
    assert len(plan["2027-02-07"]) + len(adds["2027-02-07"]) == 4   # 足しても1日4件まで


def test_win_chance():
    r = lambda *a: round(hf.win_chance(*a) * 100)
    assert r(1, 0, 1, 0) == 100 and r(2, 0, 1, 0) == 100
    assert r(1, 0, 2, 0) == 67 and r(2, 0, 2, 0) == 83 and r(1, 0, 3, 0) == 50
    assert r(3, 1, 0, 1) == 80 and r(3, 1, 2, 0) == 92 and r(3, 1, 0, 2) == 67 and r(1, 0, 0, 1) == 50
    assert r(0, 0, 3, 0) == 0


def test_compete_adds_by_chance():
    slot = {d: "15:00" for d in DAYS}
    plan = hf.base_plan([1, 2, 3, 4], {3}, DAYS, slot)
    rest = {1: 2, 2: 2, 3: 2, 4: 2}
    # 他団体なし・1/2面1件 → 見込み100%なので足さない
    assert hf.compete_adds(DAYS, plan, {}, {"2027-02-21": {"half": 1}}, rest, {3}) == {}
    # 他団体の全面1件(80%) → 95%以上になるまで、見込みがいちばん上がる申込を足す
    adds = hf.compete_adds(DAYS, plan, {}, {"2027-02-21": {"full": 1}}, rest, {3})
    got = adds["2027-02-21"]
    base = plan["2027-02-21"]
    ps = [hf.chance_of(base + got[:n], {"full": 1}) for n in range(len(got) + 1)]
    assert all(a < b for a, b in zip(ps, ps[1:]))            # 足すたびに見込みが上がる
    assert all(p < 0.95 for p in ps[:-1])                     # 95%に届いたら、それ以上は足さない
    # 他団体の1/2面2件(92%) → 2件足して96%
    adds = hf.compete_adds(DAYS, plan, {}, {"2027-02-21": {"half": 2}}, rest, {3})
    assert adds == {"2027-02-21": ["1@half", "2@half"]}
    # 同じ団体の同じ枠は2件まで
    assert max(__import__("collections").Counter(base + got).values()) <= 2


def test_compete_adds_low_day_first_and_limited():
    slot = {d: "15:00" for d in DAYS}
    plan = hf.base_plan([1, 2, 3, 4], {3}, DAYS, slot)
    adds = hf.compete_adds(DAYS, plan, {}, {"2027-02-07": {"half": 2}, "2027-02-21": {"full": 2}},
                           {1: 1, 2: 0, 3: 0, 4: 0}, {3})
    assert adds == {"2027-02-21": ["1@half"]}   # 残り1件は見込みの低い日(全面2件の日)へ


def test_decided_and_missing():
    doc = {"days": {"2027-02-07": {"ok": True, "items": ["1@half", "1@half"]}, "2027-02-21": {"ok": False}}}
    ok, want = hf.decided(doc, DAYS)
    assert "2027-02-21" not in ok
    assert hf.missing(want, {"2027-02-07": ["1@half"]}) == {"2027-02-07": ["1@half"]}
    assert hf.decided(None, DAYS) == (None, {})
