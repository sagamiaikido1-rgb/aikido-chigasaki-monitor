# -*- coding: utf-8 -*-
"""
合気道:寒川(寒川総合体育館 武道場畳・土曜 昼12:00-15:00)の抽選申込の流れ。

決まったこと(2026-12-01 代表と確認)
  - 申込期間は2か月前の1日5時〜14日。1つのIDで月4回まで。対象は土曜の昼だけ
    (昼が×の週は夕・夜に移さず、ほかの週に回す)
  - 初めは各土曜に2件ずつ(IDを公平に割り振る)。残りは予備
  - 期間中は毎日件数を読み、ほかの団体の申込が入った日には「足す案」(他団体の数だけ予備から)を
    管理画面とメールで代表に示す。代表が○を付けて確定すれば申し込む(2026-12-07 決定。それまでの「毎日23:30に自動で足す」から変更)
  - 代表が決めるのは14日18時まで。決めなかった分と、そのあとに入った他団体の分は自動で足す:
    14日23:00に、予備を2件だけ残して、他団体が入っている日にだけ見込みの低い日から順に配る(4件まで)。
    目標: 他団体がいない土曜は2件、他団体がいる土曜は4件(2026-12-14 決定。前は「2件＋他団体の数」)。
  - 1つの土曜に入れるのは4件まで(5団体のうち4件。件数を積み上げすぎないため。2026-12-12 決定)。他団体がいない日は2件のまま
    そのあと23:30と23:45にもう一度読み、新しく入った他団体の数だけ足す(締切は23:59)
  - 代表は管理画面「🗳 抽選申込」の寒川で、土曜ごとに○×を付けて確定する
    (Firestore lottery_requests/samukawa_YYYY-MM)。×の日には足さない。
    代表の確定がない月は、自動では何も申し込まない(12/2 決定。確定を受けてから申し込むのが礼儀)。
    例外: 代表とメールで決めた割り振り plan/samukawa_fixed_YYYY-MM.json がある月(2027年2月分)
  - 案は前の月の20日以降に前もって作る(管理画面で1日より前に確定できる)。確定の申込は1日5時から

モード(環境変数 FLOW_MODE)
  check    : 全IDの申込と各土曜の件数を読み、plan/samukawa_flow_YYYY-MM.json を作る(読むだけ)
  register : 管理画面の確定を受けて、確定の内容に足りない分を申し込む
  auto     : check のあと、競合に合わせて予備を足す(AUTO_STEP=daily|final|last)

安全のため
  - 実際に申し込むのは APPLY_MODE=run のときだけ。それ以外は dry(確定の手前で止まる)
  - ログには ID番号・日付・件数だけを出す(団体名・利用者番号は出さない。団体名はメールと Firestore だけ)
  - 取消はしない(×にした日に入っている申込は、メールで知らせるだけ)
"""

import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
MONTHLY_LIMIT = 4
BASE_PER_DAY = 2      # 初めに各土曜へ入れる件数
KEEP_FINAL = 2        # 14日23:00 の配分で残しておく予備
MAX_PER_DAY = 4       # 1つの土曜に入れる連盟側の申込の上限(5団体のうち4件まで。件数を積み上げすぎないため。2026-12-12 決定)
START = "12:00"
OUT_DIR = "plan"


# ---------------------------------------------------------------- 画面を使わない部分

def saturdays(year: int, month: int):
    d = date(year, month, 1)
    d += timedelta(days=(5 - d.weekday()) % 7)
    out = []
    while d.month == month:
        out.append(d.isoformat())
        d += timedelta(days=7)
    return out


def target_month(today: date, early: bool = False):
    """申込期間(1〜14日)なら2か月先の (年, 月)。そうでなければ None。
    early=True(案を前もって作る check だけ)のときは、20日以降なら次の申込期間の月(3か月先)を返す。"""
    if today.day > 14:
        if not (early and today.day >= 20):
            return None
        y, m = today.year, today.month + 3
        if m > 12:
            y, m = y + 1, m - 12
        return y, m
    y, m = today.year, today.month + 2
    if m > 12:
        y, m = y + 1, m - 12
    return y, m


def initial_plan(ids, days, per_day=BASE_PER_DAY, limit=MONTHLY_LIMIT, used=None):
    """各土曜に per_day 件ずつ、使った回数が少ないIDから順に割り振る(同じ日に同じIDは入れない)。"""
    used = dict(used or {})
    plan = {}
    for d in days:
        pick = []
        for _ in range(per_day):
            cand = [i for i in ids if i not in pick and used.get(i, 0) < limit]
            if not cand:
                break
            i = min(cand, key=lambda i: (used.get(i, 0), i))
            pick.append(i)
            used[i] = used.get(i, 0) + 1
        plan[d] = pick
    return plan


def load_fixed(ym):
    """代表とメールで決めた割り振り plan/samukawa_fixed_YYYY-MM.json ({"plan": {日付: [ID番号]}})。なければ None。"""
    try:
        with open(f"{OUT_DIR}/samukawa_fixed_{ym}.json", encoding="utf-8") as f:
            return {d: [int(i) for i in v] for d, v in json.load(f)["plan"].items()}
    except FileNotFoundError:
        return None


def fill_plan(ids, days, current, used, per_day=BASE_PER_DAY, limit=MONTHLY_LIMIT, fixed=None):
    """今の申込を残したまま、足りない日を per_day 件まで、使った回数の少ないIDで埋める(管理画面の「予定」)。"""
    used = dict(used)
    plan = {}
    for d in days:
        pick = list(current.get(d, []))
        for i in (fixed or {}).get(d, []):
            if i not in pick:
                pick.append(i)
                if i not in current.get(d, []):
                    used[i] = used.get(i, 0) + 1
        while len(pick) < per_day:
            cand = [i for i in ids if i not in pick and used.get(i, 0) < limit]
            if not cand:
                break
            i = min(cand, key=lambda i: (used.get(i, 0), i))
            pick.append(i)
            used[i] = used.get(i, 0) + 1
        plan[d] = pick
    return plan


def chance(ours: int, others: int) -> float:
    return 1.0 if ours + others == 0 else ours / (ours + others)


def remaining(ids, used):
    return {i: MONTHLY_LIMIT - used.get(i, 0) for i in ids}


def _take(day, current, rest, n):
    """その日にまだ入っていないIDを、残りの多い順に n 件選ぶ(rest を減らす)。"""
    out = []
    for _ in range(n):
        cand = [i for i, r in rest.items() if r > 0 and i not in current.get(day, []) and i not in out]
        if not cand:
            break
        i = max(cand, key=lambda i: (rest[i], -i))
        out.append(i)
        rest[i] -= 1
    return out


def goal_of(others_n):
    """その土曜の目標の件数。他団体がいなければ2件、いれば4件(上限)。
    2026-12-14 決定(前は「2件＋他団体の数」)。予備が十分あり、競合のある日に厚くするほうが当たりやすいため。"""
    return MAX_PER_DAY if others_n > 0 else BASE_PER_DAY


def competition_adds(days_ok, current, others, rest):
    """他団体が入った日を、目標(goal_of)まで足す。"""
    rest = dict(rest)
    adds = {}
    for d in days_ok:
        need = goal_of(others.get(d, 0)) - len(current.get(d, []))
        if need > 0:
            got = _take(d, current, rest, need)
            if got:
                adds[d] = got
    return adds


def final_adds(days_ok, current, others, rest, keep=KEEP_FINAL):
    """14日23:00: 予備を keep 件だけ残し、他団体が入っている日にだけ、見込みの低い日から1件ずつ配る。
    その日の目標(goal_of: 他団体がいれば4件)を超えて足さない。他団体がいない日には足さない(2026-12-12 決定)。"""
    rest = dict(rest)
    cur = {d: list(current.get(d, [])) for d in days_ok}
    adds = {}
    goal = {d: goal_of(others.get(d, 0)) for d in days_ok}
    while sum(rest.values()) > keep:
        order = sorted((d for d in days_ok if others.get(d, 0) > 0 and len(cur[d]) < goal[d]),
                       key=lambda d: (chance(len(cur[d]), others.get(d, 0)), len(cur[d]), d))
        for d in order:
            got = _take(d, cur, rest, 1)
            if got:
                cur[d] += got
                adds.setdefault(d, []).extend(got)
                break
        else:
            break   # どの日にも入れられない(同じIDは同じ日に1件)
    return adds


def decided_days(doc, days):
    """管理画面の確定から、○の日と、その日に入れるIDを返す。確定がなければ全部○。"""
    if not doc or not doc.get("days"):
        return list(days), {}
    ok = [d for d in days if (doc["days"].get(d) or {}).get("ok", True) is not False]
    want = {d: [int(x) for x in (doc["days"].get(d) or {}).get("ids", [])] for d in ok}
    return ok, want


def missing(want, current):
    """確定の内容に足りない分 {日: [ID]}。"""
    out = {}
    for d, ids in want.items():
        lack = [i for i in ids if i not in current.get(d, [])]
        if lack:
            out[d] = lack
    return out


def by_id(adds):
    out = {}
    for d, ids in sorted(adds.items()):
        for i in ids:
            out.setdefault(i, []).append(d)
    return out


def md(d: str) -> str:
    x = date.fromisoformat(d)
    return f"{x.month}/{x.day}(土)"


def mail_body(ym, days, current, others, adds, names, note="", hint=None):
    lines = [f"寒川 {int(ym[5:])}月分(武道場畳・土曜 昼12:00-15:00)の抽選申込", ""]
    if note:
        lines += [note, ""]
    if adds:
        lines.append("■ 今回 申し込んだ分")
        for d, ids in sorted(adds.items()):
            lines.append(f"  {md(d)} " + "、".join(names.get(i) or f"ID{i}" for i in ids))
        lines.append("")
    if hint:
        lines.append("■ 足す案(○を付けて確定すると申し込みます)")
        for d, ids in sorted(hint.items()):
            n = len(current.get(d, [])) + len(ids)
            lines.append(f"  {md(d)} ＋{len(ids)}件 " + "、".join(names.get(i) or f"ID{i}" for i in ids)
                         + f" → 見込み{round(chance(n, others.get(d, 0)) * 100)}%")
        lines.append("")
    lines.append("■ 今の申込(土曜ごと)")
    for d in days:
        ours = current.get(d, [])
        lines.append(f"  {md(d)} 連盟{len(ours)}件・他団体{others.get(d, 0)}件 → 見込み{round(chance(len(ours), others.get(d, 0)) * 100)}%")
        if ours:
            lines.append("      " + "、".join(names.get(i) or f"ID{i}" for i in ours))
    return "\n".join(lines)


# ---------------------------------------------------------------- 画面を使う部分

def read_state(browser, accounts, year, month):
    """全IDの申込(土曜昼の武道場畳)と、各土曜の件数を読む。"""
    import samukawa as sk
    import samukawa_apply as sa
    days = saturdays(year, month)
    current = {d: [] for d in days}
    used, names, counts, failed = {}, {}, {}, []
    order = {uid: k + 1 for k, uid in enumerate(sorted((a[1] for a in accounts), key=lambda u: (len(u), u)))}
    for n, (i, uid, pw) in enumerate(accounts):
        print(f"[ID{i}] 利用者番号の小さい順で{order[uid]}番目")
        if n:
            time.sleep(3)
        ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo", viewport={"width": 1280, "height": 1000})
        page = ctx.new_page()
        try:
            sk.login(page, uid, pw)
            names[i] = sk.header_name(page)
            sk.open_lottery_list(page)
            cards = sk.read_all_pages(page, max_pages=40)
            mine = [c for c in cards if (c["year"], c["month"]) == (year, month) and c["kind"] == "抽選"
                    and sk.classify(c["status"], c["kind"]) not in ("取消", "落選")]
            used[i] = len(mine)
            for c in mine:
                d = date(c["year"], c["month"], c["day"]).isoformat()
                if d in current and c["start"] == START and sa.ROOM in c["facility"].replace(" ", ""):
                    current[d].append(i)
            print(f"[ID{i}] {month}月の申込 {used[i]}件")
            if not counts:   # 件数は1つのIDで読めば足りる
                for d in days:
                    res, cn = sa.read_day(page, date.fromisoformat(d), START)
                    n_all, paren = cn.get(sa.ROOM, {}).get(START, (0, 0))
                    # 「武道場床+畳」の申込も畳を使うのでぶつかる。寒川は部屋ごとに別々に表示される(畳の件数には入らない。2026-12-14 確認)
                    both = cn.get("武道場床+畳", {}).get(START, (0, 0))[0]
                    floor = cn.get("武道場床", {}).get(START, (0, 0))[0]
                    counts[d] = {"all": n_all, "paren": paren, "both": both}
                    print(f"[件数] {md(d)} 昼 武道場畳 {n_all}件" + (f"(かっこ{paren})" if paren else "")
                          + f" / 武道場床+畳 {both}件 / 武道場床 {floor}件(床だけはぶつからない)")
        except sk.LoginFailed:
            failed.append(i)
            print(f"[エラー] ID{i} でログインできませんでした(再試行はしません)")
        except Exception as e:
            failed.append(i)
            print(f"[エラー] ID{i} の読み取りに失敗しました({type(e).__name__}: {str(e)[:80]})")
        finally:
            ctx.close()
    others = {d: others_of(counts.get(d, {}), len(current[d])) for d in days}
    return {"days": days, "current": current, "used": used, "names": names, "counts": counts,
            "others": others, "failed": failed}


def others_of(c, ours):
    """他団体の数 = (武道場畳の件数 − 連盟の申込) ＋ 武道場床+畳の件数。
    床+畳の申込も畳を使うのでぶつかる(2026-12-14 確認。それまでは床+畳を数えていなかった)。
    畳のセルのかっこの数が床+畳の申込を指す場合に二重に数えないよう、かっこと床+畳の大きいほうを足す。"""
    return max(c.get("all", 0) - ours, 0) + max(c.get("paren", 0), c.get("both", 0))


def apply_all(browser, accounts, adds, mode):
    """{日: [ID]} を1件ずつ申し込む。1件ごとにログインし直す(途中の申込が残ったまま次へ進まないため)。
    申込のあとは申込状況を読み直して確かめる。結果の行を返す。"""
    import samukawa as sk
    import samukawa_apply as sa
    acc = {i: (uid, pw) for i, uid, pw in accounts}
    done, lines = {}, []
    for i, ds in by_id(adds).items():
        if i not in acc:
            lines.append(f"ID{i}: 登録されていません")
            continue
        for d in ds:
            x = date.fromisoformat(d)
            ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo", viewport={"width": 1280, "height": 1000})
            page = ctx.new_page()
            try:
                sk.login(page, *acc[i])
                sk.open_lottery_list(page)
                cards = sk.read_all_pages(page, max_pages=40)
                why = sa.check_limits(cards, x.year, x.month, x.day, START)
                if why:
                    lines.append(f"ID{i} {md(d)}: 見送り({why})")
                    continue
                before = sa.count_slot(cards, x, START)
                r = sa.apply_one(page, x, START, confirm=(mode == "run"))
                if r == "sent":
                    ok = sa.verify(page, x, START, before)
                    lines.append(f"ID{i} {md(d)}: {'申込できました' if ok else '申込状況に載っていません(要確認)'}")
                    if ok:
                        done.setdefault(d, []).append(i)
                else:
                    lines.append(f"ID{i} {md(d)}: 試験(確定の手前で止めました)")
            except sk.LoginFailed:
                lines.append(f"ID{i}: ログインできませんでした")
                break
            except Exception as e:
                lines.append(f"ID{i} {md(d)}: 失敗({type(e).__name__}: {str(e)[:60]})")
            finally:
                ctx.close()
            time.sleep(3)
    for ln in lines:
        print("[申込]", ln)
    return done, lines


# ---------------------------------------------------------------- 実行

def plan_adds(ids, days_ok, plan, current, others, used):
    """管理画面の「足す予定」: 予定(今の申込を含む)を土台に、他団体の数だけ足す分。
    2026-12-02: 今の申込だけを土台にしていたため、他団体0件でも各日2件が「足す予定」に出て、
    確定で予定より多く申し込んでしまった(2/20・2/27 に計3件)。その直し。"""
    used2 = dict(used)
    for d, ids_ in plan.items():
        for i in ids_:
            if i not in current.get(d, []):
                used2[i] = used2.get(i, 0) + 1
    return competition_adds(days_ok, plan, others, remaining(ids, used2))


def save_plan(ym, st, doc, ok_days=None):
    days = st["days"]
    used = st["used"]
    ids = sorted(set(used) | set(i for v in st["current"].values() for i in v))
    plan = fill_plan(ids, days, st["current"], used, fixed=load_fixed(ym))
    adds_hint = plan_adds(ids, ok_days if ok_days is not None else days, plan, st["current"], st["others"], used)
    data = {
        "version": 1, "place": "samukawa", "ym": ym,
        "at": datetime.now(JST).strftime("%m/%d %H:%M"),
        "start": START, "limit": MONTHLY_LIMIT, "ids": ids,
        "days": days, "plan": plan, "current": st["current"],
        "counts": st["counts"], "others": st["others"],
        "used": {str(k): v for k, v in used.items()},
        "rest": {str(k): v for k, v in remaining(ids, used).items()},
        "add": adds_hint, "failed": st["failed"],
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    path = f"{OUT_DIR}/samukawa_flow_{ym}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"保存しました: {path}")
    return data


def fs_names(token, names):
    import register as rg
    if token and names:
        try:
            rg.fs_update("samukawa_names", {"names": {str(k): v for k, v in names.items() if v}},
                         token, collection="lottery_settings")
        except Exception as e:
            print(f"[注意] 団体名を管理画面に渡せませんでした({rg.err_text(e)})")


def gate():
    """GitHub の雲の上で動く下調べ。登録(register)は確定が「承認済み」のときだけ run=1 を返す。"""
    import register as rg
    flow = os.environ.get("FLOW", "check")
    if flow != "register":
        print("run=1")
        return
    ym = os.environ.get("FLOW_MONTH", "").strip()
    if not ym:
        t = target_month(datetime.now(JST).date())
        if not t:
            print("run=0")
            return
        ym = f"{t[0]}-{t[1]:02d}"
    try:
        token = rg.sign_in()
        doc = rg.fs_get(f"samukawa_{ym}", token) if token else None
    except Exception as e:
        print(f"::warning::確定を読めませんでした({rg.err_text(e)})", file=sys.stderr)
        doc = None
    now = datetime.now(JST)
    if now.day == 1 and now.hour < 5:   # 申込の受付は1日5時から。確定はそれまで待たせておく
        print("run=0")
        return
    print("run=" + ("1" if doc and doc.get("status") == "承認済み" else "0"))


def main():
    from playwright.sync_api import sync_playwright
    import register as rg
    import samukawa as sk
    import check_availability as ca

    flow = os.environ.get("FLOW_MODE", "check").strip()
    mode = os.environ.get("APPLY_MODE", "dry").strip()
    step = os.environ.get("AUTO_STEP", "daily").strip()
    ym = os.environ.get("FLOW_MONTH", "").strip()
    if ym:
        year, month = (int(x) for x in ym.split("-"))
    else:
        t = target_month(datetime.now(JST).date(), early=(flow == "check"))
        if not t:
            print("申込期間(1〜14日)ではないため、何もしません")
            return
        year, month = t
    ym = f"{year}-{month:02d}"
    if flow not in ("check", "register", "auto") or mode not in ("dry", "run"):
        print("[エラー] FLOW_MODE は check/register/auto、APPLY_MODE は dry/run です")
        sys.exit(1)
    print(f"寒川 {ym} / {flow} / {mode}" + (f" / {step}" if flow == "auto" else ""))

    accounts = sk.load_accounts()
    if not accounts:
        print("[エラー] SAMUKAWA_ACCOUNTS が登録されていません")
        sys.exit(1)
    token = None
    try:
        token = rg.sign_in()
    except Exception as e:
        print(f"[注意] 管理画面(Firestore)に入れません({rg.err_text(e)})")
    doc_id = f"samukawa_{ym}"
    doc = rg.fs_get(doc_id, token) if token else None

    if flow == "register":
        if not doc or doc.get("status") != "承認済み":
            print("確定(承認済み)がないため、何もしません")
            return
        rg.fs_update(doc_id, {"status": "登録中"}, token)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        st = read_state(browser, accounts, year, month)
        if len(st["failed"]) == len(accounts):
            print("[エラー] どのIDでも読めませんでした")
            if flow == "register":
                rg.fs_update(doc_id, {"status": "一部失敗"}, token)
            sys.exit(1)
        fs_names(token, st["names"])
        old_add = {}
        try:
            with open(f"{OUT_DIR}/samukawa_flow_{ym}.json", encoding="utf-8") as f:
                old_add = json.load(f).get("add") or {}
        except (OSError, ValueError):
            pass
        ok_days, want = decided_days(doc, st["days"])
        fixed = load_fixed(ym)
        if fixed:   # 代表と決めた割り振りは、確定の中身より先に入れる(×の日を除く)
            for d in ok_days:
                want[d] = list(dict.fromkeys(fixed.get(d, []) + want.get(d, [])))
        rest = remaining(sorted(st["used"]), st["used"])
        hint = competition_adds(ok_days, st["current"], st["others"], rest)

        adds, note = {}, ""
        if flow == "register":
            adds = missing(want, st["current"])
            note = "register"
        elif flow == "auto" and not (fixed or (doc and doc.get("days"))):
            note = "代表の確定がまだないため、申し込んでいません(件数を読んだだけ)。"
            print("[注意] 代表の確定がまだないため、申し込みません")
        elif flow == "auto":
            if step == "final":
                adds = final_adds(ok_days, st["current"], st["others"], rest)
                note = "final"
            else:
                # 2026-12-14: 締切前の自動追加では、確定の中身に足りない分を申し込み直さない
                # (手で取り消した申込を、古い確定の中身から申し込み直さないため。足りない分を申し込むのは確定のときだけ)
                adds = {}
                cur2 = {d: st["current"][d] + adds.get(d, []) for d in st["days"]}
                used2 = dict(st["used"])
                for ids_ in adds.values():
                    for i in ids_:
                        used2[i] = used2.get(i, 0) + 1
                # 2026-12-31: 管理画面で件数を1件に減らせるようにしたため、他団体がいない日には足さない(2件に戻さない)
                rivals = [d for d in ok_days if st["others"].get(d, 0) > 0]
                for d, ids_ in competition_adds(rivals, cur2, st["others"], remaining(sorted(st["used"]), used2)).items():
                    adds.setdefault(d, []).extend(ids_)
                note = "daily"
        done, lines = apply_all(browser, accounts, adds, mode) if adds else ({}, [])
        browser.close()

    for d, ids in done.items():
        st["current"][d] = sorted(set(st["current"][d]) | set(ids))
        for i in ids:
            st["used"][i] = st["used"].get(i, 0) + 1
    rest = remaining(sorted(st["used"]), st["used"])
    data = save_plan(ym, st, doc, ok_days)

    if flow == "register" and token:
        fail = any(("失敗" in ln or "要確認" in ln or "ログインでき" in ln) for ln in lines)
        rg.fs_update(doc_id, {"status": "一部失敗" if fail else ("登録済み" if mode == "run" else "確認のみ"),
                              "result": {"checked_at": datetime.now(JST).strftime("%m/%d %H:%M"),
                                         "lines": lines or ["足りない分はありませんでした"]}}, token)

    # 2026-12-06: 何も申し込まなかった回に「申し込みました」と書かない。申し込んだかどうかで文を分ける
    now_hm = datetime.now(JST).strftime("%m/%d %H:%M")
    if note == "register":
        note = (f"{now_hm} 管理画面の確定を受けて、足りない分を申し込みました。" if done
                else f"{now_hm} 管理画面の確定を確認しました。足りない分はなかったので、今回は申し込んでいません。")
    elif note == "final":
        note = (f"{now_hm}(締切日の最後の配分) 予備を{KEEP_FINAL}件残して、残りを見込みの低い日から申し込みました。" if done
                else f"{now_hm}(締切日の最後の配分) 配る予備や、足す必要のある日がなかったため、今回は申し込んでいません。")
    elif note == "daily":
        note = (f"{now_hm}の確認: 他団体の申込に合わせて、予備から申し込みました(下の「今回 申し込んだ分」)。" if done
                else f"{now_hm}の確認: 他団体の申込は増えていないため、今回は申し込んでいません。今の申込の状況をお知らせします。")
    xs = [d for d in st["days"] if d not in ok_days and st["current"].get(d)]
    if xs:
        note += "\n※ ×にした日にも申込が入っています(自動では取り消しません): " + "、".join(md(d) for d in xs)
    if flow == "check":   # 2026-12-07: 読むだけの回は、新しく「足す案」が出たときだけ代表に知らせる
        new_add = (data or {}).get("add") or {}
        if new_add and new_add != old_add and os.environ.get("SEND_MAIL", "1") != "0" and (doc or load_fixed(ym)):
            ca.send_mail(f"【合気道】寒川 {month}月 他団体の申込が入りました", mail_body(
                ym, st["days"], st["current"], st["others"], {}, st["names"],
                f"{now_hm}の確認: 他団体の申込が入った日があります。下の「足す案」を見て、管理画面の寒川で○を付けて「確定する」を押してください(14日18時まで)。\n"
                "決めなかった分は、14日23時に自動で足します。足したくない日は×を付けて確定してください。",
                hint=new_add))
            print("メールを送信しました。")
        return
    if done or (flow == "register") or os.environ.get("SEND_MAIL") == "1":
        if os.environ.get("SEND_MAIL", "1") != "0":
            ca.send_mail(f"【合気道】寒川 {month}月 抽選申込" + ("(申込あり)" if done else ""),
                         mail_body(ym, st["days"], st["current"], st["others"], done, st["names"], note))
            print("メールを送信しました。")


if __name__ == "__main__":
    gate() if sys.argv[1:] == ["gate"] else main()
