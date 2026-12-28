"""2026-11-19 決定の新しい申込の仕組み(代表へのヒアリングを踏まえて)。

- 1日の案: どの稽古枠も柔道場6件(日曜朝が×で夜が空いていれば夜に1件)。残り(72件の残り)は予備
- 当選の見込み = 連盟の件数 ÷ (連盟＋他団体)。目標 80%(目安)。下回った枠に、戻る件数を足す案を出す。
  ただし1枠の連盟の申込は9件まで(柔道場＋柔剣道場の合計。2026-12-09 決定)
- 日曜朝は代表が「柔/柔剣」を選べる(15日18時まで)。柔剣道場は剣道場だけの団体とも争う(柔道場は争わない)
- IDは登録の新しい順に使う(plan/id_registered.json)。画面には番号を( )で添えるだけ
- 15日は代表が18:30までに、日ごとに足す件数(1枠9件まで)を決める。21時にその件数で申し込む。
  予備を使い切る処理はやめた(2026-12-09)

ここは計算だけ(サイトには触れない)。枠の文字列は "YYYY-MM-DD HHMM-HHMM"、柔剣道場は末尾に " 柔剣"。
"""
import json
import math


import alloc

START = 6          # 1日の案の1枠の件数
TARGET = 0.80      # 目標の当選の見込み(2026-12-09: 85% → 80%。届かなくてもよい目安)
SLOT_MAX = 9       # 1つの稽古枠に入れる連盟の申込の上限(柔道場＋柔剣道場の合計。2026-12-09 決定)
CAP = alloc.CAP    # 1IDの上限(総合体育館で4件)
ROOM_KEY = {"judo": "", "kenjo": " 柔剣"}


def id_order(path="plan/id_registered.json", ids=None):
    """IDを登録の新しい順に並べる。ファイルが無い・載っていないIDは、番号の大きい順で後ろに。"""
    try:
        with open(path, encoding="utf-8") as f:
            order = [int(i) for i in json.load(f).get("order_newest_first", [])]
    except (OSError, ValueError):
        order = []
    ids = sorted(ids if ids is not None else order or range(1, 19))
    rank = {i: n for n, i in enumerate(order)}
    return sorted(ids, key=lambda i: (rank.get(i, len(order)), -i))


def day_slots(year, month, avail):
    """稽古枠 → [{"g": 枠, "date", "kind", "room": "judo"/"kenjo", "n": 件数}] と外した枠。
    日曜朝は柔道場が空いていれば柔道場、柔道場が×で柔剣道場が空いていれば柔剣道場。"""
    slots, skipped = alloc.build_slots(year, month, avail, sun_kendo=0, per_slot=START, sun_hold=0)
    out = []
    for key, d, kind, room, n, _diff in sorted(slots, key=lambda s: (s[1], s[0])):
        out.append({"g": key[:20], "date": d.isoformat(), "kind": kind,
                    "room": "kenjo" if room == "柔剣" else "judo", "n": n})
    return out, skipped


def key_of(g, room):
    return g + ROOM_KEY[room]


def target_key(g, v, i):
    """決定 v のとき、ID i がその日に入る枠。2026-12-27 追加: 日曜朝は柔道場と柔剣道場に分けて申し込める。
    room が "kenjo" なら全件が柔剣道場。"judo" なら柔道場で、v["kenjo"] にあるIDだけ柔剣道場。"""
    room = v.get("room") or "judo"
    if room == "judo" and int(i) in {int(x) for x in v.get("kenjo") or []}:
        room = "kenjo"
    return key_of(g, room)


def initial_plan(slots, ids, existing=None, order=None, cap=CAP):
    """1日の案。各枠に n 件、登録の新しいIDから(1日1件・1ID上限 cap)。
    existing: いまの申込 {ID: set(枠)}。その日にもう入っているIDは数に入れ、足りない分だけ足す。
    → ({枠: [ID]} 案の全体(今ある分も含む), {ID: 残り件数}, [(枠, 足りない件数)])"""
    existing = existing or {}
    order = order or id_order(ids=ids)
    used = {i: len(existing.get(i, ())) for i in ids}
    days = {i: {k[:10] for k in existing.get(i, ())} for i in ids}
    plan, short = {}, []
    for no, s in enumerate(slots):
        have = [i for i in ids if any(k[:20] == s["g"] for k in existing.get(i, ()))]
        need = max(0, s["n"] - len(have))
        free = [i for i in order if used[i] < cap and s["date"] not in days[i]]
        # 使い過ぎを避ける: 使った数の少ないIDから。同じなら、どの枠にも新しいIDと古いIDが混ざるように
        # 登録順の 3つおき(1枠目: 1・4・7…番目、2枠目: 2・5・8…番目)に選ぶ
        free.sort(key=lambda i: (used[i], (order.index(i) - no) % 3, order.index(i)))
        pick = free[:need]
        for i in pick:
            used[i] += 1
            days[i].add(s["date"])
        plan[s["g"]] = sorted(have + pick, key=order.index)
        if len(pick) < need:
            short.append((s["g"], need - len(pick)))
    return plan, {i: cap - used[i] for i in ids}, short


def win(ours, others):
    return 1.0 if ours + others == 0 else ours / (ours + others)


def others_for(g, room, counts, ours):
    """その稽古枠で争う他団体の数。2026-12-12 体育館に確認した表示の決まりにそろえる:
      柔道場の表の抽選(n)   = 柔道場だけ ＋ 柔剣道場 の申込(柔剣道場の申込は柔道場・剣道場の両方の枠に入る)
      柔剣道場の表の抽選(n) = 柔道場だけ ＋ 剣道場だけ ＋ 柔剣道場 の申込
    → 柔道場に申し込む日は柔道場の表(剣道場だけの申込とはぶつからない)、柔剣道場に申し込む日は柔剣道場の表で数える。
    (2026-12-06〜12-11 は日曜朝をいつも柔剣道場の表で数えていたが、剣道場だけの申込まで入って多すぎた)
    counts: {枠(部屋付き): 抽選(n)}、ours: その枠の連盟の申込(柔道場・柔剣道場の合計)"""
    if room == "kenjo":
        n = counts.get(g + " 柔剣", counts.get(g, 0))
    else:
        n = counts.get(g, counts.get(g + " 柔剣", 0))
    return max(n - ours, 0)


def iai_split(s, counts, others, n_kenjo, n):
    """居合団体が柔剣道場に申し込む件数 n(0か1。管理画面で日曜ごとに入力。2026-12-28 決定)を味方に数える。
    居合が当選しても連盟は柔道場を使えるため。
    柔剣道場だけの他団体 = 柔道場の表 + 剣道場の表 - 柔剣道場の表 - 連盟の柔剣道場。1件以上あれば居合の分が入っているとみて
    他団体から外す。0件・不明のときは予定の1件として味方に足すだけ(他団体は減らさない)。
    → (居合の件数, 居合を除いた他団体, 市の表に出ているか, 市の表に柔剣道場だけの他団体がいるか)"""
    g = s["g"]
    j, a, k = counts.get(g), counts.get(g + " 柔剣"), counts.get(g + " 剣道")
    table = s.get("kind") == "日曜朝" and None not in (j, a, k) and j + k - a - n_kenjo >= 1 and others >= 1
    if not n or s.get("kind") != "日曜朝":
        return 0, others, False, table
    return 1, others - 1 if table else others, table, table


def others_up(r, base):
    """前に見たとき(base = [他団体の数, 柔剣道場だけの他団体がいたか])より、居合を除いた他団体が増えたか。
    居合が後から申し込んだ1件は、増えた数に入れない。"""
    late_iai = 1 if r["iai"] and r["iai_table"] and not base[1] else 0
    return r["raw"] - late_iai > base[0]


def win_iai(ours, others, iai):
    """居合を味方に数えた見込み。連盟の申込がない日は数えない。"""
    return win(ours + iai, others) if ours else win(ours, others)


def need_for(others, target=TARGET):
    """見込みを target 以上にするのに要る連盟の件数。"""
    if others <= 0:
        return 0
    return math.ceil(target * others / (1 - target) - 1e-9)


def _free_ids(g, current, order, cap):
    d = g[:10]
    return [i for i in order if len(current.get(i, ())) < cap and not any(k[:10] == d for k in current.get(i, ()))]


def propose(slots, current, counts, rooms=None, order=None, cap=CAP, target=TARGET, fill_all=False, slot_max=SLOT_MAX, applied=None, iai=None):
    """見込みが target を下回った枠に、戻るまで足す案(予備が足りなければ見込みの低い枠から)。
    fill_all=True(15日23時): 目標に届いた後も、予備がなくなるまで見込みの低い枠に1件ずつ足す。
    current: {ID: set(枠)}、rooms: {稽古枠: "judo"/"kenjo"}(代表の選択。なければ枠の既定)
    → [{"g", "room", "ours", "others", "before", "add": [ID], "after"}](足す枠だけでなく全部の枠)"""
    # applied: 市のサイトに実際に入っている申込(current にこれから申し込む分を足して渡すとき)。他団体の数はこちらで数える
    # iai: {稽古枠: 0か1} 居合団体が柔剣道場に申し込む件数(管理画面の入力。なければ0)
    rooms = rooms or {}
    applied = current if applied is None else applied
    order = order or id_order(ids=list(current))
    cur = {i: set(v) for i, v in current.items()}
    rows = []
    for s in slots:
        room = rooms.get(s["g"], s["room"])
        k = key_of(s["g"], room)
        ours = sum(1 for v in cur.values() if k in v)
        both = sum(1 for v in cur.values() if s["g"] in v or s["g"] + " 柔剣" in v)
        n_kenjo = sum(1 for v in cur.values() if s["g"] + " 柔剣" in v)
        if room == "judo":      # 柔剣道場に当選しても柔道場を使えるので、分けて申し込んだ日は合計で見込みを出す
            ours = both
        on_site = [v for v in applied.values() if s["g"] in v or s["g"] + " 柔剣" in v]
        o = others_for(s["g"], room, counts, len(on_site))
        raw = o
        n_iai, o, seen, table = iai_split(s, counts, o, sum(1 for v in on_site if s["g"] + " 柔剣" in v),
                                          (iai or {}).get(s["g"], 0))
        rows.append({"g": s["g"], "kind": s["kind"], "room": room, "ours": ours, "others": o, "both": both, "kenjo": n_kenjo, "iai": n_iai, "iai_seen": seen, "raw": raw, "iai_table": table,
                     "before": round(win_iai(ours, o, n_iai), 4), "add": []})
    while True:
        cand = []
        for r in rows:
            n = r["ours"] + len(r["add"])
            p = win_iai(n, r["others"], r["iai"])
            want = need_for(r["others"], target) - r["iai"] > n
            if not (want or (fill_all and r["kind"] != "日曜夜")):
                continue
            if r["both"] + len(r["add"]) >= slot_max:   # 1枠の上限(9件)を超えて足さない
                continue
            if not _free_ids(r["g"], cur, order, cap):
                continue
            cand.append((p, r["g"], r))
        if not cand:
            break
        cand.sort(key=lambda c: (c[0], c[1]))
        r = cand[0][2]
        i = _free_ids(r["g"], cur, order, cap)[0]
        cur[i].add(key_of(r["g"], r["room"]))
        r["add"].append(i)
    for r in rows:
        r["after"] = round(win_iai(r["ours"] + len(r["add"]), r["others"], r["iai"]), 4)
        # 上限までの選択肢(＋0〜): 足す件数ごとの見込み。15日に代表が選ぶ
        r["options"] = [round(win_iai(r["ours"] + n, r["others"], r["iai"]), 4) for n in range(max(slot_max - r["both"], 0) + 1)]
    return rows


def days_to_actions(days, current):
    """管理画面の決定 → 登録で行う追加・取消。
    days: {稽古枠: {"ok": bool, "room": "judo"/"kenjo", "ids": [ID], "kenjo": [ID]}}
      (ids = その日に入れたいID。kenjo = そのうち柔剣道場に入れるID。room が "kenjo" なら全件が柔剣道場)
    ok=False の日は何もしない(今ある申込も取り消さない)。
    部屋を切り替えた日は、ids のIDがもう一方の部屋に入っていれば、それを取り消して申し込み直す(取消はこのときだけ。
    ids に無い申込(手で入れた分など)には触れない)。
    → {ID: {"add": [枠], "cancel": [枠]}}"""
    out = {}
    for g, v in (days or {}).items():
        if not v or not v.get("ok"):
            continue
        for i in v.get("ids") or []:
            i = int(i)
            k = target_key(g, v, i)
            other = g if k.endswith("柔剣") else key_of(g, "kenjo")
            have = current.get(i, set())
            if k not in have:
                if other in have:
                    out.setdefault(i, {"add": [], "cancel": []})["cancel"].append(other)
                out.setdefault(i, {"add": [], "cancel": []})["add"].append(k)
    return {i: {"add": sorted(set(a["add"])), "cancel": sorted(set(a["cancel"]))} for i, a in out.items()}


def history_lines(at, by, actions, counts_now=None):
    """IDごとの記録(1行1件)。by: "代表"/"21時の自動"/"23時の自動"。"""
    lines = []
    for i, a in sorted(actions.items()):
        for k in a.get("add", []):
            lines.append({"at": at, "id": i, "slot": k[:20], "room": "kenjo" if k.endswith("柔剣") else "judo",
                          "do": "add", "by": by, "count": (counts_now or {}).get(k)})
        for k in a.get("cancel", []):
            lines.append({"at": at, "id": i, "slot": k[:20], "room": "kenjo" if k.endswith("柔剣") else "judo",
                          "do": "cancel", "by": by, "count": (counts_now or {}).get(k)})
    return lines
