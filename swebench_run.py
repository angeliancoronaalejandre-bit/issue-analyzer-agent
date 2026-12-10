"""Run the agent on SWE-bench Lite tasks.

For each task:
  1. Clone the task's repository (once per repo) and check out the task's base commit.
  2. Run the agent in patch mode on the issue text.
  3. Light score: did the agent edit a file that the real fix changed?
  4. Apply the agent's edits, save `git diff` as the prediction, reset the repo.

Output:
  - predictions.jsonl: the format the official SWE-bench harness reads, so the
    fixes can then be checked with the real tests in Docker.
  - a results JSON with the light score and stats.

Usage:
    python swebench_run.py --limit 3                       # quick try
    python swebench_run.py --limit 10 --out-dir swebench_out
    python swebench_run.py --instances django__django-11099 sympy__sympy-20590
"""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

from patching import apply_edits

DATASET = "princeton-nlp/SWE-bench_Lite"


def git(repo: str, *args: str, check: bool = True) -> str:
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {out.stderr.strip()[:300]}")
    return out.stdout


def load_tasks(dataset_file: str | None) -> list[dict]:
    if dataset_file:  # a local .jsonl or .json copy of the dataset
        text = Path(dataset_file).read_text(encoding="utf-8")
        return json.loads(text) if text.lstrip().startswith("[") else [
            json.loads(line) for line in text.splitlines() if line.strip()]
    from datasets import load_dataset  # pip install datasets
    return list(load_dataset(DATASET, split="test"))


def pick_tasks(tasks: list[dict], instances: list[str] | None, limit: int, seed: int) -> list[dict]:
    if instances:
        wanted = set(instances)
        return [t for t in tasks if t["instance_id"] in wanted]
    # A fixed-seed sample spread across repositories, so every run uses the same tasks.
    rng = random.Random(seed)
    by_repo: dict[str, list[dict]] = {}
    for t in tasks:
        by_repo.setdefault(t["repo"], []).append(t)
    for lst in by_repo.values():
        rng.shuffle(lst)
    picked, repos = [], sorted(by_repo)
    while len(picked) < limit and any(by_repo.values()):
        for r in repos:
            if by_repo[r] and len(picked) < limit:
                picked.append(by_repo[r].pop())
    return picked


def norm(path: str) -> str:
    """'.\\django\\db\\x.py' -> 'django/db/x.py'"""
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def files_in_patch(patch: str) -> set[str]:
    return set(re.findall(r"^diff --git a/(\S+) b/", patch, flags=re.M))


def ensure_repo(repos_dir: Path, repo: str) -> str:
    """Clone github.com/<repo> once and reuse it for every task from that repo."""
    path = repos_dir / repo.replace("/", "__")
    if not (path / ".git").exists():
        print(f"    cloning {repo} (first time only, can take a few minutes)...")
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", f"https://github.com/{repo}", str(path)], check=True)
    return str(path)


def reset(repo_path: str):
    git(repo_path, "reset", "-q", "--hard")
    git(repo_path, "clean", "-q", "-fd", check=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=10, help="How many tasks to run")
    ap.add_argument("--instances", nargs="*", help="Specific instance_ids instead of a sample")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--dataset-file", help="Local copy of the dataset (.jsonl), instead of downloading")
    ap.add_argument("--repos-dir", default="swebench_repos")
    ap.add_argument("--out-dir", default="swebench_out")
    ap.add_argument("--translations", help="A .jsonl from translate_issues.py: runs the same tasks "
                                           "with the translated bug reports (e.g. translations/es.jsonl)")
    args = ap.parse_args()

    from agent import MODEL, analyze_issue

    lang = ""
    if args.translations:
        # Use exactly the tasks in the translation file, with the translated bug reports.
        lang = Path(args.translations).stem
        translated = {}
        with open(args.translations, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    translated[row["instance_id"]] = row["problem_statement"]
        tasks = pick_tasks(load_tasks(args.dataset_file), list(translated), 0, args.seed)
        tasks = [dict(t, problem_statement=translated[t["instance_id"]]) for t in tasks]
        print(f"Using {len(tasks)} bug reports translated to '{lang}'.")
    else:
        tasks = pick_tasks(load_tasks(args.dataset_file), args.instances, args.limit, args.seed)
    if not tasks:
        sys.exit("No tasks selected. Check --instances names.")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    model_tag = MODEL.replace("/", "_") + (f"_{lang}" if lang else "")
    preds_path = out_dir / f"predictions_{model_tag}.jsonl"
    results_path = out_dir / f"results_{model_tag}.json"

    rows = []
    with open(preds_path, "w", encoding="utf-8") as preds:
        for i, task in enumerate(tasks, start=1):
            iid = task["instance_id"]
            print(f"[{i:>2}/{len(tasks)}] {iid}")
            gold_files = files_in_patch(task["patch"])
            repo_path = ensure_repo(Path(args.repos_dir), task["repo"])
            reset(repo_path)
            git(repo_path, "checkout", "-q", "-f", task["base_commit"])

            start = time.time()
            try:
                result = analyze_issue(task["problem_statement"], repo_path, verbose=False, mode="patch")
            except Exception as e:
                result = {"plan": None, "error": f"{type(e).__name__}: {e}"}
            plan = result.get("plan") or {}
            edits = plan.get("edits", [])
            errors = apply_edits(repo_path, edits) if edits else ["no edits"]
            model_patch = git(repo_path, "diff") if not errors else ""
            reset(repo_path)

            edited = {norm(e["file"]) for e in edits}
            listed = {norm(f) for f in plan.get("relevant_files", [])}
            row = {
                "instance_id": iid, "repo": task["repo"],
                "gold_files": sorted(gold_files), "edited_files": sorted(edited),
                "file_hit": bool(gold_files & (edited | listed)),
                "edited_gold_file": bool(gold_files & edited),
                "patch_applied": not errors, "patch_errors": errors,
                "check_retries": result.get("check_retries", 0),
                "check_problems": result.get("check_problems", []),
                "tool_calls": result.get("tool_calls", 0),
                "tokens": result.get("input_tokens", 0) + result.get("output_tokens", 0),
                "seconds": round(time.time() - start, 1), "error": result.get("error"),
            }
            rows.append(row)
            preds.write(json.dumps({"instance_id": iid, "model_name_or_path": f"issue-agent__{model_tag}",
                                    "model_patch": model_patch}) + "\n")
            preds.flush()
            print(f"      file hit: {'yes' if row['file_hit'] else 'NO'} | patch applied: "
                  f"{'yes' if row['patch_applied'] else 'NO'} | {row['tool_calls']} tool calls | "
                  f"{row['tokens']:,} tokens"
                  + (f" | static check caught a problem {row['check_retries']}x" if row['check_retries'] else ""))

    n = len(rows)
    summary = {
        "model": MODEL, "dataset": DATASET, "tasks": n,
        "file_hit_rate": round(sum(r["file_hit"] for r in rows) / n, 3),
        "edited_gold_file_rate": round(sum(r["edited_gold_file"] for r in rows) / n, 3),
        "patch_applied_rate": round(sum(r["patch_applied"] for r in rows) / n, 3),
        "avg_tool_calls": round(sum(r["tool_calls"] for r in rows) / n, 1),
        "avg_tokens": round(sum(r["tokens"] for r in rows) / n),
        "avg_seconds": round(sum(r["seconds"] for r in rows) / n, 1),
    }
    json.dump({"summary": summary, "results": rows}, open(results_path, "w", encoding="utf-8"), indent=2)

    print(f"\n=== SWE-bench Lite, light score ({MODEL}) ===")
    print(f"Found a file the real fix changed: {sum(r['file_hit'] for r in rows)}/{n} ({summary['file_hit_rate']:.0%})")
    print(f"Edited a file the real fix changed: {summary['edited_gold_file_rate']:.0%}")
    print(f"Patches that applied:              {summary['patch_applied_rate']:.0%}")
    print(f"Avg tool calls / tokens / seconds: {summary['avg_tool_calls']} / {summary['avg_tokens']:,} / {summary['avg_seconds']}")
    print(f"\nPredictions for the official harness: {preds_path}")
    print(f"Light-score details: {results_path}")


if __name__ == "__main__":
    main()
