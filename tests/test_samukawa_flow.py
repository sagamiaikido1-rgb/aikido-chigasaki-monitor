from datetime import date
import samukawa_flow as sf

DAYS = sf.saturdays(2027, 2)


def test_saturdays():
    assert DAYS == ["2027-02-06", "2027-02-13", "2027-02-20", "2027-02-27"]


def test_target_month():
    assert sf.target_month(date(2026, 12, 1)) == (2027, 2)
    assert sf.target_month(date(2026, 12, 14)) == (2027, 2)
    assert sf.target_month(date(2026, 12, 15)) is None
    assert sf.target_month(date(2026, 11, 3)) == (2027, 1)


def test_initial_plan_fair():
    p = sf.initial_plan([1, 2, 3, 4, 5], DAYS)
    assert all(len(v) == 2 and len(set(v)) == 2 for v in p.values())
    cnt = {}
    for v in p.values():
        for i in v:
            cnt[i] = cnt.get(i, 0) + 1
    assert max(cnt.values()) - min(cnt.values()) <= 1


def test_competition_adds_one_per_rival():
    cur = {d: [1, 2] for d in DAYS}
    rest = {1: 2, 2: 2, 3: 4, 4: 4, 5: 4}
    adds = sf.competition_adds(DAYS, cur, {"2027-02-13": 2}, rest)
    assert list(adds) == ["2027-02-13"] and len(adds["2027-02-13"]) == 2
    assert not set(adds["2027-02-13"]) & {1, 2}


def test_competition_skips_x_days():
    cur = {d: [1, 2] for d in DAYS}
    adds = sf.competition_adds(["2027-02-06"], cur, {"2027-02-13": 3}, {3: 4})
    assert adds == {}


def test_final_keeps_two_and_goes_to_low_chance_first():
    cur = {d: [1, 2] for d in DAYS}
    rest = {1: 0, 2: 0, 3: 3, 4: 2, 5: 0}   # 予備5件
    adds = sf.final_adds(DAYS, cur, {"2027-02-20": 3}, rest)
    # 他団体のいる 2/20 だけに、上限4件まで(2件→4件)。他団体のいない日には足さない
    assert list(adds) == ["2027-02-20"] and len(adds["2027-02-20"]) == 2


def test_final_no_rivals_adds_nothing():
    cur = {d: [1, 2] for d in DAYS}
    assert sf.final_adds(DAYS, cur, {}, {1: 2, 2: 2, 3: 4, 4: 4, 5: 4}) == {}


def test_competition_capped_at_four():
    cur = {d: [1, 2] for d in DAYS}
    adds = sf.competition_adds(DAYS, cur, {"2027-02-13": 5}, {1: 2, 2: 2, 3: 4, 4: 4, 5: 4})
    assert len(adds["2027-02-13"]) == 2   # 2件＋他団体5でも、4件まで


def test_decided_and_missing():
    doc = {"days": {"2027-02-06": {"ok": True, "ids": [1, 2]}, "2027-02-13": {"ok": False, "ids": []}}}
    ok, want = sf.decided_days(doc, DAYS)
    assert "2027-02-13" not in ok and "2027-02-20" in ok
    assert sf.missing(want, {"2027-02-06": [1]}) == {"2027-02-06": [2]}
    assert sf.decided_days(None, DAYS)[0] == DAYS


def test_fill_plan_keeps_current():
    p = sf.fill_plan([1, 2, 3, 4, 5], DAYS, {"2027-02-06": [2]}, {2: 1})
    assert p["2027-02-06"][0] == 2 and len(p["2027-02-06"]) == 2
    assert all(len(v) == 2 for v in p.values())


def test_fill_plan_uses_fixed():
    fixed = {"2027-02-06": [2, 1], "2027-02-13": [3, 4], "2027-02-20": [5, 2], "2027-02-27": [1, 4]}
    p = sf.fill_plan([1, 2, 3, 4, 5], DAYS, {"2027-02-06": [2]}, {2: 1}, fixed=fixed)
    assert p == fixed


def test_target_month_early():
    assert sf.target_month(date(2026, 12, 25)) is None
    assert sf.target_month(date(2026, 12, 25), early=True) == (2027, 3)
    assert sf.target_month(date(2026, 11, 20), early=True) == (2027, 2)
    assert sf.target_month(date(2026, 12, 16), early=True) is None


def test_plan_adds_only_for_rivals():
    plan = {d: [1, 2] for d in DAYS}
    cur = {"2027-02-06": [1, 2]}
    assert sf.plan_adds([1, 2, 3, 4, 5], DAYS, plan, cur, {}, {1: 1, 2: 1}) == {}
    got = sf.plan_adds([1, 2, 3, 4, 5], DAYS, plan, cur, {"2027-02-20": 1}, {1: 1, 2: 1})
    assert list(got) == ["2027-02-20"] and len(got["2027-02-20"]) == 2   # 他団体がいれば4件まで(2026-12-14)


def test_others_counts_floor_and_tatami():
    # 2026-12-14: 武道場床+畳の申込も畳とぶつかるので他団体に数える(床だけは数えない)
    from samukawa_flow import others_of
    assert others_of({"all": 3, "paren": 0, "both": 1}, 2) == 2
    assert others_of({"all": 2, "paren": 0}, 2) == 0
    assert others_of({"all": 2, "paren": 1, "both": 1}, 2) == 1   # かっこと床+畳は二重に数えない
