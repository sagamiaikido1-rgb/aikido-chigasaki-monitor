import os, sys, tempfile, json
from datetime import date, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import flow, simple
import lottery_check as lc

tmp = tempfile.mkdtemp()
flow.STATE = tmp + "/flow_{ym}.json"
flow.HISTORY = tmp + "/history_{ym}.jsonl"
os.environ["PLAN_MONTH"] = "2027-02"
os.environ["SEND_MAIL"] = "0"
os.environ.pop("REGISTER_MODE", None)
lc.load_accounts = lambda: [(i, f"u{i}", "p") for i in range(1, 19)]
sent = []
flow.send = lambda subj, lines: sent.append((subj, lines))

av = {}
d = date(2027, 2, 1)
while d.month == 2:
    if d.weekday() == 2:
        av[(d, "夜", "柔道")] = "○"
    if d.weekday() == 6:
        for r in ("柔道", "柔剣"):
            av[(d, "朝", r)] = "○"
        av[(d, "夜", "柔道")] = "○"
    d += timedelta(days=1)
site = {"counts": {}, "current": {}}
flow.read_site = lambda ym, acc: (dict(av), dict(site["counts"]), {i: set(v) for i, v in site["current"].items()}, [], {})
doc = {"v": None}
flow.read_doc = lambda ym: doc["v"]

# 1日: 申込期間の前(件数なし)は仮の案
flow.cmd_plan(date(2026, 12, 1))
st = flow.load_state("2027-02")
assert st["version"] == 3 and st["preview"] and len(st["slots"]) == 8
assert all(len(v) == 6 for v in st["plan"].values())
# 期間中(件数あり)
site["counts"] = {s["g"]: 0 for s in st["slots"]}
flow.cmd_plan(date(2026, 12, 1))
st = flow.load_state("2027-02")
assert not st["preview"] and "申込案" in sent[-1][0]
# 仮の案のうちに代表が決めたIDは、1日に作り直しても引き継ぐ
g0 = st["slots"][0]["g"]
doc["v"] = {"days": {g0: {"ok": True, "room": "judo", "ids": [1, 2, 3, 4, 5, 13]}}}
flow.cmd_plan(date(2026, 12, 1))
st = flow.load_state("2027-02")
assert st["plan"][g0] == [1, 2, 3, 4, 5, 13]
doc["v"] = None
flow.cmd_plan(date(2026, 12, 1))
st = flow.load_state("2027-02")

# 代表が承認して申し込まれた後の状態
cur = {i: set() for i in range(1, 19)}
for g, v in st["plan"].items():
    for i in v:
        cur[i].add(g)
site["current"] = cur
S = "2027-02-21 0900-1200"
site["counts"] = {g: 6 for g in st["plan"]}
site["counts"][S] = 8                    # 柔道場に申し込む日は柔道場の表の数(他団体2。2026-12-12)
site["counts"][S + " 柔剣"] = 9          # 剣道場だけの1件は数えない
n0 = len(sent)
flow.cmd_check(date(2026, 12, 10))
assert len(sent) == n0 + 1 and "見込み" in sent[-1][0]
flow.cmd_check(date(2026, 12, 11))          # 同じ状況は繰り返し送らない
assert len(sent) == n0 + 1
st = flow.load_state("2027-02")
r = [x for x in st["check"]["rows"] if x["g"] == S][0]
assert len(r["add"]) == 2 and r["both"] == 6 and len(r["options"]) == 4   # 80%まで(＋2)、上限9件まで(＋3)

# 15日18時すぎ: 代表に足す件数を決めてもらうメール(1回だけ)
os.environ["FORCE_DECIDE"] = "1"
n1 = len(sent)
flow.cmd_check(date(2026, 12, 15))
assert len(sent) == n1 + 1 and "決めてください" in sent[-1][0] and "＋3:" in "\n".join(sent[-1][1])
flow.cmd_check(date(2026, 12, 15))
assert len(sent) == n1 + 1
os.environ.pop("FORCE_DECIDE")

# 15日21時: 代表の決定がない → 1日の案は申込済み、提案2件を自動(確認のみなので記録なし)
flow.cmd_auto(date(2026, 12, 15), final=False)
st = flow.load_state("2027-02")
acts = st["auto"]["21"]["actions"]
assert sum(len(a["add"]) for a in acts.values()) == 2 and all(S in a["add"] for a in acts.values())
# 15日に代表が件数を決めた(final15) → その内容だけ(足し増ししない)。2/21 は＋3件で9件
extra = [i for i in range(18, 0, -1) if not any(k[:10] == S[:10] for k in cur[i])][:3]
doc["v"] = {"final15": True, "days": {S: {"ok": True, "room": "judo", "ids": st["plan"][S] + extra}}}
flow.cmd_auto(date(2026, 12, 15), final=False)
acts = flow.load_state("2027-02")["auto"]["21"]["actions"]
assert sorted(map(int, acts)) == sorted(extra) and all(a["add"] == [S] for a in acts.values())
# 代表が 2/21 を柔剣にしていた場合: 柔道場の6件を柔剣道場へ移し、さらに足す
doc["v"] = {"days": {S: {"ok": True, "room": "kenjo", "ids": st["plan"][S]}}}
flow.cmd_auto(date(2026, 12, 15), final=False)
acts = flow.load_state("2027-02")["auto"]["21"]["actions"]
moved = [a for a in acts.values() if S in a["cancel"]]
assert len(moved) == 6 and all(S + " 柔剣" in a["add"] for a in moved)
# × を付けた日は何もしない
doc["v"] = {"days": {S: {"ok": False, "room": "judo", "ids": []}}}
flow.cmd_auto(date(2026, 12, 15), final=False)
acts = flow.load_state("2027-02")["auto"]["21"]["actions"]
assert not any(S in k for a in acts.values() for k in a["add"] + a["cancel"])
# 締切前(21:30〜): 18時すぎより他団体が増えた日だけ、見込みに関係なく9件まで足す
doc["v"] = None
n2 = len(sent)
flow.cmd_auto(date(2026, 12, 15), final=True)          # まだ増えていない → 何もしない・メールなし
st = flow.load_state("2027-02")
assert st["auto"]["late"][-1]["actions"] == {} and len(sent) == n2
assert st["decide_others"][S] == 2
site["counts"][S] += 1; site["counts"][S + " 柔剣"] += 1   # 2/21 に他団体(柔道場)が1件増えた
flow.cmd_auto(date(2026, 12, 15), final=True)
acts = flow.load_state("2027-02")["auto"]["late"][-1]["actions"]
n_add = sum(len(a["add"]) for a in acts.values())
assert n_add == 9 - 6 and all(a["add"] == [S] for a in acts.values()) and len(sent) == n2 + 1
# 15日でなければ動かない
os.environ.pop("PLAN_MONTH")
flow.cmd_auto(date(2026, 12, 14), final=True)
print("flow ok")
