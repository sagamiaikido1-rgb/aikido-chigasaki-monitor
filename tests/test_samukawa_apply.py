import samukawa_apply as sa


def card(day, start="12:00", status="抽選待ち", kind="抽選", month=2, year=2027, fac="寒川総合体育館 /武道場 /武道場畳"):
    return {"year": year, "month": month, "day": day, "weekday": "土", "start": start, "end": "",
            "status": status, "facility": fac, "no": "1", "kind": kind}


def test_limit_four_per_month():
    cards = [card(6), card(13), card(20), card(27, "15:00")]
    assert "上限4件" in sa.check_limits(cards, 2027, 2, 27, "12:00")


def test_cancelled_and_lost_and_other_year_not_counted():
    cards = [card(6), card(13, status="取消済み"), card(20, status="落選"), card(27, year=2026)]
    assert sa.check_limits(cards, 2027, 2, 27, "12:00") == ""


def test_same_slot_refused():
    assert "同じ枠" in sa.check_limits([card(20)], 2027, 2, 20, "12:00")
    assert sa.check_limits([card(20, fac="寒川総合体育館 /武道場 /武道場床")], 2027, 2, 20, "12:00") == ""


def test_parse_count():
    assert sa.parse_count("抽選 3 (1)") == (3, 1)
    assert sa.parse_count("3（2）") == (3, 2)
    assert sa.parse_count("2") == (2, 0)
    assert sa.parse_count("12:00 ○") == (0, 0)
