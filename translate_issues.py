"""Translate SWE-bench Lite bug reports into another language, for the language benchmark.

Picks the same tasks as swebench_run.py (same --limit and --seed), translates each bug
report with Claude, and saves them for a human to check before running the agent.

Rules for the translation, so only the language changes:
  - Natural prose, the way a real developer would write a bug report in that language.
  - Code blocks, inline code, function/class/file names, error messages, tracebacks,
    commands and URLs stay exactly as they are.

Usage:
    python translate_issues.py --limit 10 --lang es            # -> translations/es.jsonl
    python translate_issues.py --limit 10 --lang es --review   # also writes a side-by-side file to check
"""

import argparse
import json
import os
from pathlib import Path

import anthropic

from swebench_run import load_tasks, pick_tasks

LANG_NAMES = {"es": "Spanish (neutral Latin American)", "pt": "Portuguese (Brazilian)", "fr": "French"}

PROMPT = """Translate this GitHub bug report into {language}, the way a real developer who writes in {language} would report it.

Rules:
- Translate only the human-written prose.
- Keep EXACTLY as they are: code blocks, inline `code`, function/class/variable/file names, error messages, tracebacks, terminal output, commands, URLs and version numbers.
- Keep the same structure (headings, lists, code blocks).
- Do not add, remove or explain anything.
- Output only the translated bug report.

Bug report:
<<<
{text}
>>>"""


def translate(client, model: str, text: str, language: str) -> str:
    response = client.messages.create(
        model=model, max_tokens=8000,
        messages=[{"role": "user", "content": PROMPT.format(language=language, text=text)}],
    )
    return "".join(b.text for b in response.content if b.type == "text").strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="es", help="Language code: es, pt, fr...")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--dataset-file")
    ap.add_argument("--model", default=os.environ.get("TRANSLATE_MODEL", "claude-sonnet-5-5"))
    ap.add_argument("--review", action="store_true", help="Also write a Markdown file to check the translations")
    args = ap.parse_args()

    language = LANG_NAMES.get(args.lang, args.lang)
    tasks = pick_tasks(load_tasks(args.dataset_file), None, args.limit, args.seed)
    client = anthropic.Anthropic()

    out = Path("translations") / f"{args.lang}.jsonl"
    out.parent.mkdir(exist_ok=True)
    review_lines = [f"# Check the {language} translations\n",
                    "For each task: is the Spanish natural? Is all code, names and errors unchanged?\n"]

    with open(out, "w", encoding="utf-8") as f:
        for i, task in enumerate(tasks, start=1):
            iid = task["instance_id"]
            print(f"[{i:>2}/{len(tasks)}] translating {iid}")
            translated = translate(client, args.model, task["problem_statement"], language)
            f.write(json.dumps({"instance_id": iid, "lang": args.lang,
                                "problem_statement": translated}, ensure_ascii=False) + "\n")
            review_lines += [f"\n---\n\n## {i}. {iid}\n", "### Original (English)\n",
                             task["problem_statement"], f"\n### Translation ({args.lang})\n", translated]

    print(f"\nSaved {len(tasks)} translations to {out}")
    if args.review:
        review = Path("translations") / f"{args.lang}_review.md"
        review.write_text("\n".join(review_lines), encoding="utf-8")
        print(f"Side-by-side file to check: {review}")


if __name__ == "__main__":
    main()
