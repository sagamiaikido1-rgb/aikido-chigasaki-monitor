# -*- coding: utf-8 -*-
"""
合気道:毎月1日(先着の受付が始まる日)に、翌月分の確認メールを送る。

  ・柔剣道場のまま確保している枠 → 「取消+柔道場のみ再予約」を検討するためのお知らせ
  ・全IDで落選している枠 → 本日から空きの検索を始める、というお知らせ
  ・翌月分の確保済みなどのまとめ(参考)

予約や取消は自動では行いません(人が判断します)。
毎月1日(日本時間)以外は何もせず終了します。手動実行で FORCE=1 にすると、いつでも送れます。
"""

import os
import sys
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import check_availability as ca
import lottery_check as lc
import summary as sm

JST = ZoneInfo("Asia/Tokyo")


def next_month(d: date):
    return (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)


def _keep(r, year, month):
    return (r["year"], r["month"]) == (year, month) and "総合体育館" in r["facility"]


def bundle_only_slots(accounts_rows, year, month):
    """柔剣道場で当選/予約していて、同じ枠に柔道場の確保がない枠 → [(枠, [ID番号])]"""
    facs = {}
    for idx, rows in accounts_rows:
        for r in rows:
            if not _keep(r, year, month):
                continue
            if sm.classify(r["status"]) not in ("当選", "予約"):
                continue
            e = facs.setdefault(lc.slot_key(r), {"bundle": set(), "judo": False})
            if "柔剣道場" in r["facility"]:
                e["bundle"].add(idx)
            elif "柔道場" in r["facility"]:
                e["judo"] = True
    return sorted((k, sorted(e["bundle"])) for k, e in facs.items() if e["bundle"] and not e["judo"])


def lost_only_slots(accounts_rows, year, month):
    secured, lost = set(), set()
    for idx, rows in accounts_rows:
        for r in rows:
            if not _keep(r, year, month):
                continue
            kind = sm.classify(r["status"])
            if kind in ("当選", "予約"):
                secured.add(lc.slot_key(r))
            elif kind == "落選":
                lost.add(lc.slot_key(r))
    return sorted(k for k in lost if k not in secured)


def nothing_to_do(accounts_rows, year, month, failed=()):
    """取り直し・空き待ちの検討がいらない月か(確保済みがあり、柔剣道場だけの枠・落選枠・結果待ち・読めないIDがない)"""
    if failed or bundle_only_slots(accounts_rows, year, month) or lost_only_slots(accounts_rows, year, month):
        return False
    kinds = [k for _i, rows in accounts_rows for r, k in zip(rows, sm.effective_kinds(rows))
             if (r["year"], r["month"]) == (year, month)]
    return any(k in ("当選", "予約") for k in kinds) and not any(k in ("抽選待ち", "その他") for k in kinds)


def secured_lines(accounts_rows, year, month, who):
    secured = {}
    for idx, rows in accounts_rows:
        for r, kind in zip(rows, sm.effective_kinds(rows)):
            if (r["year"], r["month"]) == (year, month) and kind in ("当選", "予約"):
                e = secured.setdefault(lc.slot_key(r), {"fac": r["facility"], "ids": set()})
                e["ids"].add(idx)
    return [f"  {lc.label(k)}  {e['fac']}  ({'、'.join(who(i) for i in sorted(e['ids']))})"
            for k, e in sorted(secured.items())]


def build_subject(accounts_rows, year, month, failed=()):
    """メールの題目。することがない月は「確保済み」、落選枠がある月は「空き検索を始めます」、ほかは「確認のお願い」。"""
    if nothing_to_do(accounts_rows, year, month, failed):
        n = len(secured_lines(accounts_rows, year, month, str))
        return f"【合気道】{month}月分 {n}枠 確保済み(申込は不要・お支払いのみ)"
    lost = lost_only_slots(accounts_rows, year, month)
    bundles = bundle_only_slots(accounts_rows, year, month)
    if lost:
        more = "・柔剣道場の枠の確認" if bundles else ""
        return f"【合気道】{month}月分 落選した{len(lost)}枠の空き検索を始めます{more}"
    if bundles:
        return f"【合気道】{month}月分 柔剣道場で確保した{len(bundles)}枠の確認のお願い"
    return f"【合気道】{month}月分 抽選結果の確認のお願い"


def build_reminder(accounts_rows, year, month, test=False, who=None, failed=()):
    if who is None:  # ログ用(番号だけ)
        who = lambda i: f"ID番号 {i}"  # noqa: E731
    if nothing_to_do(accounts_rows, year, month, failed):
        rows = secured_lines(accounts_rows, year, month, who)
        lines = [("(テスト送信)" if test else "") + f"{month}月分は、次の{len(rows)}枠を確保済みです。", ""]
        lines += rows
        lines += ["", "新しく申し込む必要はありません。",
                  "使用料のお支払いがまだの枠は、管理画面の「💰 支払い」タブでご確認ください。",
                  "", "※ 今月の抽選申込とは別のお知らせです。"]
        return "\n".join(lines)
    bundles = bundle_only_slots(accounts_rows, year, month)
    lost = lost_only_slots(accounts_rows, year, month)
    if lost:
        head = f"{month}月分の落選した{len(lost)}枠について、本日から空きの検索を始めます。"
    elif bundles:
        head = f"{month}月分の柔剣道場で確保した枠について、確認のお願いです。"
    else:
        head = f"{month}月分の抽選結果に、確認が必要なところがあります。下のまとめをご覧ください。"
    if test:
        head = "(テスト送信)" + head
    lines = [head, "※ 今月の抽選申込とは別のお知らせです。"]
    if lost:
        lines += ["", f"■ 全IDで落選している枠 {len(lost)}枠",
                  "   空きが出たらメールでお知らせします(1日2回確認)。それまでは何もしなくて大丈夫です。"]
        lines += [f"  {lc.label(k)}" for k in lost]
    if bundles:
        lines += ["", f"■ 柔剣道場のまま確保している枠 {len(bundles)}枠",
                  "   柔道場だけに取り直す(取消+柔道場のみ再予約)かどうか、ご確認ください。"]
        lines += [f"  {lc.label(k)}  総合体育館 柔剣道場  ({'、'.join(who(i) for i in ids)})" for k, ids in bundles]
    body, _ = sm.build_report(accounts_rows, year, month, who=who)
    return "\n".join(lines) + "\n\n――― 参考:" + body


def main():
    from playwright.sync_api import sync_playwright

    today = datetime.now(JST).date()
    force = os.environ.get("FORCE", "") == "1"
    if not force and today.day != 1:
        print(f"今日は{today}(1日ではない)ので、何もしません。")
        return

    ym = os.environ.get("MONTH", "").strip()
    try:
        year, month = (int(x) for x in ym.split("-")) if ym else next_month(today)
        assert 1 <= month <= 12
    except Exception:
        print("[エラー] 月を「2026-11」の形で指定してください")
        sys.exit(1)

    accounts = lc.load_accounts()
    if not accounts:
        print("[エラー] ログインIDが登録されていません")
        sys.exit(1)
    print(f"対象月: {year}年{month}月 / 登録ID数: {len(accounts)}")

    accounts_rows, failed = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for (i, uid, pw) in accounts:
            if i > 1:
                time.sleep(3)
            try:
                rows = lc.read_account_with_retry(uid, pw, [(year, month)], browser)
                accounts_rows.append((i, rows))
                print(f"[ID{i}] {len(rows)} 件を読み取りました")
            except Exception as e:
                failed.append(i)
                print(f"[エラー] ID{i} の読み取りに失敗しました({type(e).__name__})")
        browser.close()

    test = force and today.day != 1
    text = build_reminder(accounts_rows, year, month, test=test, failed=failed)
    names = {i: lc.GROUP_NAMES.get(uid, "") for (i, uid, _pw) in accounts}
    mail = build_reminder(accounts_rows, year, month, test=test, failed=failed,
                          who=lambda i: lc.who_label(i, names.get(i, "")))
    if failed:
        note = "\n\n※ 読み取れなかったID: {}\n  (このIDの結果は含まれていません)"
        text += note.format(", ".join(f"ID番号 {i}" for i in failed))
        mail += note.format("、".join(lc.who_label(i, names.get(i, "")) for i in failed))
    mail += "\n\n※ ( )内の数字は、システムに登録したIDの番号です。"
    print("\n" + text)  # ログには団体名を出さない(公開リポジトリのため)
    ca.send_mail(build_subject(accounts_rows, year, month, failed), mail)
    print("メールを送信しました。")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
