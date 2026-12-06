# -*- coding: utf-8 -*-
"""
合気道:管理画面「🗳 抽選申込」で代表が押した「この内容で申し込む」を受けて、抽選申込を登録する。

  python register.py check   … Firestore の lottery_requests/{年月} を見て、処理が必要なら run=1 を出力(軽い・ブラウザ不要)
  python register.py run     … 全IDの今の申込(抽選待ち)と、確定した案を比べ、足りない申込を追加・余分な申込を取消する

いまは「確認のみ」の段階(REGISTER_MODE=dry 既定):
  追加・取消の予定を計算して、管理画面とメールに出すだけ。実際の申込・取消はしない。
  (申込トレイ〜確定の画面が11/1に分かったら、apply_changes() を実装して REGISTER_MODE=live にする)

Firestore への読み書きは、管理画面と同じ管理者ログイン(FIREBASE_EMAIL / FIREBASE_PASSWORD)で行う。
ログには ID・パスワード・団体名は出さない。
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime

API_KEY = "AIzaSyBfhzD-KOcyAneUEHDeAYx1WB7Tcefc1So"   # 管理画面(公開ページ)に書かれている公開用キー
PROJECT = "sagami-aikido-b5961"
COLLECTION = "lottery_requests"
FS_BASE = f"https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents"


# ---------------------------------------------------------------- Firestore(REST)

def _http(method, url, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


def err_text(e):
    """エラーの短い説明(HTTPなら番号と理由。パスワードなどは含まない)。"""
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = json.loads(e.read().decode() or "{}")
            msg = (body.get("error") or {}).get("message") or (body.get("error") or {}).get("status") or ""
        except Exception:
            msg = ""
        return f"HTTP {e.code} {msg}".strip()
    return type(e).__name__


def sign_in():
    email, pw = os.environ.get("FIREBASE_EMAIL", ""), os.environ.get("FIREBASE_PASSWORD", "")
    if not email or not pw:
        return None
    r = _http("POST", f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={API_KEY}",
              {"email": email, "password": pw, "returnSecureToken": True})
    return r["idToken"]


def decode(v):
    """Firestore の型付きの値 → Python の値"""
    if "stringValue" in v:
        return v["stringValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "booleanValue" in v:
        return v["booleanValue"]
    if "timestampValue" in v:
        return v["timestampValue"]
    if "nullValue" in v:
        return None
    if "arrayValue" in v:
        return [decode(x) for x in v["arrayValue"].get("values", [])]
    if "mapValue" in v:
        return {k: decode(x) for k, x in v["mapValue"].get("fields", {}).items()}
    return None


def encode(x):
    if x is None:
        return {"nullValue": None}
    if isinstance(x, bool):
        return {"booleanValue": x}
    if isinstance(x, int):
        return {"integerValue": str(x)}
    if isinstance(x, float):
        return {"doubleValue": x}
    if isinstance(x, str):
        return {"stringValue": x}
    if isinstance(x, (list, tuple)):
        return {"arrayValue": {"values": [encode(i) for i in x]}}
    if isinstance(x, dict):
        return {"mapValue": {"fields": {k: encode(v) for k, v in x.items()}}}
    return {"stringValue": str(x)}


def fs_get(ym, token, collection=COLLECTION):
    try:
        r = _http("GET", f"{FS_BASE}/{collection}/{ym}?key={API_KEY}", token=token)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return {k: decode(v) for k, v in r.get("fields", {}).items()}


def fs_update(ym, fields, token, collection=COLLECTION):
    mask = "&".join(f"updateMask.fieldPaths={k}" for k in fields)
    _http("PATCH", f"{FS_BASE}/{collection}/{ym}?key={API_KEY}&{mask}",
          {"fields": {k: encode(v) for k, v in fields.items()}}, token=token)


# ---------------------------------------------------------------- 判定

def target_month(today: date):
    """今が申込期間(1〜15日)なら2か月先の月、そうでなければ None。"""
    if today.day > 15:
        return None
    y, m = today.year, today.month + 2
    if m > 12:
        y, m = y + 1, m - 12
    return f"{y}-{m:02d}"


MAX_RETRY = 3   # 一部失敗のとき、自動でやり直す回数


def needs_run(doc, reprocess=False):
    """処理するか。reprocess=True(手動実行の「もう一度処理する」)なら、処理済みの確定ももう一度処理する。
    ただし登録中(別の実行が動いている)のときは処理しない。"""
    if not doc or not (doc.get("applications") or doc.get("actions") or doc.get("days")):   # 保持分の確定は actions だけのことがある
        return False
    if reprocess:
        return doc.get("status") != "登録中"
    if doc.get("status") == "一部失敗" and int(doc.get("retries") or 0) <= MAX_RETRY:
        return True   # 合わなかった分だけ、もう一度(今の申込と確定の差だけを申し込むので、入った分は二重にならない)
    return doc.get("status") == "承認済み" and \
        int(doc.get("revision") or 0) > int(doc.get("processed_revision") or 0)


def diff(desired, current):
    """desired/current: {ID番号: set("YYYY-MM-DD HHMM-HHMM")} → (追加 {ID: [...]}, 取消 {ID: [...]})"""
    add, cancel = {}, {}
    for i in sorted(set(desired) | set(current)):
        a = sorted(desired.get(i, set()) - current.get(i, set()))
        c = sorted(current.get(i, set()) - desired.get(i, set()))
        if a:
            add[i] = a
        if c:
            cancel[i] = c
    return add, cancel


def planned_changes(doc, current):
    """代表代行が確定した内容から、実際に行う追加・取消を決める。
    doc["actions"] = {"ID番号": {"add": [枠], "cancel": [枠]}} (管理画面の新しい形)
      → 書いてあるものだけを行う。今すでにある追加・もう無い取消は飛ばす。
    actions が無い(前の形 applications だけ)のときは、足りない分の追加だけを行い、取消は一切しない。
    どちらの場合も、確定した表に書かれていない申込(手で入れた分など)には触れない(11/1の反省)。
    → (追加 {ID: [...]}, 取消 {ID: [...]})"""
    add, cancel = {}, {}
    if doc.get("days"):   # 2026-11-19 の新しい形: 日ごとの○×と部屋、その日に入れるID
        import simple
        for i, a in simple.days_to_actions(doc["days"], current).items():
            if a["add"]:
                add[i] = a["add"]
            if a["cancel"]:
                cancel[i] = a["cancel"]
        return add, cancel
    acts = doc.get("actions")
    if "actions" in doc:   # 新しい形(空でも、書いていないものは何もしない)
        acts = acts or {}
        for k, v in acts.items():
            i = int(k)
            a = [x for x in (v or {}).get("add", []) if x not in current.get(i, set())]
            c = [x for x in (v or {}).get("cancel", []) if x in current.get(i, set())]
            if a:
                add[i] = sorted(a)
            if c:
                cancel[i] = sorted(c)
        return add, cancel
    desired = {int(k): set(v) for k, v in (doc.get("applications") or {}).items()}
    add, _ = diff(desired, current)
    return add, {}


def row_slot(r, y, m):
    """抽選申込一覧の1行 → 枠の文字列。総合体育館の柔道場・柔剣道場以外(市体育館など)は None。"""
    if (r["year"], r["month"]) != (y, m) or "総合体育館" not in r["text"]:
        return None
    if "柔剣道場" in r["text"]:
        room = " 柔剣"
    elif "柔道場" in r["text"]:
        room = ""
    else:
        return None
    return f"{y}-{m:02d}-{r['day']:02d} {r['start']}-{r['end']}{room}"


ACTIVE = ("抽選待ち", "抽選中", "受付")


def read_current(browser, accounts, y, m, only=0):
    """全IDの今の申込(抽選待ち。総合体育館の柔道場・柔剣道場のみ)。→ ({ID: set(枠)}, 読めなかったID, {ID: 団体名})"""
    import lottery_check as lc
    import plan
    current, failed = defaultdict(set), []
    for (i, uid, pw) in accounts:
        if only and i != only:
            continue
        if i > 1:
            time.sleep(3)
        try:
            for r in plan.read_lottery_only(browser, uid, pw, [(y, m)]):
                k = row_slot(r, y, m)
                if k and any(w in r["status"] for w in ACTIVE):
                    current[i].add(k)
        except Exception as e:
            failed.append(i)
            print(f"[エラー] ID{i} を読めませんでした({type(e).__name__})")
    names = {i: lc.GROUP_NAMES.get(uid, "") for (i, uid, _p) in accounts}
    return current, failed, names


def read_rules(token):
    """管理画面で代表が決める設定(lottery_settings/rules)。読めなければ空。"""
    try:
        return fs_get("rules", token, collection="lottery_settings") or {}
    except Exception as e:
        print(f"[設定] 読めませんでした({err_text(e)})。既定値で進めます")
        return {}


def slot_text(s):
    d = date.fromisoformat(s[:10])
    return f"{d.month}/{d.day}({'月火水木金土日'[d.weekday()]}){s[11:13]}時" + ("・柔剣道場" if s.endswith(" 柔剣") else "")


# ---------------------------------------------------------------- 実行

def apply_changes(browser, uid, pw, year, month, adds, cancels, stop_before=False, notice=False, skipped=None):
    """1つのIDで、取消 → 追加 を行う(apply.py)。→ (追加した数, 取消した数)
    notice=True(テスト)のときは、経過を Actions の注記にも出す(実行結果の画面ですぐ見られるように)。"""
    import apply
    log = (lambda t: print("::notice::" + t.strip())) if notice else print
    return apply.apply_for_account(browser, uid, pw, year, month, adds, cancels, log, stop_before, skipped)


def names_test():
    """管理画面の団体名(lottery_settings/names)を、ログイン・読み・書きの順に確かめる。"""
    try:
        token = sign_in()
        print("::notice::[診断] 管理者ログイン OK" if token else "::error::[診断] FIREBASE_EMAIL/PASSWORD が未登録")
    except Exception as e:
        print(f"::error::[診断] 管理者ログイン 失敗 ({err_text(e)})")
        return
    try:
        r = _http("GET", f"{FS_BASE}/lottery_settings/names?key={API_KEY}", token=token)
        n = len(decode(r.get("fields", {}).get("names", {"mapValue": {}})) or {})
        print(f"::notice::[診断] 団体名の読み取り OK({n}件)")
    except Exception as e:
        print(f"::warning::[診断] 団体名の読み取り 失敗 ({err_text(e)})")
    try:
        fs_update("diag", {"checked_at": datetime.now().isoformat()}, token, collection="lottery_settings")
        print("::notice::[診断] 書き込み OK")
    except Exception as e:
        print(f"::error::[診断] 書き込み 失敗 ({err_text(e)})")


def status_report(ym):
    """全IDの今の抽選申込(抽選待ち)を、柔道場・柔剣道場の別に一覧にする。
    Actions の注記には ID番号だけ、メールには団体名も書く。"""
    import lottery_check as lc
    import plan
    from playwright.sync_api import sync_playwright
    y, m = (int(x) for x in ym.split("-"))
    accounts = lc.load_accounts()
    rows_by = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for (i, uid, pw) in accounts:
            if i > 1:
                time.sleep(3)
            try:
                rows_by[i] = [r for r in plan.read_lottery_only(browser, uid, pw, [(y, m)])
                              if (r["year"], r["month"]) == (y, m)]
            except Exception as e:
                rows_by[i] = None
        browser.close()
    names = {i: lc.GROUP_NAMES.get(uid, "") for (i, uid, _p) in accounts}

    def kind(r):
        """総合体育館の柔剣道場・柔道場だけを数える。市体育館など別の建物は「他」(要確認)。"""
        t = r["text"]
        if "総合体育館" not in t:
            return "他"
        return "柔剣" if "柔剣道場" in t else ("柔道" if "柔道場" in t else "他")

    def lab(r):
        d = date(r["year"], r["month"], r["day"])
        k = kind(r)
        fac = k if k != "他" else "★他の施設[" + " ".join((r.get("facility") or r["text"]).split())[:30] + "]"
        return f"{fac}{d.month}/{d.day}({'月火水木金土日'[d.weekday()]}){r['start'][:2]}時"

    note, mail = [], [f"{y}年{m}月分 抽選申込の状況(全ID・抽選待ちのみ)", "柔道＝総合体育館 柔道場 / 柔剣＝総合体育館 柔剣道場 / ★＝総合体育館以外", ""]
    tot = {"柔道": 0, "柔剣": 0}
    for (i, _u, _p) in accounts:
        rs = rows_by.get(i)
        if rs is None:
            line = "読み取れませんでした"
        else:
            act = sorted((r for r in rs if "抽選待ち" in r["status"]), key=lambda r: (r["day"], r["start"]))
            for r in act:
                k = kind(r)
                tot[k] = tot.get(k, 0) + 1
            other = [r for r in rs if "抽選待ち" not in r["status"]]
            line = f"{len(act)}件 " + "、".join(lab(r) for r in act)
            if other:
                line += f"  (取消など {len(other)}件: " + "、".join(lab(r) + r["status"] for r in other) + ")"
        note.append(f"ID{i}: {line}")
        mail.append(f"{lc.who_label(i, names.get(i, ''))}  {line}")
    head = (f"合計 総合体育館 柔道場 {tot['柔道']}件 / 柔剣道場 {tot['柔剣']}件"
            + (f" / ★他の施設 {tot['他']}件(総合体育館以外。取り消しが必要か確認してください)" if tot.get("他") else ""))
    print("::notice::" + "%0A".join([head] + note))
    mail[2:2] = [head, ""]
    if os.environ.get("SEND_MAIL", "1") == "1":
        lc.ca.send_mail(f"【合気道】{m}月分 抽選申込の状況(全ID)", "\n".join(mail))


def hold_decisions(doc, holds):
    """管理画面で代表が決めた保持分の行き先。doc["actions"] の追加のうち、保持IDのその日の枠。
    → {ID: 枠}(柔道場 "YYYY-MM-DD 0900-1200" か 柔剣道場 "... 柔剣")"""
    out = {}
    acts = (doc or {}).get("actions") or {}
    choice = (doc or {}).get("hold_choice") or {}   # 管理画面の「柔道場に足す／柔剣道場に足す」{稽古枠: "judo"/"kenjo"}
    for g, ids in (holds or {}).items():
        for i in ids:
            for k in (acts.get(str(i)) or {}).get("add", []) or []:
                if k in (g, g + " 柔剣"):
                    out[i] = k
            if choice.get(g) in ("judo", "kenjo"):
                out[i] = g + (" 柔剣" if choice[g] == "kenjo" else "")
    return out


def hold_plan(holds, current, decided):
    """15日22:30の締めくくり: まだ申し込んでいない保持IDを、代表が決めた枠(なければ柔道場)に足す。
    current: {ID: set(枠)}。その日にもう申し込んでいるIDは済みとして飛ばす。
    → {ID: [枠]}, [(ID, 枠, "代表"/"既定")]"""
    adds, rows = {}, []
    for g, ids in sorted((holds or {}).items()):
        for i in ids:
            if any(k[:10] == g[:10] for k in current.get(i, set())):
                continue
            k = decided.get(i, g)
            adds.setdefault(i, []).append(k)
            rows.append((i, k, "代表" if i in decided else "既定"))
    return adds, rows


def hold_main(ym):
    """15日22:30: 保持分のうち、まだ申し込んでいない分を申し込む(決まっていなければ柔道場)。結果は必ずメールする。"""
    import lottery_check as lc
    import plan
    import revise
    from playwright.sync_api import sync_playwright
    y, m = (int(x) for x in ym.split("-"))
    holds = revise.load_holds((y, m))
    if not holds:
        print("保持分はありません(1日の申込案に保持なし)")
        return
    doc = None
    try:
        doc = fs_get(ym, sign_in())
    except Exception as e:
        print(f"[注意] 管理画面の確定を読めませんでした({err_text(e)})。保持分はすべて柔道場に足します")
    decided = hold_decisions(doc, holds)
    mode_ = os.environ.get("REGISTER_MODE", "dry")
    live = mode_ == "live"
    accounts = lc.load_accounts()
    need = {i for v in holds.values() for i in v}
    acc = [a for a in accounts if a[0] in need]
    results = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        current, failed, names = read_current(browser, acc, y, m)
        adds, rows = hold_plan(holds, current, decided)
        for (i, uid, pw) in acc:
            if i not in adds or i in failed:
                continue
            if not live:
                results[i] = "確認のみ(申し込んでいません)"
                continue
            time.sleep(3)
            try:
                sk = []
                apply_changes(browser, uid, pw, y, m, adds[i], [], False, False, sk)
                now = {row_slot(r, y, m) for r in plan.read_lottery_only(browser, uid, pw, [(y, m)])
                       if row_slot(r, y, m) and any(w in r["status"] for w in ACTIVE)}
                results[i] = "申込済み" if all(k in now for k in adds[i]) else "要確認(申込一覧に見当たりません)"
            except Exception as e:
                results[i] = "失敗"
                print(f"::error::[エラー] ID{i} の保持分の申込に失敗しました: {str(e)[:150]}")
        browser.close()
    who = lambda i: lc.who_label(i, names.get(i, ""))  # noqa: E731
    lines = [f"{y}年{m}月分 日曜朝の保持分の申込(15日22:30の締めくくり)", ""]
    if not live:
        lines += ["※ 確認のみの設定のため、実際には申し込んでいません。必要なら下の内容を手で申し込んでください。", ""]
    if rows:
        lines.append("■ 申し込んだ保持分")
        for i, k, by in rows:
            lines.append(f"  {who(i)}: {slot_text(k)}{'' if k.endswith(' 柔剣') else '・柔道場'}"
                         f"({'代表の判断' if by == '代表' else '判断なし → 柔道場'}) … {results.get(i, '読み取り失敗のため未処理')}")
    else:
        lines.append("■ 保持分はすべて申込済みでした(追加はありません)")
    if failed:
        lines.append("※ 読み取れなかったID(未処理・手で確認してください): " + "、".join(who(i) for i in failed))
    lines += ["", "締切は今日 23:59 です。"]
    print("\n".join(lines))
    if os.environ.get("SEND_MAIL", "1") == "1":
        bad = [i for i, r in results.items() if r != "申込済み"] + list(failed)
        lc.ca.send_mail(f"【合気道】{m}月分 保持分の申込 {len(rows)}件" + ("(要確認あり)" if bad else ""), "\n".join(lines))
        print("メールを送信しました。")


def main():
    from zoneinfo import ZoneInfo
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "hold":
        today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
        ym = os.environ.get("REGISTER_MONTH", "").strip() or target_month(today)
        if not ym or (today.day != 15 and not os.environ.get("REGISTER_MONTH", "").strip()):
            print("15日ではないので何もしません")
            return
        hold_main(ym)
        return
    if mode == "names-test":
        names_test()
        return
    if mode == "status":
        status_report(os.environ.get("REGISTER_MONTH", "").strip() or "2027-01")
        return
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
    ym = os.environ.get("REGISTER_MONTH", "").strip() or target_month(today)
    out = os.environ.get("GITHUB_OUTPUT")
    if not ym:
        print("申込期間(1〜15日)ではないので何もしません")
        return
    try:
        token = sign_in()
    except Exception as e:
        print(f"::error::[エラー] 管理者ログインに失敗しました({err_text(e)})。Secrets の FIREBASE_EMAIL / FIREBASE_PASSWORD を確認してください")
        sys.exit(1)
    doc = fs_get(ym, token)
    reprocess = os.environ.get("REPROCESS", "0") == "1"
    if reprocess:
        print("[手動] もう一度処理する が指定されました")

    if mode == "check":
        run = needs_run(doc, reprocess)
        print(f"{ym}: " + ("代表の確定あり → 登録処理を行います" if run else "処理は不要です"))
        if out:
            with open(out, "a") as f:
                f.write(f"run={'1' if run else '0'}\nmonth={ym}\n")
        return

    if not needs_run(doc, reprocess):
        print("処理は不要です")
        return
    import lottery_check as lc
    import plan
    from playwright.sync_api import sync_playwright

    mode_ = os.environ.get("REGISTER_MODE", "dry")
    live = mode_ == "live"
    stop_before = mode_ == "stop"          # テスト①: 「同意して申し込む」の手前で止める
    test_id = int(os.environ.get("TEST_ID", "") or 0)        # テスト: このID番号だけ
    test_limit = int(os.environ.get("TEST_LIMIT", "") or 0)  # テスト: 追加はこの件数まで
    testing = stop_before or bool(test_id)
    if testing:
        print(f"[テスト] mode={mode_} ID番号={test_id or '全部'} 追加の上限={test_limit or 'なし'}"
              "(管理画面の状態は変えず、メールも送りません)")
    revision = int(doc.get("revision") or 0)
    # 自動のやり直しか(確定が新しくなっていない一部失敗) → 回数を数える。確定し直されたら 0 から
    retries = int(doc.get("retries") or 0) if (doc.get("status") == "一部失敗" and
                                              revision <= int(doc.get("processed_revision") or 0)) else 0
    if retries:
        print(f"[やり直し] 前回合わなかった分を、もう一度申し込みます({retries + 1}回目)")
    if token and not testing:
        fs_update(ym, {"status": "登録中"}, token)
    y, m = (int(x) for x in ym.split("-"))
    desired = {int(k): set(v) for k, v in (doc.get("applications") or {}).items()}
    accounts = lc.load_accounts()
    current, failed = defaultdict(set), []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for (i, uid, pw) in accounts:
            if test_id and i != test_id:
                continue
            if i > 1:
                time.sleep(3)
            try:
                for r in plan.read_lottery_only(browser, uid, pw, [(y, m)]):
                    k = row_slot(r, y, m)
                    if k and any(w in r["status"] for w in ACTIVE):
                        current[i].add(k)
            except Exception as e:
                failed.append(i)
                print(f"[エラー] ID{i} を読めませんでした({type(e).__name__})")
        adds, cancels = planned_changes(doc, current)
        if "actions" not in doc and not doc.get("days"):
            print("[注意] 確定内容に追加・取消の指示(actions)がないため、足りない分の追加だけを行います(取消はしません)")
        if test_id:
            adds = {k: v for k, v in adds.items() if k == test_id}
            cancels = {k: v for k, v in cancels.items() if k == test_id}
            desired = {k: v for k, v in desired.items() if k == test_id}
        if test_limit:
            adds = {k: v[:test_limit] for k, v in adds.items()}
        done_ok, done_ng, apply_failed, skipped_by, mismatch_by = 0, 0, [], {}, {}
        if live or stop_before:
            for (i, uid, pw) in accounts:
                if i in failed or (i not in adds and i not in cancels):
                    continue
                time.sleep(3)
                print(("::notice::" if testing else "") + f"[ID{i}] 取消 {len(cancels.get(i, []))}件 → 追加 {len(adds.get(i, []))}件")
                try:
                    sk = []
                    na, nc = apply_changes(browser, uid, pw, y, m, adds.get(i, []), cancels.get(i, []), stop_before, testing, sk)
                    if sk:
                        skipped_by[i] = sk
                    done_ok += 1
                except Exception as e:
                    done_ng += 1
                    apply_failed.append(i)
                    print(f"::error::[エラー] ID{i} の登録に失敗しました: {str(e)[:150]}")
                    if live and cancels.get(i):
                        try:
                            lc.ca.send_mail(f"【合気道】{m}月分 抽選申込 至急: ID番号{i}の登録に失敗",
                                            f"ID番号{i}で取消のあとの申込に失敗した可能性があります。\n"
                                            f"抽選申込一覧を確認し、必要なら手で申し込み直してください。\n\n{str(e)[:300]}")
                        except Exception:
                            pass
            if live:
                # 申し込んだ結果を読み直して確かめる
                for (i, uid, pw) in accounts:
                    if i not in adds and i not in cancels:
                        continue
                    try:
                        now = {row_slot(r, y, m) for r in plan.read_lottery_only(browser, uid, pw, [(y, m)])
                               if row_slot(r, y, m) and any(w in r["status"] for w in ACTIVE)}
                        missing = [x for x in adds.get(i, []) if x not in now and x not in skipped_by.get(i, [])]
                        left = [x for x in cancels.get(i, []) if x in now]
                        if missing or left:
                            mismatch_by[i] = (missing, left)
                            if i not in apply_failed:
                                apply_failed.append(i)
                            print(f"::warning::[確認] ID{i} は確定した内容とまだ違います(入っていない追加 {len(missing)}件・残っている取消 {len(left)}件)")
                    except Exception as e:
                        print(f"[確認] ID{i} を読み直せませんでした({type(e).__name__})")
        browser.close()

    if live and not testing:   # IDごとの記録(どのIDを、いつ、どの枠に)
        try:
            import flow
            import simple
            done = {i: {"add": [k for k in adds.get(i, []) if k not in skipped_by.get(i, [])], "cancel": cancels.get(i, [])}
                    for i in set(adds) | set(cancels) if i not in apply_failed}
            flow.append_history(ym, simple.history_lines(flow.now_text(), "代表", done))
        except Exception as e:
            print(f"[注意] IDごとの記録を残せませんでした({type(e).__name__})")

    names = {i: lc.GROUP_NAMES.get(uid, "") for (i, uid, _p) in accounts}
    n_add = sum(len(v) for v in adds.values())
    n_cancel = sum(len(v) for v in cancels.values())
    if not adds and not cancels:   # 2026-12-06: 何もしなかった回に「登録しました」と書かない
        head = "確定を受け付けました(足す分・取り消す分はなかったので、申込は変えていません)"
    else:
        head = "登録しました" if live else "登録予定を確認しました(まだ申込はしていません)"
    lines_admin = [f"追加 {n_add}件 / 取消 {n_cancel}件"]  # 管理画面用(ID番号のみ)
    lines_mail = [f"{y}年{m}月分 抽選申込: {head}", "", f"■ 追加 {n_add}件 / 取消 {n_cancel}件", ""]
    for i in sorted(set(adds) | set(cancels)):
        a = "、".join(slot_text(s) for s in adds.get(i, []))
        c = "、".join(slot_text(s) for s in cancels.get(i, []))
        part = (f"追加: {a}" if a else "") + ("  " if a and c else "") + (f"取消: {c}" if c else "")
        lines_admin.append(f"ID{i}  {part}")
        lines_mail.append(f"  {lc.who_label(i, names.get(i, ''))}  {part}")
    if not adds and not cancels:
        lines_mail.append("  今の申込は確定した案と同じです。変更はありません。")
    if live and skipped_by:
        sk = "、".join(f"ID{i}: " + "・".join(slot_text(x) for x in v) for i, v in sorted(skipped_by.items()))
        lines_admin.append("申し込めずに飛ばした枠(×など): " + sk)
        lines_mail.append("")
        lines_mail.append("※ 申し込めずに飛ばした枠(×など。そのIDの残りの申込は行いました):")
        for i, v in sorted(skipped_by.items()):
            lines_mail.append(f"  {lc.who_label(i, names.get(i, ''))}  " + "、".join(slot_text(x) for x in v))
    if live and mismatch_by:
        lines_mail.append("")
        lines_mail.append("■ 申し込んだあとに読み直したら、確定と合わなかった分:")
        for i, (ms, lf) in sorted(mismatch_by.items()):
            t = ("入っていない: " + "、".join(slot_text(x) for x in ms) if ms else "") + \
                ("  " if ms and lf else "") + ("取消できていない: " + "、".join(slot_text(x) for x in lf) if lf else "")
            lines_admin.append(f"⚠ ID{i}  {t}")
            lines_mail.append(f"  {lc.who_label(i, names.get(i, ''))}  {t}")
    elif live and (adds or cancels) and not apply_failed:
        lines_admin.append("✔ 申し込んだあと全IDを読み直し、確定どおり入っていることを確かめました")
        lines_mail.append("")
        lines_mail.append("✔ 申し込んだあと全IDを読み直し、確定どおり入っていることを確かめました。")
    if live and (apply_failed or failed):
        n_retry = retries + 1
        if n_retry <= MAX_RETRY:
            lines_admin.append(f"→ 合わない分だけ、30分後にもう一度自動で申し込みます({n_retry}/{MAX_RETRY}回目)。管理画面の「もう一度申し込む」でもすぐ動かせます")
            lines_mail.append(f"→ 合わない分だけ、30分後にもう一度自動で申し込みます({n_retry}/{MAX_RETRY}回目)。")
        else:
            lines_admin.append(f"自動のやり直しは{MAX_RETRY}回で終わりました。抽選申込一覧を確かめてください")
            lines_mail.append(f"→ 自動のやり直しは{MAX_RETRY}回で終わりました。抽選申込一覧を確かめてください。")
    if live and apply_failed:
        lines_admin.append("登録できなかった・表と合わないID: " + "、".join(map(str, sorted(apply_failed))))
        lines_mail.append("")
        lines_mail.append("※ 登録できなかった・表と合わないID: " + "、".join(lc.who_label(i, names.get(i, "")) for i in sorted(apply_failed)))
        if retries + 1 > MAX_RETRY:
            lines_mail.append("  抽選申込一覧を確認し、必要なら手で申し込んでください(締切 15日 23:59)。")
    if failed:
        lines_admin.append("読み取れなかったID: " + "、".join(map(str, failed)))
        lines_mail.append("※ 読み取れなかったID: " + "、".join(lc.who_label(i, names.get(i, "")) for i in failed))
    print(("::notice::" if testing else "") + f"追加 {n_add}件 / 取消 {n_cancel}件 / 読み取れなかったID {len(failed)}個")

    if testing:
        print("[テスト] 終了しました(管理画面の状態は変えていません)")
        return
    if token:
        status = ("登録済み" if not apply_failed and not failed else "一部失敗") if live else "確認のみ"
        fs_update(ym, {"status": status, "processed_revision": revision,
                       "retries": (retries + 1) if (live and (apply_failed or failed)) else 0,
                       "result": {"checked_at": datetime.now(ZoneInfo('Asia/Tokyo')).strftime("%Y-%m-%d %H:%M"),
                                  "add": n_add, "cancel": n_cancel, "failed_ids": failed,
                                  "live": live, "lines": lines_admin}}, token)
    if os.environ.get("SEND_MAIL", "1") == "1":
        lc.ca.send_mail(f"【合気道】{m}月分 抽選申込 " + ("登録結果" if live else "登録予定の確認") +
                        (f"(やり直し{retries}回目)" if retries else "") +
                        ("・要確認" if live and apply_failed and retries >= MAX_RETRY else ""), "\n".join(lines_mail))


if __name__ == "__main__":
    main()
