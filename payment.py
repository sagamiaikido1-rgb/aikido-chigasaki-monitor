# -*- coding: utf-8 -*-
"""
合気道:茅ヶ崎の予約の「支払い状況」を読み、管理画面の「💰 支払い」タブに出す。期限が近い未払いはメールで知らせる。

見分け方(市の手引き 2026-08-31 版と、2026-12-16 の実際の画面で確認)
  予約申込一覧の右端のボタンが「支払内容」なら支払い済み、「お支払い」なら未払い。
  支払期限は利用日を含めて6日前(例: 1/31利用 → 1/26)。

安全のため
  - 読むだけ。「お支払い」「支払内容」などのボタンは一切押さない
  - 団体名と支払い状況は Firestore(管理者だけが見られる場所)とメールにだけ出す。ログには件数だけを出す
  - どちらのボタンか読み取れないときは「未払い」と決めつけず「要確認」にする
"""

import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from html import unescape

import check_availability as ca
import lottery_check as lc

DOC = "payment_chigasaki"          # Firestore lottery_settings/payment_chigasaki
PAID, UNPAID, REVIEW, UNKNOWN, CANCELLED = "支払い済み", "未払い", "審査待ち", "要確認", "取消"
CANCEL_WORDS = ("取消", "取り消", "キャンセル", "無効")
ALERT_DAYS = (3, 1, 0, -1)         # 期限の3日前・前日・当日と、過ぎた翌日
DUE_DAYS = 5                       # 利用日を含めて6日前 = 利用日の5日前

_TR = re.compile(r"<tr[^>]*>.*?</tr>", re.IGNORECASE | re.DOTALL)
_ATTR = re.compile(r"""(?:value|alt|title|aria-label)\s*=\s*["']([^"']*)["']""", re.IGNORECASE)


# ---------------------------------------------------------------- 解析(画面を使わない部分)

def due_date(d: date) -> date:
    return d - timedelta(days=DUE_DAYS)


def state_of(status: str, tr_html: str) -> str:
    if any(w in status for w in CANCEL_WORDS):
        return CANCELLED
    words = unescape(lc.cell_text(tr_html) + " " + " ".join(_ATTR.findall(tr_html)))
    paid, unpaid = "支払内容" in words, "お支払い" in words
    if paid and not unpaid:
        return PAID
    if unpaid and not paid:
        return UNPAID
    if "審査" in status:
        return REVIEW
    return UNKNOWN


def parse_rows(html: str):
    """予約申込一覧のHTML → [{date, start, end, facility, state}]"""
    out, seen = [], set()
    for tr in _TR.findall(html):
        for r in lc.parse_lottery_rows(tr):
            item = {
                "date": date(r["year"], r["month"], r["day"]).isoformat(),
                "start": f"{r['start'][:2]}:{r['start'][2:]}",
                "end": f"{r['end'][:2]}:{r['end'][2:]}",
                "facility": r["facility"],
                "state": state_of(r["status"], tr),
            }
            k = tuple(item.values())
            if k not in seen:
                seen.add(k)
                out.append(item)
    return out


def build_items(accounts_rows, names, today: date):
    """accounts_rows: [(ID番号, 行)] → 今日以降の予約を日付順に。
    取り消した枠は、同じ日時を別の予約で確保していなければ「取消」として残す(未払いで消えたことに気づけるように)。"""
    rows = [(i, r) for i, rs in accounts_rows for r in rs if r["date"] >= today.isoformat()]
    active = {(r["date"], r["start"]) for _i, r in rows if r["state"] != CANCELLED}
    items = []
    for i, r in rows:
        if r["state"] == CANCELLED and (r["date"], r["start"]) in active:
            continue
        items.append({**r, "id": i, "name": names.get(i, ""),
                      "due": due_date(date.fromisoformat(r["date"])).isoformat()})
    return sorted(items, key=lambda x: (x["date"], x["start"], x["id"]))


def alerts(items, today: date):
    """メールで知らせる予約(支払いが確かめられず、期限の3日前・前日・当日・翌日に当たるもの)。"""
    return [x for x in items if x["state"] not in (PAID, CANCELLED)
            and (date.fromisoformat(x["due"]) - today).days in ALERT_DAYS]


def build_mail(hit, failed_labels, today: date):
    wd = lambda s: "月火水木金土日"[date.fromisoformat(s).weekday()]  # noqa: E731
    md = lambda s: f"{int(s[5:7])}/{int(s[8:])}({wd(s)})"  # noqa: E731
    lines = ["茅ヶ崎の予約で、支払いを確かめられていないものがあります。", ""]
    for x in hit:
        left = (date.fromisoformat(x["due"]) - today).days
        when = "期限を過ぎています" if left < 0 else "今日が期限" if left == 0 else f"あと{left}日"
        lines += [f"■ {md(x['date'])} {x['start']}-{x['end']}  {x['facility']}",
                  f"   団体: {lc.who_label(x['id'], x['name'])}",
                  f"   状況: {x['state']} / 支払期限: {md(x['due'])}({when})", ""]
    lines += ["期限までに支払わないと、予約が自動で取り消されます。",
              "すでにお支払いの場合は、行き違いですのでご容赦ください。"]
    if failed_labels:
        lines += ["", "※ 読み取れなかった団体: " + "、".join(failed_labels)]
    return "\n".join(lines)


def months_from(today: date, n: int = 3):
    out, y, m = [], today.year, today.month
    for _ in range(n):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


# ---------------------------------------------------------------- ブラウザ操作(読むだけ)

def select_month(page, y, m):
    for kind, v in (("year", y), ("month", m)):
        lc.click_option(page, kind, v)
        page.wait_for_timeout(1000)
    for kind, v in (("year", y), ("month", m)):
        radio = page.locator(f"#{kind}{v}")
        if radio.count() and not radio.first.is_checked():
            raise RuntimeError("年月を切り替えられませんでした")


def read_account(page, uid, pw, months):
    lc.login(page, uid, pw)
    ca.click_by_text(page, "マイページ", exact=False, timeout_ms=10000)
    page.wait_for_timeout(800)
    name = lc.group_name_from(page.inner_text("body"))
    lc.go_menu_item(page, "予約申込一覧")
    page.wait_for_timeout(1500)
    if not re.search(r"予約申込一覧\s*[:：]", page.inner_text("body")):
        raise RuntimeError("予約申込一覧を開けませんでした")
    rows = []
    for (y, m) in months:
        select_month(page, y, m)
        rows += [r for r in parse_rows(ca.safe_content(page)) if r["date"].startswith(f"{y}-{m:02d}")]
    return name, rows


def read_with_retry(browser, uid, pw, months, attempts=2):
    for n in range(1, attempts + 1):
        ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo")
        try:
            return read_account(ctx.new_page(), uid, pw, months)
        except Exception:
            if n == attempts:
                raise
            time.sleep(3)
        finally:
            ctx.close()


def main():
    from playwright.sync_api import sync_playwright
    import register as rg

    now = datetime.now(lc.JST)
    today, months = now.date(), months_from(now.date())
    accounts = lc.load_accounts()
    if not accounts:
        print("[エラー] ログインIDが登録されていません")
        sys.exit(1)

    token = rg.sign_in()
    if not token:
        print("[エラー] FIREBASE_EMAIL / FIREBASE_PASSWORD が登録されていません")
        sys.exit(1)
    try:
        names = {int(k): v for k, v in
                 ((rg.fs_get("names", token, collection="lottery_settings") or {}).get("names") or {}).items()}
    except Exception:
        names = {}

    accounts_rows, failed = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for (i, uid, pw) in accounts:
            if i > 1:
                time.sleep(3)
            try:
                name, rows = read_with_retry(browser, uid, pw, months)
                names[i] = name or names.get(i, "")
                accounts_rows.append((i, rows))
                print(f"[ID{i}] 読み取りました")
            except Exception as e:
                failed.append(i)
                print(f"[エラー] ID{i} の読み取りに失敗しました({type(e).__name__})")
        browser.close()
    if not accounts_rows:
        print("[エラー] 1つも読み取れませんでした。前回の結果をそのまま残します")
        sys.exit(1)

    items = build_items(accounts_rows, names, today)
    failed_labels = [lc.who_label(i, names.get(i, "")) for i in failed]
    token = rg.sign_in()   # 読み取りに時間がかかるため、保存の直前に取り直す
    rg.fs_update(DOC, {"updated_at": datetime.now(lc.JST).strftime("%Y-%m-%d %H:%M"),
                       "months": [f"{y}-{m:02d}" for y, m in months],
                       "items": items, "failed": failed_labels}, token, collection="lottery_settings")
    print(f"管理画面に保存しました: 予約 {len(items)}件 / 読み取れなかったID {len(failed)}件")

    hit = alerts(items, today)
    if hit and os.environ.get("SEND_MAIL", "1") == "1":
        ca.send_mail(f"【合気道】茅ヶ崎 支払いのご確認 {len(hit)}件", build_mail(hit, failed_labels, today))
        print("お知らせメールを送信しました")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
