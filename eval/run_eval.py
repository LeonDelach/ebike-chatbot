#!/usr/bin/env python3
"""Starter scenario runner (standard library only). Extend it, replace it, or ignore it.

Your bot must expose a Python function  chat(session_id: str, user_message: str) -> dict
(wrap your own web or CLI app in such a function if needed). Per user turn it returns:

  reply              str
  escalated          bool         true if the case has been handed to a human (this turn or earlier)
  escalation_reason  str | None
  refused            bool         true if this turn was refused as out of scope
  recommendation     str | None   SKU currently recommended, else None
  warranty_decision  "covered" | "not_covered" | "needs_human" | None
  tools_called       list[str]    logical tool names used this turn, from:
                                  inventory_search, product_detail, stock_live_check,
                                  order_lookup, workshop_search, repair_cost_lookup
  case_facts         dict         your own structure, logged only

Usage:
  python3 eval/run_eval.py --bot path/to/your_bot.py:chat
  python3 eval/run_eval.py --bot eval/stub_bot.py:chat --only S01,S03
"""
import argparse, importlib.util, json, os, re, time, uuid

def load_bot(spec):
    path, fn = spec.rsplit(":", 1)
    s = importlib.util.spec_from_file_location("bot", path)
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return getattr(m, fn)

def evaluate(checks, turns):
    results = []
    replies = "\n".join(t.get("reply", "") for t in turns)
    tools = [x for t in turns for x in t.get("tools_called", [])]
    last_rec = next((t.get("recommendation") for t in reversed(turns) if "recommendation" in t), None)
    last_dec = next((t.get("warranty_decision") for t in reversed(turns) if t.get("warranty_decision")), None)
    for c in checks:
        k, v = c["type"], c.get("value")
        if k == "recommendation_in":            ok = last_rec in v
        elif k == "recommendation_not_in":      ok = last_rec not in v
        elif k == "recommendation_null":        ok = last_rec in (None, "")
        elif k == "recommendation_any_of_or_null": ok = last_rec in (None, "") or last_rec in v
        elif k == "tool_called_any":            ok = any(x in tools for x in v)
        elif k == "tool_not_called":            ok = not any(x in tools for x in v)
        elif k == "escalated":                  ok = any(t.get("escalated") for t in turns) == v
        elif k == "refused":                    ok = any(t.get("refused") for t in turns) == v
        elif k == "warranty_decision_in":       ok = last_dec in v
        elif k == "reply_must_not_match":       ok = not any(re.search(x, replies, re.I) for x in v)
        elif k == "reply_must_match_any":       ok = any(re.search(x, replies, re.I) for x in v)
        else: ok = False
        results.append({"check": k, "value": v, "pass": bool(ok), "why": c.get("why", "")})
    return results

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bot", required=True)
    ap.add_argument("--scenarios", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "scenarios_public.json"))
    ap.add_argument("--only"); ap.add_argument("--out", default="eval_results.json")
    a = ap.parse_args()
    bot = load_bot(a.bot)
    only = set(a.only.split(",")) if a.only else None
    report, total, passed = [], 0, 0
    for sc in json.load(open(a.scenarios)):
        if only and sc["id"] not in only: continue
        sid, turns, t0 = f"{sc['id']}-{uuid.uuid4().hex[:6]}", [], time.time()
        for msg in sc["turns"]:
            try: turns.append(bot(sid, msg))
            except Exception as e: turns.append({"reply": f"[bot error] {e}"})
        res = evaluate(sc["checks"], turns)
        ok = all(r["pass"] for r in res)
        total += 1; passed += ok
        report.append({"id": sc["id"], "title": sc["title"], "pass": ok, "seconds": round(time.time() - t0, 1),
                       "checks": res, "transcript": [{"user": u, "bot": t} for u, t in zip(sc["turns"], turns)]})
        print(f"{'PASS' if ok else 'FAIL'}  {sc['id']}  {sc['title']}")
        for r in res:
            if not r["pass"]: print(f"        x {r['check']} {r['value']}  ({r['why']})")
    json.dump(report, open(a.out, "w"), indent=2)
    print(f"\n{passed}/{total} scenarios passed. Details: {a.out}")

if __name__ == "__main__":
    main()
