# -*- coding: utf-8 -*-
"""毎月1日のお知らせメールの題目と本文(通信はしない)"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reminder as rm


def row(d, status, fac="総合体育館 柔道場", s="1800", e="2100"):
    return {"year": 2027, "month": 2, "day": d, "start": s, "end": e, "facility": fac, "status": status}


def both(rows, failed=()):
    a = [(1, rows)]
    return rm.build_subject(a, 2027, 2, failed), rm.build_reminder(a, 2027, 2, failed=failed)


def test_done():
    sub, body = both([row(3, "当選"), row(3, "予約"), row(10, "当選"), row(10, "抽選取消", s="0900", e="1200")])
    assert "2枠 確保済み" in sub and "先着" not in sub + body
    assert "取消" not in body and body.count("総合体育館") == 2


def test_needs_check():
    for rows, failed in (
        ([row(3, "当選", "総合体育館 柔剣道場")], ()),   # 柔剣道場だけ
        ([row(3, "当選"), row(10, "落選")], ()),         # 落選した枠がある
        ([row(3, "当選"), row(10, "抽選待ち")], ()),     # 結果待ち
        ([row(3, "当選")], (5,)),                        # 読めなかったIDがある
        ([], ()),                                        # 確保が1つもない
    ):
        sub, body = both(rows, failed)
        assert "確認のお願い" in sub and "柔剣道場のまま" in body


if __name__ == "__main__":
    test_done()
    test_needs_check()
    print("OK")
