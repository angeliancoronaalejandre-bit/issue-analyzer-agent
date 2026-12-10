"""Compare one SWE-bench task across languages: the bug reports and the agent's fixes.

Usage:
    python show_task.py pallets__flask-5063
Writes compare_<task>/patch_en.diff, patch_es.diff and report_es.md, and prints a summary.
"""

import json
import sys
from pathlib import Path

MODEL_TAG = "claude-sonnet-5-5"


def find(path: Path, iid: str):
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if row.get("instance_id") == iid:
                return row
    return None


def main():
    if len(sys.argv) < 2:
        sys.exit("Usage: python show_task.py <instance_id>")
    iid = sys.argv[1]
    out = Path(f"compare_{iid}")
    out.mkdir(exist_ok=True)

    for lang, suffix in (("en", ""), ("es", "_es")):
        pred = find(Path(f"swebench_out/predictions_{MODEL_TAG}{suffix}.jsonl"), iid)
        results = Path(f"swebench_out/results_{MODEL_TAG}{suffix}.json")
        light = None
        if results.exists():
            light = next((r for r in json.loads(results.read_text(encoding="utf-8"))["results"]
                          if r["instance_id"] == iid), None)
        patch = (pred or {}).get("model_patch", "")
        (out / f"patch_{lang}.diff").write_text(patch, encoding="utf-8")
        print(f"=== {lang.upper()} ===")
        print(f"  prediction found: {'yes' if pred else 'NO'}")
        print(f"  patch length:     {len(patch.splitlines())} lines")
        if light:
            print(f"  files edited:     {light['edited_files']}")
            print(f"  gold files:       {light['gold_files']}")
            print(f"  tool calls:       {light['tool_calls']}, tokens: {light['tokens']:,}")
            if light.get("patch_errors"):
                print(f"  patch errors:     {light['patch_errors']}")

    tr = find(Path("translations/es.jsonl"), iid)
    if tr:
        (out / "report_es.md").write_text(tr["problem_statement"], encoding="utf-8")
    print(f"\nFiles to open in VS Code: {out}/patch_en.diff, {out}/patch_es.diff, {out}/report_es.md")


if __name__ == "__main__":
    main()
