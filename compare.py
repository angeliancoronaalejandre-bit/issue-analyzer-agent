"""Compare eval results from different runs and print a Markdown table.

Usage:
    python compare.py results/haiku.json results/sonnet.json results/haiku_v2.json

The "Run" column is the file name, so name your files clearly (haiku_v2.json, etc.).
Paste the printed table into your README.
"""

import json
import sys
from pathlib import Path


def main():
    files = sys.argv[1:]
    if not files:
        sys.exit("Give one or more eval result files, e.g. python compare.py results/haiku.json results/sonnet.json")

    print("| Run | Model | Right file | Precision | Valid JSON | Avg tool calls | Avg tokens | Avg seconds |")
    print("|---|---|---|---|---|---|---|---|")
    for path in files:
        s = json.load(open(path, encoding="utf-8"))["summary"]
        hits = round(s["file_hit_rate"] * s["cases"])
        print(f"| {Path(path).stem} "
              f"| {s.get('model', '-')} "
              f"| {hits}/{s['cases']} ({s['file_hit_rate']:.0%}) "
              f"| {s['avg_precision']:.0%} "
              f"| {s['schema_valid_rate']:.0%} "
              f"| {s['avg_tool_calls']} "
              f"| {s['avg_tokens']:,} "
              f"| {s.get('avg_seconds', '-')} |")


if __name__ == "__main__":
    main()
