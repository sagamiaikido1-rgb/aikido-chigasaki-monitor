# -*- coding: utf-8 -*-
"""
合気道:平塚(総合体育館 第１武道場・日曜)の抽選申込を、1件だけ操作する。

部屋は「1/2面」と「全面」の2つ(相模合気道連盟は全面で申し込む。2026-12-02 代表の決まり)。
  ログイン → 抽選申込 → その部屋のお気に入り → 表示選択 → 施設別の件数表 → 指定の枠を選ぶ
  → 申込内容設定「設定終了」→ 申込内容確認「確認」→ 抽選申込確定
  dry(試験)はここで止まる。run(本番)は「はい」を押し、続けて申し込むかを聞かれたら「いいえ」。
  そのあと抽選申込の一覧を読み直して、その枠の申込が増えたことを確かめる。

安全のため
  - 申込前に、その団体の今の申込数(全施設で月5件まで)と、同じ枠の申込数(同じ団体で2件まで)を確かめる
  - 申込内容設定の部屋が指定の部屋(1/2面・全面)でなければ止める
  - LOCKED_MONTHS の月は試験でも操作しない
  - 予約サイトは 6:00〜23:00 だけ使える(平塚市の案内)。それ以外の時刻は動かさない
  - ログには ID番号だけを出す(団体名・利用者番号は出さない)
"""

import os
import re
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

import hiratsuka as ht
import hiratsuka_status as hs
from samukawa import LoginFailed, show_labels

JST = ZoneInfo("Asia/Tokyo")
# 申込が確定していて、システムが触ってはいけない月(試験でも操作しない)
LOCKED_MONTHS = {(2027, 1)}
HALF, FULL = hs.HALF, hs.FULL
OPEN_HOURS = (6, 23)       # 予約サイトが使える時間(6:00〜23:00)


def site_open(now=None) -> bool:
    now = now or datetime.now(JST)
    return OPEN_HOURS[0] <= now.hour < OPEN_HOURS[1]


# ---------------------------------------------------------------- 画面を使わない部分

def pending(rows, month: int):
    """その月の抽選の申込のうち、まだ抽選前のもの(全施設)。"""
    return [r for r in rows if r["month"] == month and ht.lottery_kind(r["rest"]) in ("抽選待ち", "その他")
            and not ht.is_cancelled(r["rest"])]


def count_slot(rows, month: int, day: int, start: str, face: str) -> int:
    return len([r for r in pending(rows, month) if r["day"] == day and r["start"] == start
                and ht.is_result_target(r) and ht.face(r) == face])


def check_limits(rows, month: int, day: int, start: str, face: str = HALF):
    """この団体の申込一覧から、申し込めるかを確かめる。だめなら理由を返す。"""
    mine = pending(rows, month)
    if len(mine) >= hs.MONTHLY_LIMIT:
        return f"この団体は{month}月分をすでに{len(mine)}件申し込んでいます(上限{hs.MONTHLY_LIMIT}件)"
    same = count_slot(rows, month, day, start, face)
    if same >= hs.PER_SLOT_LIMIT:
        return f"この団体は同じ枠({face})にすでに{same}件申し込んでいます(同じ枠は{hs.PER_SLOT_LIMIT}件まで)"
    return ""


_CELL_JS = """([md, start]) => {
  const norm = s => (s || '').normalize('NFKC').replace(/\\s+/g, '');
  const rows = [...document.querySelectorAll('tr')];
  let times = null;
  for (const tr of rows) {
    const cells = [...tr.children];
    const ts = cells.map(c => (norm(c.innerText).match(/^(\\d{1,2}):(\\d{2})/) || [])[0] || null);
    if (ts.filter(Boolean).length >= 2 && !/^\\d{1,2}\\/\\d{1,2}/.test(norm(cells[0] && cells[0].innerText))) {
      times = ts.map(t => t && t.padStart(5, '0'));
      continue;
    }
    if (!times || !cells.length) continue;
    if (!norm(cells[0].innerText).startsWith(md)) continue;
    const off = cells.length - times.length;
    const idx = times.indexOf(start);
    if (idx < 0) return {ok: false, why: '時間の列が見つかりません'};
    const cell = cells[idx + off];
    if (!cell) return {ok: false, why: 'セルが見つかりません'};
    const txt = norm(cell.innerText);
    const el = cell.querySelector('a, input, button') || cell;
    const kind = el.tagName.toLowerCase();
    el.setAttribute('data-pick', '1');
    const html = el.outerHTML.replace(/\\d{5,}/g, '#').slice(0, 160);
    return {ok: true, text: txt, kind: kind, html: html};
  }
  const seen = rows.map(tr => [...tr.children].slice(0, 3).map(c => norm(c.innerText).slice(0, 14)).join('|')).filter(Boolean).slice(0, 25);
  return {ok: false, why: 'その日付の行が見つかりません', seen: seen, times: times};
}"""


def headings(page):
    """画面の見出し(h1〜h3)だけを返す。団体名・番号は含めない。"""
    try:
        hs_ = page.eval_on_selector_all("h1, h2, h3", "els => els.map(e => e.innerText.trim()).filter(Boolean)")
        return [h for h in hs_ if not re.search(r"\d{5,}|さん", h)][:5]
    except Exception:
        return []


def _body(page) -> str:
    try:
        return ht.norm(page.inner_text("body")).replace(" ", "")
    except Exception:
        return ""


# ---------------------------------------------------------------- 実行

def apply_one(page, year, month, day, start, face=HALF, confirm=False):
    """1件を抽選申込確定の画面まで進める。confirm=True のときだけ「はい」を押す。"""
    hs.open_count_table(page, year, month, face)
    md = f"{month:02d}/{day:02d}"
    res = page.evaluate(_CELL_JS, [md, start])
    if not res.get("ok"):
        print("[診断] 表の行:", res.get("seen"), "/ 時間:", res.get("times"))
        raise RuntimeError(f"枠を選べませんでした: {res.get('why')}")
    if res.get("text") in ("×", "x", "X") or "休" in (res.get("text") or ""):
        raise RuntimeError(f"{md} {start} は申込できない枠です({res.get('text')})")
    print(f"[試験] 枠 {md} {start} {face} を見つけました(表示: {res.get('text')!r})")
    ctx = page.context
    before = len(ctx.pages)
    page.locator("[data-pick='1']").first.click(timeout=8000)
    page.wait_for_timeout(3500)
    if len(ctx.pages) > before:
        page = ctx.pages[-1]
        page.wait_for_load_state("domcontentloaded")
        print("[試験] 別の画面(ウィンドウ)が開きました")
    print("[試験] 画面:", headings(page))
    body = _body(page)
    if "申込内容設定" not in body and "利用目的" not in body:
        hs.show_images(page)
        raise RuntimeError("申込内容設定の画面になりませんでした")
    if ("第1武道場" + face) not in body:
        raise RuntimeError(f"申込内容設定の部屋が「{face}」ではありません。中止します")
    if not hs._click(page, ["設定終了"], timeout=8000):
        hs.show_images(page)
        raise RuntimeError("「設定終了」が見つかりません")
    page.wait_for_timeout(3000)
    print("[試験] 画面:", headings(page))
    # 申込内容確認の画面で、日付・時間・部屋を確かめる(最後の確定画面には出ない。2026-12-02 確認)
    body = _body(page)
    want = (f"{month:02d}/{day:02d}", start, "第1武道場" + face)
    seen = {w: (w.replace(" ", "") in body) for w in want}
    print("       申込内容確認:", " / ".join(f"「{w}」{'あり' if v else 'なし'}" for w, v in seen.items()))
    if confirm and not seen["第1武道場" + face]:
        raise RuntimeError("申込内容確認の部屋が違うため、確定しません")
    if not hs._click(page, ["確認"], timeout=8000, exclude=("削除", "内容の確認")):
        hs.show_images(page)
        raise RuntimeError("申込内容確認の「確認」が見つかりません")
    page.wait_for_timeout(3000)
    print("[試験] 画面(抽選申込確定):", headings(page))
    if not confirm:
        hs.show_images(page)
        print("[試験] 抽選申込確定の画面まで進みました。申込はしていません。")
        return "dry", page
    if not hs._click(page, ["はい"], timeout=8000, exclude=("いいえ",)):
        hs.show_images(page)
        raise RuntimeError("「はい」が見つかりません")
    page.wait_for_timeout(3500)
    print("[本番] 「はい」を押しました。画面:", headings(page))
    body = _body(page)
    print("[本番] 画面の文言:", [t for t in re.findall(r"[^。]{0,30}(?:完了|受け付け|続けて|エラー|できません)[^。]{0,20}", body)][:5])
    # 続けて申し込むかを聞かれたら「いいえ」
    if "続け" in body or "継続" in body:
        if hs._click(page, ["いいえ"], timeout=6000):
            page.wait_for_timeout(2500)
            print("[本番] 続けての申込は「いいえ」にしました")
    return "sent", page


def verify(page, month, day, start, face, before) -> bool:
    rows = ht.read_list(page, ["抽選申込内容の確認と削除", "抽選申込内容", "当選確認"])
    now = count_slot(rows, month, day, start, face)
    print(f"[本番] 抽選申込の一覧で確認: この枠({face})の申込 {before}件 → {now}件")
    return now > before


def main():
    from playwright.sync_api import sync_playwright

    mode = os.environ.get("APPLY_MODE", "dry").strip()
    if mode not in ("dry", "run"):
        print("[エラー] モードは dry(試験)か run(本番)です")
        sys.exit(1)
    try:
        idx = int(os.environ["APPLY_ID"])
        d = date.fromisoformat(os.environ["APPLY_DATE"].strip())
        start = os.environ.get("APPLY_START", "15:00").strip()
        face = FULL if os.environ.get("APPLY_FACE", "").strip() in ("全面", "full") else HALF
        assert re.fullmatch(r"\d{2}:\d{2}", start)
    except Exception:
        print("[エラー] ID番号・日付(例 2027-02-07)・開始時刻(例 15:00)を正しく入れてください")
        sys.exit(1)
    if (d.year, d.month) in LOCKED_MONTHS:
        print(f"[中止] {d.year}年{d.month}月分は申込が確定しているため、操作しません")
        sys.exit(1)
    if d.weekday() != 6:
        print("[エラー] 日曜日ではありません")
        sys.exit(1)
    if not site_open():
        print("[中止] 平塚の予約サイトが使えない時間です(6:00〜23:00)")
        sys.exit(1)

    accounts = {i: (uid, pw) for i, uid, pw in ht.load_accounts()}
    if idx not in accounts:
        print(f"[エラー] ID{idx} は登録されていません(登録数 {len(accounts)})")
        sys.exit(1)
    uid, pw = accounts[idx]
    print(f"[試験] ID{idx} / {d.isoformat()}(日) {start} {face} / モード {mode}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo", viewport={"width": 1280, "height": 1000})
        page = ctx.new_page()
        try:
            ht.login(page, uid, pw)
            rows = ht.read_list(page, ["抽選申込内容の確認と削除", "抽選申込内容", "当選確認"])
            why = check_limits(rows, d.month, d.day, start, face)
            if why:
                print(f"[中止] {why}")
                sys.exit(1)
            before = count_slot(rows, d.month, d.day, start, face)
            r, page = apply_one(page, d.year, d.month, d.day, start, face, confirm=(mode == "run"))
            if r == "sent":
                if not verify(page, d.month, d.day, start, face, before):
                    print("[エラー] 抽選申込の一覧に載っていません。画面で確かめてください")
                    sys.exit(1)
                print("[本番] 申込できました")
        except LoginFailed:
            print(f"[エラー] ID{idx} でログインできませんでした(再試行はしません)")
            sys.exit(1)
        finally:
            ctx.close()
            browser.close()


if __name__ == "__main__":
    main()
