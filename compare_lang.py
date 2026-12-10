"""Compare SWE-bench results for the same tasks in two languages.

Inputs are the official harness reports (from `swebench eval`) and, optionally, the
light-score files from swebench_run.py (tokens, tool calls, file hits).

Usage:
    python compare_lang.py --report-en results/swebench_lite_official.json \
                           --report-es results/swebench_lite_official_es.json \
                           --light-en swebench_out/results_claude-sonnet-5-5.json \
                           --light-es swebench_out/results_claude-sonnet-5-5_es.json
Prints a Markdown table to paste into the README.
"""

import argparse
import json


def load(path):
    return json.load(open(path, encoding="utf-8")) if path else None


def light_rows(data):
    return {r["instance_id"]: r for r in data["results"]} if data else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report-en", required=True)
    ap.add_argument("--report-es", required=True)
    ap.add_argument("--light-en")
    ap.add_argument("--light-es")
    args = ap.parse_args()

    rep = {"en": load(args.report_en), "es": load(args.report_es)}
    light = {"en": light_rows(load(args.light_en)), "es": light_rows(load(args.light_es))}
    resolved = {k: set(v.get("resolved_ids", [])) for k, v in rep.items()}
    submitted = {k: set(v.get("submitted_ids", [])) or set(v.get("resolved_ids", [])) | set(v.get("unresolved_ids", []))
                 for k, v in rep.items()}
    tasks = sorted(submitted["en"] & submitted["es"])
    if not tasks:
        raise SystemExit("No tasks in common between the two reports.")

    def mark(ok):
        return "✅" if ok else "❌"

    print("| Task | English | Spanish |")
    print("|---|---|---|")
    for t in tasks:
        print(f"| `{t}` | {mark(t in resolved['en'])} | {mark(t in resolved['es'])} |")

    n = len(tasks)
    en, es = len(resolved["en"] & set(tasks)), len(resolved["es"] & set(tasks))
    print(f"\n**Resolved:** English {en}/{n} ({en / n:.0%}) · Spanish {es}/{n} ({es / n:.0%})")

    only_en = sorted((resolved["en"] - resolved["es"]) & set(tasks))
    only_es = sorted((resolved["es"] - resolved["en"]) & set(tasks))
    print(f"\nSolved only in English: {', '.join(only_en) or 'none'}")
    print(f"Solved only in Spanish: {', '.join(only_es) or 'none'}")

    if light["en"] and light["es"]:
        def avg(lang, key):
            vals = [light[lang][t][key] for t in tasks if t in light[lang]]
            return sum(vals) / len(vals) if vals else 0
        def hit(lang):
            vals = [light[lang][t]["file_hit"] for t in tasks if t in light[lang]]
            return sum(vals) / len(vals) if vals else 0
        print("\n| Metric | English | Spanish |")
        print("|---|---|---|")
        print(f"| Found a file the real fix changed | {hit('en'):.0%} | {hit('es'):.0%} |")
        print(f"| Avg tool calls | {avg('en', 'tool_calls'):.1f} | {avg('es', 'tool_calls'):.1f} |")
        print(f"| Avg tokens | {avg('en', 'tokens'):,.0f} | {avg('es', 'tokens'):,.0f} |")


if __name__ == "__main__":
    main()
