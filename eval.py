"""Evaluate the issue agent on real, already-fixed bugs from python-humanize/humanize.

For each test case:
  1. Check out the humanize repo at the commit JUST BEFORE the real fix, so the bug exists.
  2. Run the agent on the issue text.
  3. Check whether the agent's relevant_files include the file the real fix changed.

Usage:
    python eval.py --repo ./humanize                 # all cases
    python eval.py --repo ./humanize --limit 3       # try the first 3 first (cheaper)
"""

import argparse
import json
import subprocess
import sys
import time

from agent import MODEL, analyze_issue

PASS_THRESHOLD = 0.85


def git(repo: str, *args: str) -> str:
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout.strip()


def normalize(path: str) -> str:
    """'.\\src\\humanize\\time.py' and './src/humanize/time.py' -> 'src/humanize/time.py'."""
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lower()


def score_case(case: dict, result: dict) -> dict:
    expected = {normalize(f) for f in case["expected_files"]}
    plan = result.get("plan") or {}
    predicted = {normalize(f) for f in plan.get("relevant_files", [])}
    found = expected & predicted
    return {
        "id": case["id"],
        "valid_json": bool(result.get("valid")),
        "hit": bool(found),                                     # found at least one right file
        "recall": len(found) / len(expected),                   # share of right files found
        "precision": len(found) / len(predicted) if predicted else 0.0,
        "predicted": sorted(predicted),
        "expected": sorted(expected),
        "confidence": plan.get("confidence_score"),
        "forced_final": bool(result.get("forced_final")),
        "tool_calls": result.get("tool_calls", 0),
        "tokens": result.get("input_tokens", 0) + result.get("output_tokens", 0),
        "error": result.get("error"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="Path to your humanize clone")
    ap.add_argument("--cases", default="test_cases.json")
    ap.add_argument("--limit", type=int, default=None, help="Only run the first N cases")
    ap.add_argument("--out", default="eval_results.json")
    args = ap.parse_args()

    cases = json.load(open(args.cases, encoding="utf-8"))[: args.limit]

    if git(args.repo, "status", "--porcelain"):
        sys.exit("The humanize repo has local changes. Run 'git -C <repo> stash' or re-clone it first.")
    original_ref = git(args.repo, "rev-parse", "--abbrev-ref", "HEAD")

    rows = []
    try:
        for i, case in enumerate(cases, start=1):
            git(args.repo, "checkout", "-q", "--detach", case["base_commit"])
            start = time.time()
            try:
                result = analyze_issue(case["issue"], args.repo, verbose=False)
            except Exception as e:  # one broken case should not stop the whole eval
                result = {"plan": None, "valid": False, "error": f"{type(e).__name__}: {e}"}
            row = score_case(case, result)
            row["seconds"] = round(time.time() - start, 1)
            rows.append(row)
            mark = "PASS" if row["hit"] else "FAIL"
            print(f"[{i:>2}/{len(cases)}] {mark}  {case['id']:<28} predicted={row['predicted']}"
                  + (f"  error={row['error']}" if row["error"] else ""))
    finally:
        git(args.repo, "checkout", "-q", original_ref)  # always put the repo back

    n = len(rows)
    hit_rate = sum(r["hit"] for r in rows) / n
    summary = {
        "model": MODEL,
        "cases": n,
        "file_hit_rate": round(hit_rate, 3),
        "avg_recall": round(sum(r["recall"] for r in rows) / n, 3),
        "avg_precision": round(sum(r["precision"] for r in rows) / n, 3),
        "schema_valid_rate": round(sum(r["valid_json"] for r in rows) / n, 3),
        "avg_tool_calls": round(sum(r["tool_calls"] for r in rows) / n, 1),
        "avg_tokens": round(sum(r["tokens"] for r in rows) / n),
        "avg_seconds": round(sum(r["seconds"] for r in rows) / n, 1),
        "forced_answers": sum(r["forced_final"] for r in rows),
        "passed_threshold": hit_rate >= PASS_THRESHOLD,
    }

    print(f"\n=== Summary ({MODEL}) ===")
    print(f"Found the right file:  {sum(r['hit'] for r in rows)}/{n} ({hit_rate:.0%})")
    print(f"Valid JSON:            {summary['schema_valid_rate']:.0%}")
    print(f"Avg precision:         {summary['avg_precision']:.0%}  (how many listed files were right)")
    print(f"Avg tool calls:        {summary['avg_tool_calls']}")
    print(f"Avg tokens per issue:  {summary['avg_tokens']:,}")
    print(f"Avg seconds per issue: {summary['avg_seconds']}")
    print(f"Forced last-step answers: {summary['forced_answers']}")
    print(f"Target {PASS_THRESHOLD:.0%}:            {'PASSED' if summary['passed_threshold'] else 'NOT YET'}")

    json.dump({"summary": summary, "results": rows}, open(args.out, "w", encoding="utf-8"), indent=2)
    print(f"\nDetails saved to {args.out}")
    sys.exit(0 if summary["passed_threshold"] else 1)


if __name__ == "__main__":
    main()
