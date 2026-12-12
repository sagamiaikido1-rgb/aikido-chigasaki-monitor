# -*- coding: utf-8 -*-
"""
平塚の抽選申込を1件だけ取り消す(2026-12-12 試験。毎週2件に減らすため)。

使い方(GitHub Actions「合気道 平塚 抽選申込の取り消し(1件)」から手で動かす)
  CANCEL_ID    : ID番号(Secrets HIRATSUKA_ACCOUNTS の順。1=平塚合気会 2=協会 3=連盟 4=同好会)
  CANCEL_DATE  : 日付(例 2027-02-07)
  CANCEL_START : 開始時刻(例 15:00)
  CANCEL_FACE  : half(1/2面) / full(全面)
  APPLY_MODE   : dry = 一覧で取り消す行を見つけて「選択」まで(「抽選取消」は押さない)
                 run = 取り消す(最後の確認の画面の文言・日付を確かめてから押す)

安全のため
  - 1回の実行で1件だけ。その枠の申込がこのIDに1件もなければ何もしない
  - 取り消したあと、一覧を読み直して件数が1つ減ったかを確かめる
  - ログには ID番号・日付・件数・ボタンの名前だけを出す(団体名・利用者番号は出さない)
"""
import os
import re
import sys
from datetime import date

import hiratsuka as ht
import hiratsuka_apply as ha
import hiratsuka_status as hs
from samukawa import show_labels

FACE = {"half": "1/2面", "full": "全面"}
LIST = ["抽選申込内容の確認と削除", "抽選申込内容", "当選確認"]

# 一覧の中から、日付・時間・部屋が合う行を探し、その行の中のボタン類を調べる。合う行が1つなら印を付ける。
_ROW_JS = """([md1, md2, start, face]) => {
  const norm = s => (s || '').normalize('NFKC').replace(/\\s+/g, '');
  const hits = [];
  for (const tr of document.querySelectorAll('tr')) {
    if (tr.querySelector('tr')) continue;
    const t = norm(tr.innerText);
    if (!(t.includes(md1) || t.includes(md2))) continue;
    if (!t.includes(start) || !t.includes('第1武道場') || !t.includes(face)) continue;
    hits.push(tr);
  }
  const ctl = tr => [...tr.querySelectorAll('a, button, input, select')].map(e => ({
    tag: e.tagName.toLowerCase(), type: e.type || '', text: (e.innerText || e.value || e.alt || e.title || '').trim().slice(0, 20),
    name: (e.name || '').slice(0, 30), checked: !!e.checked}));
  hits.forEach((tr, n) => tr.setAttribute('data-cancel-row', String(n)));
  return {n: hits.length, controls: hits.map(ctl),
          status: hits.map(tr => (norm(tr.innerText).match(/(申込中|抽選待ち|抽選中|受付中|当選|落選)/) || [''])[0])};
}"""


def open_list(page):
    ht.go_user_page(page)
    if not ht._click_any(page, LIST, timeout=10000):
        raise RuntimeError("抽選申込の一覧が見つかりません")
    page.wait_for_timeout(2500)


def find_row(page, d: date, start: str, face: str):
    """一覧の全ページから、合う行を探す(見つかったページで止まる)。"""
    md1, md2 = f"{d.month:02d}/{d.day:02d}", f"{d.month}/{d.day}("
    for _ in range(10):
        res = page.evaluate(_ROW_JS, [md1, md2, start, face])
        if res["n"]:
            return res
        nxt = page.get_by_role("link", name="次へ")
        if not ht._visible(nxt):
            return res
        nxt.first.click(timeout=8000)
        page.wait_for_timeout(2500)
    return {"n": 0, "controls": [], "status": []}


def body_words(page):
    b = ha._body(page)
    return [t for t in re.findall(r"[^。]{0,25}(?:取消|取り消|削除|よろしい|完了|エラー|できません)[^。]{0,20}", b)
            if not re.search(r"\d{6,}|さん", t)][:6]


def main():
    from playwright.sync_api import sync_playwright

    i = int(os.environ["CANCEL_ID"])
    d = date.fromisoformat(os.environ["CANCEL_DATE"].strip())
    start = os.environ.get("CANCEL_START", "15:00").strip()
    fk = os.environ.get("CANCEL_FACE", "half").strip()
    mode = os.environ.get("APPLY_MODE", "dry").strip()
    if fk not in FACE or mode not in ("dry", "run"):
        print("[エラー] CANCEL_FACE は half/full、APPLY_MODE は dry/run です")
        sys.exit(1)
    face = FACE[fk]
    acc = {n: (uid, pw) for n, uid, pw in ht.load_accounts()}
    if i not in acc:
        print(f"[エラー] ID{i} が登録されていません")
        sys.exit(1)
    print(f"平塚 取り消し: ID{i} {d.month}/{d.day} {start} {face} / {mode}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo", viewport={"width": 1280, "height": 1000})
        page = ctx.new_page()
        dialogs = []

        def on_dialog(dg):
            dialogs.append(dg.message[:60])
            print("[画面] 確認の窓:", dg.message[:60])
            dg.accept() if mode == "run" else dg.dismiss()
        page.on("dialog", on_dialog)

        ht.login(page, *acc[i])
        rows = ht.read_list(page, LIST)
        before = ha.count_slot(rows, d.month, d.day, start, face)
        print(f"[一覧] この枠({face})の申込 {before}件")
        if before < 1:
            print("このIDには、この枠の申込がありません。何もしません")
            return

        open_list(page)
        print("[画面] 一覧:", ha.headings(page))
        res = find_row(page, d, start, face)
        print(f"[一覧] 合う行 {res['n']}行 / 状態 {res['status']}")
        for n, c in enumerate(res["controls"]):
            print(f"[一覧] 行{n + 1}のボタン類:", c)
        show_labels(page)
        if res["n"] < 1:
            raise RuntimeError("取り消す行が画面で見つかりません")

        # 平塚の画面(2026-12-12 大川さんの画面写真で確認): 行の「選択」で取り消す申込を選び、下の赤い「抽選取消」を押す
        row = page.locator("[data-cancel-row='0']")
        sel = row.locator("input[type=image]")
        if sel.count() != 1:
            raise RuntimeError(f"行の中の「選択」が1つではありません({sel.count()}個)")
        sel.first.click(timeout=8000)
        page.wait_for_timeout(3000)
        print("[画面] 選択のあと:", ha.headings(page), body_words(page))
        hs.show_images(page)
        has_cancel = ht._visible(page.locator("input[type=image][alt*='抽選取消'], img[alt*='抽選取消']")) \
            or ht._visible(page.get_by_text("抽選取消", exact=False))
        print("[画面] 「抽選取消」ボタン:", "あり" if has_cancel else "見当たらない")
        if mode == "dry":
            print("[試験] 選択まで進みました。「抽選取消」は押していません。")
            return

        # ---- ここから本番
        if not hs._click(page, ["抽選取消"], timeout=8000, exclude=("いいえ",)):
            raise RuntimeError("「抽選取消」が見つかりません")
        print("[本番] 「抽選取消」を押しました")
        page.wait_for_timeout(3000)
        print("[画面]", ha.headings(page), body_words(page))
        hs.show_images(page)
        b = ha._body(page)
        if any(w in b for w in ("よろしいですか", "取消しますか", "取り消しますか", "取消確認", "取消内容")):
            if not (f"{d.month:02d}/{d.day:02d}" in b or f"{d.month}/{d.day}(" in b):
                raise RuntimeError("確認の画面に、この日付が見当たりません。押さずに止めます")
            others = [x for x in re.findall(r"(\d{2})/(\d{2})\(", b) if (int(x[0]), int(x[1])) != (d.month, d.day)]
            if others:
                raise RuntimeError(f"確認の画面に、ほかの日付({len(others)}件)も出ています。押さずに止めます")
            # 「抽選申込取消内容の確認」→「抽選申込取消確定」と、2回「はい」を聞かれる(2026-12-12 run で確認)
            for n in range(1, 4):
                if not hs._click_exact(page, "はい"):
                    raise RuntimeError("確認の画面の「はい」が見つかりません")
                print(f"[本番] 確認の画面で「はい」を押しました({n}回目)")
                page.wait_for_timeout(3000)
                print("[画面]", ha.headings(page), body_words(page))
                b = ha._body(page)
                if "よろしいですか" not in b or "取消" not in "".join(ha.headings(page)):
                    break
            hs.show_images(page)

        rows = ht.read_list(page, LIST)
        after = ha.count_slot(rows, d.month, d.day, start, face)
        print(f"[本番] この枠({face})の申込 {before}件 → {after}件")
        ctx.close()
        browser.close()
        if after != before - 1:
            print("::error::件数が1つ減っていません。予約サイトで確かめてください")
            sys.exit(1)
        print("取り消しました。")


if __name__ == "__main__":
    main()
