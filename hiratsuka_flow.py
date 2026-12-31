# -*- coding: utf-8 -*-
"""
合気道:平塚(総合体育館 第1武道場・日曜)の抽選申込の流れ。

決まったこと(2026-12-02 代表のメールと大川さん)
  - 申込期間は利用月の2か月前の1日〜末日。1つの団体で月5件まで(全施設の合計)
  - 予約サイトは 6:00〜23:00 だけ使える。毎月第4月曜(保守日)と年末年始は使えない
  - 相模合気道連盟は毎週日曜の昼(15〜17時)を「全面」で1件ずつ(どの団体が全面かは plan/hiratsuka_rules.json)
  - ほかの3団体は、1/2面を日曜ごとに1件だけ交代で。つまり毎週2件(残りは他団体が入ったときに足す分として持っておく。2026-12-12 代表了解。前は3団体とも毎週)
    昼が×の日は夕(17時)、夕も×なら夜(19時)。どれも×なら申し込まない
  - 残りの回数は持っておき、他団体の申込が入って見込みが95%を下回った日に、見込みがいちばん上がる申込を足す
    (足すのは1/2面だけ。連盟の全面は、他団体が入っても1つの日曜に1件まで。2026-12-31 決定。見込みの計算は win_chance。2026-12-05 「他団体の数だけ足す」から変更)
    足しても1つの日曜は4件まで(2026-12-12)
    他団体 = 同じ時間の(1/2面の全体 − こちら)と(全面の全体 − こちら)
  - 代表が管理画面「🗳 抽選申込」の平塚で○×を付けて「確定する」を押してから申し込む(確定のない月は申し込まない)
  - 期間中は毎日件数を読み、他団体が入れば「足す予定」として管理画面に出し、メールで知らせる(代表が確定し直す)
  - 最後に使える日(月末。第4月曜・年末年始を除く)の 21:30 と 22:30 は、代表の○×なしで「足す予定」を自動で申し込む
    (代表が○×で決めるのは、最後の日の18時まで。2026-12-07 決定)

モード(環境変数 FLOW_MODE)
  check    : 全団体の申込と、1/2面・全面の件数を読み、plan/hiratsuka_flow_YYYY-MM.json を作る(読むだけ)
             他団体が新しく入っていたら、知らせのメールを送る
  register : 管理画面の確定を受けて、確定の内容に足りない分を申し込む
  final    : 最後に使える日の夜。確定のあとに出た「足す予定」を申し込む

申込の単位は「ID番号@面」(例 "2@half"、"3@full")。同じキーが2つあれば、同じ枠に2件。
ログには ID番号・日付・件数だけを出す(団体名・利用者番号は出さない)。
"""

import json
import os
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
MONTHLY_LIMIT = 5
PER_SLOT_LIMIT = 2
FULL_PER_DAY = 1      # 全面は、他団体が入っても1つの日曜に1件まで(足すのは1/2面だけ。2026-12-31 決定)
STARTS = ("15:00", "17:00", "19:00")          # 昼・夕・夜(昼が×なら夕、夕も×なら夜)
SLOT_NAME = {"15:00": "昼", "17:00": "夕", "19:00": "夜"}
FACE = {"half": "1/2面", "full": "全面"}
OUT_DIR = "plan"


# ---------------------------------------------------------------- 画面を使わない部分

def sundays(year: int, month: int):
    d = date(year, month, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    out = []
    while d.month == month:
        out.append(d.isoformat())
        d += timedelta(days=7)
    return out


def apply_month(today: date, nxt: bool = False):
    """今の申込期間の月(2か月先)。nxt=True なら次の申込期間の月(3か月先。案を前もって作るとき)。"""
    y, m = today.year, today.month + (3 if nxt else 2)
    while m > 12:
        y, m = y + 1, m - 12
    return y, m


def closed_day(d: date) -> bool:
    """予約サイトが使えない日: 第4月曜(保守日)と年末年始(12/29〜1/3)。"""
    if d.weekday() == 0 and 22 <= d.day <= 28:
        return True
    return (d.month == 12 and d.day >= 29) or (d.month == 1 and d.day <= 3)


def last_open_day(year: int, month: int) -> date:
    """その月(申込をする月)のうち、予約サイトが使える最後の日。"""
    d = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1))
    while closed_day(d):
        d -= timedelta(days=1)
    return d


def key(i: int, face: str) -> str:
    return f"{i}@{face}"


def parse_key(k: str):
    i, f = k.split("@")
    return int(i), f


def pick_start(half_counts, full_counts, m, d):
    """その日に申し込む時間。昼 → 夕 → 夜 の順に、×・休館でない最初の時間。"""
    for s in STARTS:
        v = half_counts.get((m, d, s), full_counts.get((m, d, s)))
        if isinstance(v, int):
            return s
    return None


ROTATE_FROM = (2027, 2)   # 1/2面の交代の起点(2027年2月は ID の若い順に 1→2→4)


def base_plan(ids, zenmen, days, slot):
    """各日曜に、全面の団体は全面で1件ずつ。ほかの団体は1/2面を1件だけ、日曜ごとに交代で(2026-12-12 代表了解)。
    交代は使える日曜の順に ID の若い順。月が変わると、前の月の続きの団体から始める(月の日曜の数のちがいで偏らないよう、目安)。"""
    plan = {d: [] for d in days}
    ok = [d for d in days if slot.get(d)]
    halves = [i for i in ids if i not in zenmen]
    start = 0
    if ok and halves:
        y, m = (int(x) for x in ok[0][:7].split("-"))
        yy, mm = ROTATE_FROM
        while (yy, mm) < (y, m):            # 前の月までの日曜の数だけ進める(2027年2月は使える日曜が3回)
            start += 3 if (yy, mm) == ROTATE_FROM else len(sundays(yy, mm))
            yy, mm = (yy + 1, 1) if mm == 12 else (yy, mm + 1)
    for n, d in enumerate(ok):
        plan[d] = [key(i, "full") for i in ids if i in zenmen]
        if halves:
            plan[d].append(key(halves[(start + n) % len(halves)], "half"))
    return plan


def rest_after(ids, used, plan, current):
    """予定(まだ申し込んでいない分)を入れたあとの残り回数。"""
    rest = {i: MONTHLY_LIMIT - used.get(i, 0) for i in ids}
    for d, ks in plan.items():
        cur = Counter(current.get(d, []))
        for k, n in Counter(ks).items():
            extra = n - cur.get(k, 0)
            if extra > 0:
                rest[parse_key(k)[0]] -= extra
    return rest


TARGET = 0.95        # 見込みがこれより低い日に、残りの回数から足す案を出す(2026-12-05)
MAX_PER_DAY = 4      # 1つの日曜は、足しても4件まで(2026-12-12 代表了解)


def win_chance(oh: int, of: int, th: int, tf: int) -> float:
    """こちらが1/2面を1つでも、または全面を取れる見込み。
    すべての申込(こちら1/2面 oh・全面 of、他団体1/2面 th・全面 tf)をくじ引きのように1列に並べ、前から順に
    1/2面は空きがあれば当たり(1面使う)、全面は2面とも空いていれば当たり(2面使う)、として数える。
    平塚の抽選の実際の順番(全面を先に抽選するか等)は分からないので、目安。"""
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def go(oh, of, th, tf, free):
        n = oh + of + th + tf
        if free == 0 or n == 0:
            return 0.0
        p = 0.0
        if oh:
            p += oh / n * 1.0
        if of:
            p += of / n * (1.0 if free == 2 else go(oh, of - 1, th, tf, free))
        if th:
            p += th / n * go(oh, of, th - 1, tf, free - 1)
        if tf:
            p += tf / n * (go(oh, of, th, tf - 1, 0) if free == 2 else go(oh, of, th, tf - 1, free))
        return p

    if oh + of == 0:
        return 0.0
    return go(oh, of, th, tf, 2)


def chance_of(keys, oth):
    c = Counter(parse_key(k)[1] for k in keys)
    return win_chance(c["half"], c["full"], oth.get("half", 0), oth.get("full", 0))


def compete_adds(days_ok, plan, current, others, rest, zenmen, target=TARGET):
    """見込みが target より低い日に、見込みがいちばん上がる申込を1件ずつ足す(見込みの低い日から順に)。
    others は {日: {"half": 他団体の1/2面, "full": 他団体の全面}}。1/2面は同じ団体の同じ枠に2件まで、全面は1件まで。"""
    rest = dict(rest)
    now = {d: list((Counter(plan.get(d, [])) | Counter(current.get(d, []))).elements()) for d in days_ok if plan.get(d)}
    adds = {}
    while True:
        low = sorted((chance_of(now[d], others.get(d, {})), d) for d in now if chance_of(now[d], others.get(d, {})) < target)
        picked = False
        for p0, d in low:
            if len(now[d]) >= MAX_PER_DAY:
                continue
            best = None
            for i, r in rest.items():
                if r <= 0:
                    continue
                k = key(i, "full" if i in zenmen else "half")
                if Counter(now[d])[k] >= (FULL_PER_DAY if i in zenmen else PER_SLOT_LIMIT):
                    continue
                p1 = chance_of(now[d] + [k], others.get(d, {}))
                if p1 <= p0 + 1e-9:
                    continue
                cand = (-p1, 0 if i not in zenmen else 1, -r, i, k)   # 見込みが上がる順、同じなら1/2面・残りの多い団体
                best = min(best, cand) if best else cand
            if best:
                _, _, _, i, k = best
                now[d].append(k)
                adds.setdefault(d, []).append(k)
                rest[i] -= 1
                picked = True
                break
        if not picked:
            return adds


def decided(doc, days):
    """管理画面の確定から、○の日と、その日に入れる申込(キーの並び)を返す。確定がなければ (None, {})。"""
    if not doc or not doc.get("days"):
        return None, {}
    ok = [d for d in days if (doc["days"].get(d) or {}).get("ok", True) is not False]
    want = {d: list((doc["days"].get(d) or {}).get("items", [])) for d in ok}
    return ok, want


def confirmed_plan(plan, want):
    """いつもの案のうち、管理画面で確定した日は、確定した申込(件数を変えた分も)に置き換える(2026-12-31)。
    使えない日(案が空)と、確定の中身が空の日は、案のまま。"""
    return {d: (list(want[d]) if ks and want.get(d) else ks) for d, ks in plan.items()}


def missing(want, current):
    """確定の内容に足りない分 {日: [キー]}(同じキーの2件目も数える)。"""
    out = {}
    for d, ks in want.items():
        lack = Counter(ks) - Counter(current.get(d, []))
        if lack:
            out[d] = sorted(lack.elements())
    return out


def md(d: str) -> str:
    x = date.fromisoformat(d)
    return f"{x.month}/{x.day}({'月火水木金土日'[x.weekday()]})"


def label(k, names):
    i, f = parse_key(k)
    return (names.get(i) or f"ID{i}") + ("(全面)" if f == "full" else "")


def mail_body(ym, st, adds, names, note=""):
    lines = [f"平塚 {int(ym[5:])}月分(総合体育館 第1武道場・日曜)の抽選申込", ""]
    if note:
        lines += [note, ""]
    if adds:
        lines.append("■ " + ("今回 申し込んだ分" if st.get("applied") else "足す予定(他団体の申込が入った日)"))
        for d, ks in sorted(adds.items()):
            lines.append(f"  {md(d)} {SLOT_NAME.get(st['slot'].get(d), '')} " + "、".join(label(k, names) for k in ks))
        lines.append("")
    lines.append("■ 今の申込(日曜ごと)")
    for d in st["days"]:
        s = st["slot"].get(d)
        if not s:
            lines.append(f"  {md(d)} 申込できない日(×・休館)")
            continue
        cur = st["current"].get(d, [])
        sp = st.get("split", {}).get(d, {})
        lines.append(f"  {md(d)} {SLOT_NAME[s]} 連盟側{len(cur)}件・他団体{st['others'].get(d, 0)}件"
                     f"(うち全面{sp.get('full', 0)}件)→ 見込み{round(chance_of(cur, sp) * 100)}%")
        if cur:
            lines.append("      " + "、".join(label(k, names) for k in cur))
    return "\n".join(lines)


# ---------------------------------------------------------------- 画面を使う部分

def read_state(browser, accounts, year, month, zenmen):
    """全団体の申込(第1武道場・日曜)と、1/2面・全面の件数を読む。"""
    import hiratsuka as ht
    import hiratsuka_apply as ha
    import hiratsuka_status as hs
    days = sundays(year, month)
    used, names, failed = {}, {}, []
    rows_by_id = {}
    counts = {"half": None, "full": None}
    for n, (i, uid, pw) in enumerate(accounts):
        if n:
            time.sleep(3)
        ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo", viewport={"width": 1280, "height": 1000})
        page = ctx.new_page()
        try:
            ht.login(page, uid, pw)
            names[i] = ht.header_name(page)
            rows = ht.read_list(page, ["抽選申込内容の確認と削除", "抽選申込内容", "当選確認"])
            rows_by_id[i] = rows
            used[i] = len(ha.pending(rows, month))
            print(f"[ID{i}] {month}月の申込 {used[i]}件")
            for f in ("half", "full"):
                if counts[f] is None:
                    try:
                        counts[f] = hs.read_counts(page, year, month, FACE[f])
                        print(f"[件数] {FACE[f]}の表を読みました(ID{i})")
                    except hs.NotHalfRoom:
                        pass
                    except Exception as e:
                        print(f"[注意] {FACE[f]}の表を読めませんでした({type(e).__name__})")
        except Exception as e:
            failed.append(i)
            print(f"[エラー] ID{i} の読み取りに失敗しました({type(e).__name__})")
        finally:
            ctx.close()
    half, full = counts["half"] or {}, counts["full"] or {}
    slot, current, others, tally, split = {}, {}, {}, {}, {}
    for d in days:
        x = date.fromisoformat(d)
        s = pick_start(half, full, x.month, x.day)
        slot[d] = s
        current[d] = []
        if not s:
            continue
        mine = {"half": 0, "full": 0}
        for i, rows in rows_by_id.items():
            for f in ("half", "full"):
                c = ha.count_slot(rows, x.month, x.day, s, FACE[f])
                current[d] += [key(i, f)] * c
                mine[f] += c
        h, fu = half.get((x.month, x.day, s)), full.get((x.month, x.day, s))
        split[d] = {"half": max((h if isinstance(h, int) else 0) - mine["half"], 0),
                    "full": max((fu if isinstance(fu, int) else 0) - mine["full"], 0)}
        others[d] = split[d]["half"] + split[d]["full"]
        tally[d] = {"half": h if isinstance(h, int) else None, "full": fu if isinstance(fu, int) else None}
        print(f"[件数] {md(d)} {SLOT_NAME[s]} 1/2面{h}件・全面{fu}件(こちら{len(current[d])}件 → 他団体{others[d]}件)")
    return {"days": days, "slot": slot, "current": current, "others": others, "split": split, "tally": tally,
            "used": used, "names": names, "failed": failed, "counts_ok": bool(counts["half"]) and bool(counts["full"])}


def apply_all(browser, accounts, adds, slot, mode):
    """{日: [キー]} を1件ずつ申し込む(1件ごとにログインし直す)。結果の行を返す。"""
    import hiratsuka as ht
    import hiratsuka_apply as ha
    acc = {i: (uid, pw) for i, uid, pw in accounts}
    done, lines = {}, []
    for d, ks in sorted(adds.items()):
        x = date.fromisoformat(d)
        s = slot.get(d)
        for k in ks:
            i, f = parse_key(k)
            if i not in acc or not s:
                lines.append(f"ID{i} {md(d)}: 見送り(登録がない、または申込できない日)")
                continue
            ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo", viewport={"width": 1280, "height": 1000})
            page = ctx.new_page()
            try:
                ht.login(page, *acc[i])
                rows = ht.read_list(page, ["抽選申込内容の確認と削除", "抽選申込内容", "当選確認"])
                why = ha.check_limits(rows, x.month, x.day, s, FACE[f])
                if why:
                    lines.append(f"ID{i} {md(d)} {FACE[f]}: 見送り({why})")
                    continue
                before = ha.count_slot(rows, x.month, x.day, s, FACE[f])
                r, page = ha.apply_one(page, x.year, x.month, x.day, s, FACE[f], confirm=(mode == "run"))
                if r == "sent":
                    ok = ha.verify(page, x.month, x.day, s, FACE[f], before)
                    lines.append(f"ID{i} {md(d)} {SLOT_NAME[s]} {FACE[f]}: {'申込できました' if ok else '一覧に載っていません(要確認)'}")
                    if ok:
                        done.setdefault(d, []).append(k)
                else:
                    lines.append(f"ID{i} {md(d)} {SLOT_NAME[s]} {FACE[f]}: 試験(確定の手前で止めました)")
            except Exception as e:
                lines.append(f"ID{i} {md(d)} {FACE[f]}: 失敗({type(e).__name__}: {str(e)[:50]})")
            finally:
                ctx.close()
            time.sleep(3)
    for ln in lines:
        print("[申込]", ln)
    return done, lines


# ---------------------------------------------------------------- 実行

def load_rules():
    try:
        with open(f"{OUT_DIR}/hiratsuka_rules.json", encoding="utf-8") as f:
            return {int(i) for i in json.load(f).get("zenmen_ids", [])}
    except FileNotFoundError:
        return set()


def save_plan(ym, st, ids, zenmen, doc):
    plan = base_plan(ids, zenmen, st["days"], st["slot"])
    ok_days, want = decided(doc, st["days"])
    plan = confirmed_plan(plan, want)
    ok_days = ok_days if ok_days is not None else [d for d in st["days"] if st["slot"].get(d)]
    rest = rest_after(ids, st["used"], plan, st["current"])
    adds = compete_adds(ok_days, plan, st["current"], st["split"], rest, zenmen)
    chance, chance_after = {}, {}
    for d in st["days"]:
        if not plan.get(d):
            continue
        base = list((Counter(plan[d]) | Counter(st["current"].get(d, []))).elements())
        chance[d] = round(chance_of(base, st["split"].get(d, {})) * 100)
        if adds.get(d):
            chance_after[d] = round(chance_of(base + adds[d], st["split"].get(d, {})) * 100)
    data = {
        "version": 1, "place": "hiratsuka", "ym": ym,
        "at": datetime.now(JST).strftime("%m/%d %H:%M"),
        "limit": MONTHLY_LIMIT, "ids": ids, "zenmen": sorted(zenmen),
        "days": st["days"], "slot": st["slot"], "plan": plan, "current": st["current"],
        "tally": st["tally"], "others": st["others"],
        "used": {str(k): v for k, v in st["used"].items()},
        "rest": {str(k): v for k, v in rest.items()},
        "add": adds, "failed": st["failed"], "counts_ok": st["counts_ok"],
        "others_split": st["split"], "chance": chance, "chance_after": chance_after, "target": round(TARGET * 100),
        "last_day": last_open_day(*map(int, apply_month_of(ym))).isoformat(),
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    path = f"{OUT_DIR}/hiratsuka_flow_{ym}.json"
    old = {}
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except Exception:
        pass
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"保存しました: {path}")
    return data, old


def apply_month_of(ym: str):
    """利用月 YYYY-MM → 申込をする月 (年, 月)(2か月前)。"""
    y, m = (int(x) for x in ym.split("-"))
    m -= 2
    if m < 1:
        y, m = y - 1, m + 12
    return y, m


def gate():
    """GitHub の雲の上で動く下調べ。予約サイトの時間外・確定なし・最後の日でない、なら run=0。"""
    import register as rg
    now = datetime.now(JST)
    flow = os.environ.get("FLOW", "check")
    if not (6 <= now.hour < 23) or closed_day(now.date()):
        print("run=0")
        return
    if flow == "check":
        print("run=1")
        return
    y, m = apply_month(now.date())
    ym = os.environ.get("FLOW_MONTH", "").strip() or f"{y}-{m:02d}"
    if flow == "final" and now.date() != last_open_day(*apply_month_of(ym)):
        print("run=0")
        return
    try:
        token = rg.sign_in()
        doc = rg.fs_get(f"hiratsuka_{ym}", token) if token else None
    except Exception as e:
        print(f"::warning::確定を読めませんでした({rg.err_text(e)})", file=sys.stderr)
        doc = None
    if flow == "register":
        print("run=" + ("1" if doc and doc.get("status") == "承認済み" else "0"))
    else:
        print("run=" + ("1" if doc and doc.get("days") else "0"))


def main():
    from playwright.sync_api import sync_playwright
    import hiratsuka as ht
    import register as rg
    import check_availability as ca

    flow = os.environ.get("FLOW_MODE", "check").strip()
    mode = os.environ.get("APPLY_MODE", "dry").strip()
    now = datetime.now(JST)
    ym = os.environ.get("FLOW_MONTH", "").strip()
    if not ym:
        y, m = apply_month(now.date(), nxt=(os.environ.get("FLOW_NEXT") == "1"))
        ym = f"{y}-{m:02d}"
    year, month = (int(x) for x in ym.split("-"))
    if flow not in ("check", "register", "final") or mode not in ("dry", "run"):
        print("[エラー] FLOW_MODE は check/register/final、APPLY_MODE は dry/run です")
        sys.exit(1)
    if not (6 <= now.hour < 23):
        print("平塚の予約サイトが使えない時間です(6:00〜23:00)。何もしません")
        return
    print(f"平塚 {ym} / {flow} / {mode}")

    accounts = ht.load_accounts()
    if not accounts:
        print("[エラー] HIRATSUKA_ACCOUNTS が登録されていません")
        sys.exit(1)
    ids = [a[0] for a in accounts]
    zenmen = load_rules()
    token = None
    try:
        token = rg.sign_in()
    except Exception as e:
        print(f"[注意] 管理画面(Firestore)に入れません({rg.err_text(e)})")
    doc_id = f"hiratsuka_{ym}"
    doc = rg.fs_get(doc_id, token) if token else None

    if flow == "register":
        if not doc or doc.get("status") != "承認済み":
            print("確定(承認済み)がないため、何もしません")
            return
        rg.fs_update(doc_id, {"status": "登録中"}, token)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        st = read_state(browser, accounts, year, month, zenmen)
        if len(st["failed"]) == len(accounts):
            print("[エラー] どの団体でも読めませんでした")
            if flow == "register":
                rg.fs_update(doc_id, {"status": "一部失敗"}, token)
            sys.exit(1)
        if token and st["names"]:
            try:
                rg.fs_update("hiratsuka_names", {"names": {str(k): v for k, v in st["names"].items() if v}},
                             token, collection="lottery_settings")
            except Exception as e:
                print(f"[注意] 団体名を管理画面に渡せませんでした({rg.err_text(e)})")
        ok_days, want = decided(doc, st["days"])
        plan = confirmed_plan(base_plan(ids, zenmen, st["days"], st["slot"]), want)
        rest = rest_after(ids, st["used"], plan, st["current"])
        hint = compete_adds(ok_days or [], plan, st["current"], st["split"], rest, zenmen)
        adds, note = {}, ""
        if flow == "register":
            adds = missing(want, st["current"])
            note = "管理画面の確定を受けて申し込みました。"
        elif flow == "final":
            adds = {d: ks for d, ks in hint.items() if d in (ok_days or [])}
            note = "締切前の最後の確認です。他団体の申込に合わせて、代表の○×なしで申し込みました。"
        done, lines = apply_all(browser, accounts, adds, st["slot"], mode) if adds else ({}, [])
        browser.close()

    for d, ks in done.items():
        st["current"][d] = st["current"].get(d, []) + ks
        for k in ks:
            i = parse_key(k)[0]
            st["used"][i] = st["used"].get(i, 0) + 1
    data, old = save_plan(ym, st, ids, zenmen, doc)

    if flow == "register" and token:
        fail = any(("失敗" in ln or "要確認" in ln) for ln in lines)
        rg.fs_update(doc_id, {"status": "一部失敗" if fail else ("登録済み" if mode == "run" else "確認のみ"),
                              "result": {"checked_at": datetime.now(JST).strftime("%m/%d %H:%M"),
                                         "lines": lines or ["足りない分はありませんでした"]}}, token)

    if os.environ.get("SEND_MAIL", "1") == "0":
        return
    subject = f"【合気道】平塚 {month}月 抽選申込"
    if done:
        st["applied"] = True
        ca.send_mail(subject + "(申込あり)", mail_body(ym, st, done, st["names"], note))
        print("メールを送信しました。")
    elif flow == "check" and doc and data["add"] and data["add"] != (old.get("add") or {}):
        ca.send_mail(subject + "(他団体の申込が入りました)", mail_body(
            ym, st, data["add"], st["names"],
            "他団体の申込が入った日があります。管理画面の平塚で内容を確かめ、「変更を確定する」を押してください。"
            f"\n代表が決めるのは、最後の日 {md(data['last_day'])} の18時までです。決めなかった分は、その日の21:30・22:30に自動で申し込みます。"))
        print("メールを送信しました。")


if __name__ == "__main__":
    gate() if sys.argv[1:] == ["gate"] else main()
