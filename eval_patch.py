"""Does the agent's fix actually work? Check it with the project's own tests.

For each test case (the same method SWE-bench uses):
  1. Check out humanize at the commit JUST BEFORE the real fix (the bug exists).
  2. The agent writes a fix as search-and-replace edits; apply them.
  3. Bring in the test files from the real fix commit. Those tests check the bug,
     so they FAIL on the buggy code and PASS once it's correctly fixed.
  4. Run them. If they pass, the bug is "resolved".
  5. Reset the repo and go to the next case.

Modes:
    --mode agent   the agent writes the fix (uses the API)
    --mode gold    apply the REAL fix from the commit: every case should pass
    --mode empty   apply nothing: every case should fail
    Run gold and empty first (free, no API) to prove the test setup is correct.

Usage:
    python eval_patch.py --repo ./humanize --mode gold
    python eval_patch.py --repo ./humanize --mode empty
    python eval_patch.py --repo ./humanize --limit 3
    python eval_patch.py --repo ./humanize --out results/patch_sonnet.json
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from patching import apply_edits

# Runs pytest on the repo's code without installing it. Older humanize versions read
# their version from installed package metadata, so give them a placeholder instead.
PYTEST_BOOTSTRAP = """
import importlib.metadata as m, sys
_real = m.version
def _version(name):
    try:
        return _real(name)
    except m.PackageNotFoundError:
        return "0.0.0"
m.version = _version
import pytest
sys.exit(pytest.main(sys.argv[1:]))
"""


def git(repo: str, *args: str, check: bool = True) -> str:
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout.strip()


def reset_repo(repo: str):
    # reset --hard undoes the agent's edits and removes the test files we checked out
    # (they were staged). Cleaning leftover untracked files is only a bonus: on Windows,
    # OneDrive or antivirus can lock folders, so a failed clean must not stop the eval.
    git(repo, "reset", "-q", "--hard")
    git(repo, "clean", "-q", "-f", "--", "tests", check=False)


def run_tests(repo: str, test_files: list[str]) -> tuple[bool, str]:
    # Newer humanize versions import a generated _version.py file; create it if missing.
    version_file = Path(repo, "src", "humanize", "_version.py")
    if not version_file.exists():
        version_file.write_text('__version__ = version = "0.0.0"\n', encoding="utf-8")

    env = {**os.environ, "PYTHONPATH": str(Path(repo, "src").resolve())}
    cmd = [sys.executable, "-c", PYTEST_BOOTSTRAP, "-q", "-p", "no:cacheprovider",
           "-o", "addopts=", "-o", "filterwarnings=", *test_files]
    try:
        out = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    lines = [l for l in (out.stdout + out.stderr).splitlines() if l.strip()]
    return out.returncode == 0, (lines[-1] if lines else "")[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--cases", default="test_cases.json")
    ap.add_argument("--mode", choices=["agent", "gold", "empty"], default="agent")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if args.mode == "agent":
        from agent import MODEL, analyze_issue  # only needs the API in agent mode
        label = MODEL
    else:
        label = args.mode

    cases = json.load(open(args.cases, encoding="utf-8"))[: args.limit]
    if git(args.repo, "status", "--porcelain", "--untracked-files=no"):
        sys.exit("The humanize repo has local changes. Run 'git -C <repo> reset --hard' first.")
    original_ref = git(args.repo, "rev-parse", "--abbrev-ref", "HEAD")

    rows = []
    try:
        for i, case in enumerate(cases, start=1):
            base, fix = case["base_commit"], case["fix_commit"]
            git(args.repo, "checkout", "-q", "-f", "--detach", base)
            reset_repo(args.repo)
            changed = git(args.repo, "diff", "--name-only", base, fix).splitlines()
            test_files = [f for f in changed if f.startswith("tests/")]
            src_files = [f for f in changed if f.startswith("src/")]

            row = {"id": case["id"], "resolved": False, "patch_applied": False,
                   "tests": test_files, "tool_calls": 0, "tokens": 0, "seconds": 0.0}
            if not test_files:
                row["status"] = "skipped (the real fix added no tests)"
                rows.append(row)
                print(f"[{i:>2}/{len(cases)}] SKIP  {case['id']:<28} no tests in the fix commit")
                continue

            start = time.time()
            if args.mode == "gold":
                git(args.repo, "checkout", fix, "--", *src_files)
                row["patch_applied"] = True
            elif args.mode == "agent":
                try:
                    result = analyze_issue(case["issue"], args.repo, verbose=False, mode="patch")
                except Exception as e:
                    result = {"plan": None, "error": f"{type(e).__name__}: {e}"}
                plan = result.get("plan") or {}
                edits = plan.get("edits", [])
                errors = apply_edits(args.repo, edits) if edits else ["no edits"]
                row.update({
                    "patch_applied": not errors,
                    "patch_errors": errors,
                    "edits": edits,
                    "files_edited": sorted({e["file"].replace("\\", "/") for e in edits}),
                    "tool_calls": result.get("tool_calls", 0),
                    "tokens": result.get("input_tokens", 0) + result.get("output_tokens", 0),
                    "patch_retries": result.get("patch_retries", 0),
                    "error": result.get("error"),
                })

            git(args.repo, "checkout", fix, "--", *test_files)   # the tests that check the bug
            if row["patch_applied"] or args.mode == "empty":
                passed, last_line = run_tests(args.repo, test_files)
            else:
                passed, last_line = False, "patch did not apply"
            row.update({"resolved": passed, "test_output": last_line,
                        "seconds": round(time.time() - start, 1), "status": "ran"})
            rows.append(row)
            mark = "PASS" if passed else "FAIL"
            print(f"[{i:>2}/{len(cases)}] {mark}  {case['id']:<28} {last_line}")
            reset_repo(args.repo)
    finally:
        reset_repo(args.repo)
        git(args.repo, "checkout", "-q", "-f", original_ref)

    ran = [r for r in rows if r["status"] == "ran"]
    n = len(ran) or 1
    resolved = sum(r["resolved"] for r in ran)
    summary = {
        "mode": args.mode, "model": label, "cases_run": len(ran),
        "skipped": len(rows) - len(ran),
        "resolved": resolved,
        "resolved_rate": round(resolved / n, 3),
        "patch_applied_rate": round(sum(r["patch_applied"] for r in ran) / n, 3),
        "avg_tool_calls": round(sum(r["tool_calls"] for r in ran) / n, 1),
        "avg_tokens": round(sum(r["tokens"] for r in ran) / n),
        "avg_seconds": round(sum(r["seconds"] for r in ran) / n, 1),
    }

    print(f"\n=== Patch eval ({label}) ===")
    print(f"Bugs fixed (tests pass): {resolved}/{len(ran)} ({summary['resolved_rate']:.0%})")
    print(f"Patches that applied:    {summary['patch_applied_rate']:.0%}")
    print(f"Skipped (no tests):      {summary['skipped']}")
    if args.mode == "agent":
        print(f"Avg tool calls:          {summary['avg_tool_calls']}")
        print(f"Avg tokens per issue:    {summary['avg_tokens']:,}")
    print(f"Avg seconds per issue:   {summary['avg_seconds']}")

    out = args.out or f"results/patch_{args.mode}.json"
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    json.dump({"summary": summary, "results": rows}, open(out, "w", encoding="utf-8"), indent=2)
    print(f"\nDetails saved to {out}")


if __name__ == "__main__":
    main()
