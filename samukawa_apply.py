# -*- coding: utf-8 -*-
"""
合気道:寒川(寒川総合体育館 武道場畳・土曜)の抽選申込を、1件だけ操作する。

モード dry(試験)と run(本番)がある。どちらも次の順に進む:
  ログイン → 申込状況で今の申込数を確かめる → その日の空き状況の画面(直接URL)
  → 3つの部屋(床＋畳・床・畳)の件数を読む → 「武道場畳」の指定の時間を選ぶ
  → 抽選申込へ → 利用目的「合気道」・人数20人 → 支払方法(現金) → 確認
  → 「注意事項を確認しました」→ dry はここで止まる。run は確認画面の内容を確かめてから「申込確定」を押し、
  申込状況を読み直して、その枠の申込が増えたことを確かめる(2026-12-01 に dry で確認済み)。

安全のため
  - 本番(run)は、管理画面で代表が確定した計画からだけ動かす(試験の入力欄からは dry しか動かない)
  - 申込前に、そのIDの今の申込数(月4件まで)と、同じ枠への重複を確かめる
  - 寒川のサイトはほかの時間帯からの接続を断るため、ブラウザを日本時間・日本語にする
  - ログには ID番号だけを出す(団体名・利用者番号は出さない)
"""

import os
import re
import sys
import unicodedata
from datetime import date
from zoneinfo import ZoneInfo

import samukawa as sk
from samukawa import LoginFailed, show_labels

JST = ZoneInfo("Asia/Tokyo")
MONTHLY_LIMIT = 4          # 1つのIDで月4回まで
ROOM = "武道場畳"
ROOMS = ("武道場床+畳", "武道場床", "武道場畳")
STARTS = ("09:00", "12:00", "15:00", "18:00")
PURPOSE = "合気道"
PEOPLE = 20
DAY_URL = (sk.BASE_URL + "/FacilityAvailability/Index/143219/0013"
           "?rc=003&pt[0]=1&ptn=2&d={d}&sd={d}&ed={d}")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


# ---------------------------------------------------------------- 画面を使わない部分

def check_limits(cards, year: int, month: int, day: int, start: str):
    """このIDの申込一覧から、申し込めるかを確かめる。だめなら理由を返す。"""
    mine = [c for c in cards if (c["year"], c["month"]) == (year, month) and c["kind"] == "抽選"
            and sk.classify(c["status"], c["kind"]) not in ("取消", "落選")
            and "取消" not in c["status"]]
    if len(mine) >= MONTHLY_LIMIT:
        return f"このIDは{month}月分をすでに{len(mine)}件申し込んでいます(上限{MONTHLY_LIMIT}件)"
    same = [c for c in mine if c["day"] == day and c["start"] == start
            and ROOM in c["facility"].replace(" ", "")]
    if same:
        return "このIDは同じ枠(武道場畳・同じ時間)にすでに申し込んでいます"
    return ""


def parse_count(text: str):
    """件数のセルの文字(例「抽選 3 (1)」「3(1)」「2」)から (申込数, かっこの数) を読む。"""
    t = norm(text)
    paren = re.search(r"[(（](\d+)[)）]", t)
    other = int(paren.group(1)) if paren else 0
    rest = re.sub(r"[(（]\d+[)）]", "", t)
    rest = re.sub(r"\d{1,2}:\d{2}", "", rest)
    nums = re.findall(r"\d+", rest)
    return (int(nums[0]) if nums else 0), other


# 空き状況の表から、部屋の行と時間の列を探す。選ぶセルには data-pick を付ける
_TABLE_JS = """([room, start, rooms]) => {
  // 1行が1部屋。部屋名のセルの後ろに「9時から12時 抽選申込可 …」のような枠のセルが並ぶ(2026-12-01 の画面で確認)
  const norm = s => (s || '').normalize('NFKC').replace(/\\s+/g, '');
  const rows = [...document.querySelectorAll('tr')];
  const out = {};
  let pick = null;
  const sh = parseInt(start, 10);
  for (const tr of rows) {
    const cells = [...tr.children];
    if (cells.length < 2) continue;
    const name = norm(cells[0].innerText);
    const hit = rooms.map(norm).filter(r => name.includes(r)).sort((a, b) => b.length - a.length)[0];
    if (!hit) continue;
    const row = {};
    // 枠は1つのセルの中に並んでいる。「N時からM時」をちょうど1つ含む、いちばん外側の部品を1枠とみなす
    const cnt = el => (norm(el.innerText).match(/\\d{1,2}時から\\d{1,2}時/g) || []).length;
    const slots = [];
    for (const c of cells.slice(1)) {
      if (cnt(c) === 1) { slots.push(c); continue; }
      for (const e of c.querySelectorAll('*')) {
        if (cnt(e) === 1 && e.parentElement && cnt(e.parentElement) > 1) slots.push(e);
      }
    }
    for (const c of slots) {
      const t = norm(c.innerText);
      const m = t.match(/(\\d{1,2})時から(\\d{1,2})時/);
      const key = String(m[1]).padStart(2, '0') + ':00';
      const alt = [...c.querySelectorAll('img')].map(im => im.alt || im.title || '').join(' ');
      row[key] = (t.replace(m[0], '') + ' ' + alt).trim().slice(0, 60);
      if (hit === norm(room) && parseInt(m[1], 10) === sh) {
        const el = c.matches('a, button, input, label') ? c : (c.querySelector('a, button, input, label') || c.closest('a, button') || c);
        el.setAttribute('data-pick', '1');
        pick = {kind: el.tagName.toLowerCase(), html: el.outerHTML.replace(/\\d{5,}/g, '#').slice(0, 300)};
      }
    }
    out[hit] = row;
  }
  const seen = rows.map(tr => [...tr.children].slice(0, 3).map(c => norm(c.innerText).slice(0, 30)).join('|')).filter(Boolean).slice(0, 12);
  return {rows: out, pick: pick, seen: seen};
}"""


def headings(page):
    try:
        hs_ = page.eval_on_selector_all("h1, h2, h3", "els => els.map(e => e.innerText.trim()).filter(Boolean)")
        return [h for h in hs_ if not re.search(r"\d{5,}|さん", h)][:5]
    except Exception:
        return []


def clear_overlay(page, wait_s=15):
    """画面を覆う表示(読み込み中・お知らせのダイアログ)が消えるのを待つ。お知らせなら閉じる。"""
    for n in range(wait_s):
        if not sk._visible(page.locator(".v-overlay--active")):
            return True
        dlg = page.locator(".v-dialog--active, [role=dialog]")
        if sk._visible(dlg):
            if n == 0:
                try:
                    t = norm(dlg.first.inner_text())
                    print("[診断] ダイアログ:", re.sub(r"\d{5,}", "#", t)[:120])
                except Exception:
                    pass
            for b in ("スキップ", "閉じる", "OK", "確認", "はい"):
                try:
                    btn = dlg.first.get_by_role("button", name=b, exact=True)
                    if not btn.count():
                        btn = dlg.first.get_by_text(b, exact=True)
                    if btn.count():
                        btn.first.click(timeout=3000)
                        print(f"[試験] ダイアログの「{b}」を押しました")
                        break
                except Exception:
                    continue
        page.wait_for_timeout(1000)
    print("[注意] 画面を覆う表示が消えません")
    return False


def _click_any(page, names, timeout=8000):
    for n in names:
        if sk._click_text(page, n, exact=False, timeout=timeout):
            return n
        timeout = 2000
    return None


def read_day(page, d: date, start: str):
    """その日の空き状況の画面を開き、3部屋の件数を読む。指定の枠に印を付ける。"""
    page.goto(DAY_URL.format(d=d.isoformat()), wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(3500)
    res = page.evaluate(_TABLE_JS, [ROOM, start, list(ROOMS)])
    counts = {r: {t: parse_count(x) for t, x in row.items()} for r, row in res["rows"].items()}
    return res, counts


# ---------------------------------------------------------------- 実行

_FORM_JS = """() => [...document.querySelectorAll('input, select, textarea, [role=combobox], [role=button][aria-haspopup]')]
  .filter(e => e.offsetParent !== null)
  .map(e => {
    const box = e.closest('.v-input, .v-text-field, .v-select, fieldset, tr, div');
    const lab = (box && box.querySelector('label, legend, th') || {}).innerText || e.getAttribute('aria-label') || e.name || '';
    return [e.tagName.toLowerCase() + (e.type ? ':' + e.type : ''), lab.trim().slice(0, 20),
            (e.value || '').slice(0, 20), e.checked ? 'on' : '', e.disabled ? 'disabled' : '', e.required ? 'req' : ''].join(' | ');
  })"""


def show_form(page):
    """診断用:入力欄の種類・見出し・入った値をログに出す(申込の内容だけで、個人情報は入らない画面)。"""
    try:
        for x in page.evaluate(_FORM_JS)[:25]:
            print("[診断] 欄:", x)
        b = page.get_by_role("button", name=re.compile("支払方法へ"))
        if b.count():
            print("[診断] 「支払方法へ」:", "押せない" if b.first.is_disabled() else "押せる")
        err = page.locator(".v-messages__message, .error--text")
        for t in err.all_inner_texts()[:5]:
            if t.strip():
                print("[診断] 注意書き:", t.strip()[:60])
    except Exception as e:
        print(f"[診断] 入力欄の確認に失敗({type(e).__name__})")


def fill_form(page):
    """利用目的と人数を入れる。利用目的は、文字を入れると候補の一覧が出る欄(一覧から選ぶ必要がある)。"""
    done = False
    try:
        box = page.get_by_label(re.compile("利用目的")).first
        box.click(timeout=4000)
        box.fill("", timeout=4000)
        box.type(PURPOSE, delay=80)
        page.wait_for_timeout(1500)
        menu = page.locator(".menuable__content__active")
        items = menu.locator(".v-list-item, [role=option]")
        names = [norm(t) for t in items.all_inner_texts()]
        print("[診断] 利用目的の候補:", names[:15])
        hit = [i for i, t in enumerate(names) if t == PURPOSE] or [i for i, t in enumerate(names) if PURPOSE in t]
        if hit:
            items.nth(hit[0]).click(timeout=4000)
            page.wait_for_timeout(800)
            done = True
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
    except Exception as e:
        print(f"[診断] 利用目的の入力に失敗({type(e).__name__})")
    print(f"[試験] 利用目的「{PURPOSE}」: {'候補から選びました' if done else '選べませんでした'}")

    ok = False
    for loc in (page.get_by_label(re.compile("人数")), page.locator("input[type=number]")):
        try:
            if loc.count():
                loc.first.fill(str(PEOPLE), timeout=4000)
                ok = True
                break
        except Exception:
            continue
    print(f"[試験] 人数 {PEOPLE}人: {'入れました' if ok else '入れられませんでした'}")
    return done and ok


def apply_one(page, d: date, start: str, confirm: bool = False):
    """1件を申込確定の画面まで進める。confirm=True のときだけ「申込確定」を押す。"""
    res, counts = read_day(page, d, start)
    if not res["rows"]:
        print("[診断] 表の行:", res.get("seen"))
        raise RuntimeError("空き状況の表が読めませんでした")
    for r in ROOMS:
        row = counts.get(r)
        if row:
            print(f"[件数] {r}: " + " / ".join(f"{t} {n}件" + (f"(他面{o})" if o else "") for t, (n, o) in sorted(row.items())))
            print(f"       (画面の文字: {res['rows'][r]})")
    if not res.get("pick"):
        raise RuntimeError(f"{ROOM} {start} の枠が見つかりません")
    print(f"[試験] 枠 {d} {ROOM} {start} を選びます(部品: {res['pick']['html']})")
    clear_overlay(page)
    page.locator("[data-pick='1']").first.click(timeout=8000)
    page.wait_for_timeout(1500)
    show_labels(page)

    step = _click_any(page, ["抽選申込へ", "確認", "次へ"])
    if not step:
        raise RuntimeError("枠を選んだあとのボタンが見つかりません")
    page.wait_for_timeout(3000)
    if step != "抽選申込へ":
        print("[試験] 画面:", headings(page))
        show_labels(page)
        if not _click_any(page, ["抽選申込へ", "申込へ", "次へ"]):
            raise RuntimeError("「抽選申込へ」が見つかりません")
        page.wait_for_timeout(3000)
    print("[試験] 画面:", headings(page))
    body = norm(page.inner_text("body"))
    if ROOM not in body:
        raise RuntimeError(f"申込画面の部屋が「{ROOM}」ではありません。中止します")
    show_labels(page)
    if not fill_form(page):
        show_form(page)
        raise RuntimeError("利用目的・人数を入れられませんでした")

    clear_overlay(page, 5)
    show_form(page)
    pay = page.get_by_role("button", name=re.compile("支払方法へ"))
    try:
        pay.first.click(timeout=10000)
    except Exception as e:
        print("[診断] 「支払方法へ」を押せない理由:", str(e).splitlines()[-3:])
        raise RuntimeError("「支払方法へ」を押せません")
    page.wait_for_timeout(3000)
    if sk._visible(page.get_by_text("エラーがあります")):
        show_form(page)
        raise RuntimeError("申込内容の入力にエラーがあります(支払方法へ進めません)")
    page.wait_for_timeout(3000)
    print("[試験] 画面:", headings(page))
    show_labels(page)
    for loc in (page.get_by_role("radio", name=re.compile("現金")), page.get_by_label(re.compile("現金")),
                page.get_by_text("現金", exact=False)):
        try:
            if loc.count():
                loc.first.click(timeout=4000)
                print("[試験] 支払方法「現金」を選びました")
                break
        except Exception:
            continue

    if not _click_any(page, ["確認", "次へ"]):
        raise RuntimeError("支払方法のあとの「確認」が見つかりません")
    page.wait_for_timeout(3000)
    print("[試験] 画面:", headings(page))
    body = norm(page.inner_text("body"))
    for w in (ROOM, f"{d.month}/{d.day}", start.lstrip("0"), PURPOSE, "現金"):
        print(f"       確認画面に「{w}」: {'あり' if norm(w) in body else 'なし'}")
    if not tick_notice(page):
        raise RuntimeError("「注意事項を確認しました」に印を付けられませんでした")
    print("[試験] ここで止まります。この画面のボタンは押しません:")
    show_labels(page)
    btn = page.get_by_role("button", name=re.compile("申込確定"))
    if not confirm:
        print(f"[試験] 「申込確定」ボタン: {'あり' if btn.count() else '見つからず'}。申込はしていません。")
        return "dry"
    body = norm(page.inner_text("body"))
    for w in (ROOM, f"{d.month}/{d.day}", start.lstrip("0")):
        if norm(w) not in body:
            raise RuntimeError(f"確認画面に「{w}」がないため、確定しません")
    if not btn.count() or btn.first.is_disabled():
        raise RuntimeError("「申込確定」を押せません(注意事項の印などを確かめてください)")
    show_checks(page, "押す前")
    btn.first.click(timeout=10000)
    page.wait_for_timeout(4000)
    show_checks(page, "押した後")
    clear_overlay(page, 5)
    print("[本番] 「申込確定」を押しました。画面:", headings(page))
    show_labels(page)
    return "sent"


_NOTICE_JS = """() => {
  // 「注意事項を確認しました」のチェックボックスに目印を付け、今の状態を返す
  const e = [...document.querySelectorAll('input[type=checkbox], [role=checkbox]')]
    .find(x => ((x.closest('.v-input, label, div') || {}).innerText || '').includes('注意事項を確認しました'));
  if (!e) return null;
  e.setAttribute('data-notice', '1');
  const box = e.closest('.v-input') || e.parentElement;
  if (box) box.setAttribute('data-notice-box', '1');
  const lab = e.id ? document.querySelector(`label[for="${e.id}"]`) : null;
  if (lab) lab.setAttribute('data-notice-label', '1');
  return e.checked || e.getAttribute('aria-checked') === 'true';
}"""


def tick_notice(page) -> bool:
    """「注意事項を確認しました」に印を付け、本当に付いたかを確かめる(2026-12-01: 文字を押すだけでは付かなかった)。"""
    state = page.evaluate(_NOTICE_JS)
    if state is None:
        print("[診断] 「注意事項を確認しました」のチェックボックスが見つかりません")
        return False
    tries = [
        ("ラベル", lambda: page.locator("[data-notice-label='1']").first.click(timeout=4000)),
        ("丸印", lambda: page.locator("[data-notice-box='1'] .v-input--selection-controls__ripple").first.click(timeout=4000)),
        ("チェックボックス", lambda: page.locator("[data-notice='1']").first.check(timeout=4000, force=True)),
        ("囲み", lambda: page.locator("[data-notice-box='1'] .v-input__slot").first.click(timeout=4000)),
    ]
    for name, act in tries:
        if state:
            break
        try:
            act()
            page.wait_for_timeout(600)
        except Exception:
            pass
        state = page.evaluate(_NOTICE_JS)
        if state:
            print(f"[試験] 「注意事項を確認しました」に印を付けました({name})")
    return bool(state)


_CHECK_JS = """() => {
  const vis = e => e.offsetParent !== null || getComputedStyle(e).position === 'fixed';
  const boxes = [...document.querySelectorAll('input[type=checkbox], [role=checkbox]')].map(e => {
    const box = e.closest('.v-input, label, div');
    return ((box && box.innerText) || '').trim().slice(0, 25) + ' = ' + (e.checked || e.getAttribute('aria-checked') === 'true' ? '印あり' : '印なし');
  });
  const msgs = [...document.querySelectorAll('[role=alert], [role=alertdialog], [role=dialog], .v-snack__content, .v-messages__message, .v-alert, .error--text')]
    .filter(vis).map(e => e.innerText.trim().replace(/\\s+/g, ' ').slice(0, 80)).filter(Boolean);
  const words = (document.body.innerText.match(/[^\\n]*(エラー|できません|してください|必須|完了|受け付け)[^\\n]*/g) || []).map(t => t.trim().slice(0, 60));
  return {boxes, msgs, words: [...new Set(words)].slice(0, 10)};
}"""


def show_checks(page, when):
    """診断用: 確定の前後のチェックボックス・注意書き・メッセージ(個人情報の出ない部分だけ)。"""
    try:
        r = page.evaluate(_CHECK_JS)
        hide = lambda xs: [re.sub(r"\d{5,}", "#", x) for x in xs if "さん" not in x]
        print(f"[診断] {when} チェック:", hide(r["boxes"]))
        print(f"[診断] {when} 表示:", hide(r["msgs"]))
        print(f"[診断] {when} 文言:", hide(r["words"]))
    except Exception as e:
        print(f"[診断] {when} の確認に失敗({type(e).__name__})")


def verify(page, d: date, start: str, before: int) -> bool:
    """申込状況を読み直し、その枠の抽選申込が増えたかを確かめる。"""
    sk.open_lottery_list(page)
    cards = sk.read_all_pages(page, max_pages=40)
    now = count_slot(cards, d, start)
    print(f"[本番] 申込状況で確認: この枠の申込 {before}件 → {now}件")
    return now > before


def count_slot(cards, d: date, start: str) -> int:
    return len([c for c in cards if (c["year"], c["month"], c["day"]) == (d.year, d.month, d.day)
                and c["start"] == start and c["kind"] == "抽選" and ROOM in c["facility"].replace(" ", "")
                and sk.classify(c["status"], c["kind"]) not in ("取消", "落選")])


def main():
    from playwright.sync_api import sync_playwright

    mode = os.environ.get("APPLY_MODE", "dry").strip()
    if mode not in ("dry", "run"):
        print("[エラー] モードは dry(試験)か run(本番)です")
        sys.exit(1)
    try:
        idx = int(os.environ["APPLY_ID"])
        d = date.fromisoformat(os.environ["APPLY_DATE"].strip())
        start = os.environ.get("APPLY_START", "12:00").strip()
        assert start in STARTS
    except Exception:
        print("[エラー] ID番号・日付(例 2027-02-13)・開始時刻(例 12:00)を正しく入れてください")
        sys.exit(1)
    if d.weekday() != 5:
        print("[エラー] 土曜日ではありません")
        sys.exit(1)

    accounts = {i: (uid, pw) for i, uid, pw in sk.load_accounts()}
    if idx not in accounts:
        print(f"[エラー] ID{idx} は登録されていません(登録数 {len(accounts)})")
        sys.exit(1)
    uid, pw = accounts[idx]
    print(f"[試験] ID{idx} / {d.isoformat()}(土) {ROOM} {start} / モード {mode}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(locale="ja-JP", timezone_id="Asia/Tokyo", viewport={"width": 1280, "height": 1000})
        page = ctx.new_page()
        try:
            sk.login(page, uid, pw)
            sk.open_lottery_list(page)
            cards = sk.read_all_pages(page, max_pages=40)
            why = check_limits(cards, d.year, d.month, d.day, start)
            if why:
                print(f"[中止] {why}")
                sys.exit(1)
            before = count_slot(cards, d, start)
            r = apply_one(page, d, start, confirm=(mode == "run"))
            if r == "sent":
                if not verify(page, d, start, before):
                    print("[エラー] 申込状況に載っていません。画面で確かめてください")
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
