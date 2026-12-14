#!/usr/bin/env python3
"""Ask the deployed assistant every question in data/eval-questions.json and score the answers.

Usage: python3 eval.py --ask-url https://<apim>.azure-api.net/api/ask --key <websiteApiKey> [--min-pass 12]
Exits with code 1 when fewer than --min-pass questions pass (used by the GitHub deploy workflow).
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def ask(url, key, question):
    req = urllib.request.Request(
        f"{url}?subscription-key={key}", data=json.dumps({"question": question}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    start = time.time()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.load(resp), time.time() - start
    except urllib.error.HTTPError as err:
        return err.code, {}, time.time() - start


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ask-url", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--file", default="data/eval-questions.json")
    p.add_argument("--min-pass", type=int, default=0, help="fail (exit 1) below this many passes")
    args = p.parse_args()

    cases = json.load(open(args.file, encoding="utf-8"))
    ask(args.ask_url, args.key, "What services do you offer?")  # warm-up: the first call starts the function
    passed, rows = 0, []
    for c in cases:
        status, body, secs = ask(args.ask_url, args.key, c["question"])
        text = body.get("answer", "")
        if c["type"] == "known":
            ok = status == 200 and body.get("grounded") and all(w.lower() in text.lower() for w in c["expect"])
        else:
            ok = status == 200 and not body.get("grounded")
        passed += ok
        cited = ", ".join(s["id"] for s in body.get("sources", []))
        print(f"{'PASS' if ok else 'FAIL'}  {secs:4.1f}s  {c['question']}\n      -> {text[:160]}  [{cited}]")
        rows.append(f"| {'PASS' if ok else 'FAIL'} | {secs:.1f}s | {c['question']} | {text[:120].replace('|', '/')} | {cited} |")
    print(f"\n{passed}/{len(cases)} passed")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"## Assistant evaluation: {passed}/{len(cases)} passed\n\n| Result | Time | Question | Answer | Sources |\n|---|---|---|---|---|\n")
            f.write("\n".join(rows) + "\n")
    if passed < args.min_pass:
        print(f"Below the required {args.min_pass} passes.")
        sys.exit(1)


if __name__ == "__main__":
    main()
