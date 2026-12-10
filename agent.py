"""GitHub Issue Analyzer Agent.

Two modes:
    plan   (default) - find the bug and return a FixPlan: root cause, files, steps.
    patch            - also write the fix as exact search-and-replace edits.

Usage:
    export ANTHROPIC_API_KEY=...
    python agent.py --repo ./some_repo --issue "TypeError when calling parse() with None"
    python agent.py --repo ./some_repo --issue-file issue.txt --patch

How it works:
    1. Send the issue plus the tool definitions to the model.
    2. When the model asks for a tool, run the Python function and send back the result.
    3. Repeat until the model calls `submit_fix_plan` (the structured final answer).
       One step before the limit the model is warned, and on the last step it is
       forced to submit, so it never ends with no answer.
    4. In patch mode, the edits are checked against the real files before they are
       accepted. If one doesn't apply, the error goes back to the model to fix.
"""

import argparse
import json
import os
import sys

import anthropic
from pydantic import BaseModel, Field, ValidationError

from checks import new_problems
from patching import preview_edits
from tools import TOOL_SCHEMAS, RepoTools, run_tool

MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
MAX_STEPS = 10          # plan mode
MAX_STEPS_PATCH = 15    # patch mode needs a few more steps to write the fix
# Static check of edits before accepting them (set AGENT_STATIC_CHECK=0 to turn it off,
# e.g. to measure its effect).
STATIC_CHECK = os.environ.get("AGENT_STATIC_CHECK", "1") != "0"


def static_problems(changed: dict[str, tuple[str, str]]) -> list[str]:
    """New syntax errors or undefined names in the edited Python files."""
    if not STATIC_CHECK:
        return []
    problems = []
    for path, (before, after) in changed.items():
        if path.endswith(".py"):
            problems += new_problems(before, after, path)
    return problems


# ---------- Structured output ----------
class FixPlan(BaseModel):
    root_cause: str = Field(description="One or two sentences on why the bug happens.")
    relevant_files: list[str] = Field(description="Repo-relative paths that need to change.")
    proposed_steps: list[str] = Field(description="Ordered, concrete steps to fix the bug.")
    confidence_score: int = Field(ge=0, le=100, description="0-100: how sure you are.")


class Edit(BaseModel):
    file: str = Field(description="Repo-relative path of the file to change.")
    old_text: str = Field(description=(
        "Exact text to replace, copied from read_file WITHOUT the 'N: ' line-number "
        "prefixes, with the original indentation. Must appear exactly once in the file."))
    new_text: str = Field(description="Text that replaces old_text.")


class FixPatch(FixPlan):
    edits: list[Edit] = Field(description="The code changes that fix the bug. Do not edit tests.")


def submit_tool(schema: type[BaseModel]) -> dict:
    # The final answer is itself a tool call, so the result is always parseable JSON.
    return {
        "name": "submit_fix_plan",
        "description": "Submit your final answer. Call this exactly once, after investigating the code.",
        "input_schema": schema.model_json_schema(),
    }


SYSTEM_PROMPT = """You are a senior engineer triaging a GitHub issue in a local repository.
Investigate before you answer: use search_code to find the functions or error messages
named in the issue, then read_file to confirm what the code does. Only list files you
have actually seen in tool results. Do not guess paths.
When you are confident, call submit_fix_plan. Keep proposed_steps concrete
(which function, what change)."""

PATCH_PROMPT = SYSTEM_PROMPT + """

You must also FIX the bug: fill `edits` with search-and-replace changes to the source code.
- Read the exact code before editing it.
- old_text must be copied character for character from the file, without the 'N: '
  line-number prefixes that read_file adds, and must appear exactly once in the file.
- Keep each edit small: a few lines around the change.
- Make the smallest change that fixes the bug. Do not edit tests."""


def analyze_issue(issue: str, repo_path: str, verbose: bool = True, mode: str = "plan") -> dict:
    """Run the agent loop. Returns a dict with the plan (and edits in patch mode) plus stats."""
    patch_mode = mode == "patch"
    max_steps = MAX_STEPS_PATCH if patch_mode else MAX_STEPS
    schema = FixPatch if patch_mode else FixPlan

    client = anthropic.Anthropic()
    tools = RepoTools(repo_path)
    messages = [{"role": "user", "content": f"GitHub issue:\n\n{issue}"}]
    stats = {"tool_calls": 0, "input_tokens": 0, "output_tokens": 0, "steps": 0,
             "forced_final": False, "patch_retries": 0, "check_retries": 0}
    warned_edits = None  # last edits the static check warned about

    for step in range(1, max_steps + 1):
        stats["steps"] = step
        request = dict(
            model=MODEL,
            max_tokens=4096 if patch_mode else 2048,
            system=PATCH_PROMPT if patch_mode else SYSTEM_PROMPT,
            tools=TOOL_SCHEMAS + [submit_tool(schema)],
            messages=messages,
        )
        # Last step: no more exploring. Force the model to hand in its best answer
        # instead of ending with no answer at all.
        if step == max_steps:
            request["tool_choice"] = {"type": "tool", "name": "submit_fix_plan"}
            stats["forced_final"] = True
        response = client.messages.create(**request)
        stats["input_tokens"] += response.usage.input_tokens
        stats["output_tokens"] += response.usage.output_tokens
        messages.append({"role": "assistant", "content": response.content})

        tool_uses = [b for b in response.content if b.type == "tool_use"]

        # The model answered in plain text instead of calling a tool: nudge it.
        if not tool_uses:
            messages.append({"role": "user",
                             "content": "Please call submit_fix_plan with your final answer."})
            continue

        results = []
        for block in tool_uses:
            if block.name == "submit_fix_plan":
                try:
                    plan = schema.model_validate(block.input)
                except ValidationError as e:
                    # Send the schema error back so the model can fix its answer.
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "is_error": True, "content": f"Invalid answer: {e}"})
                    continue

                if patch_mode:
                    # 1. Check the edits really apply to the files (without writing anything).
                    edits = [e.model_dump() for e in plan.edits]
                    errors, changed = preview_edits(repo_path, edits)
                    if not plan.edits:
                        errors = ["edits is empty: you must include the code change."]
                    if errors and step < max_steps:
                        stats["patch_retries"] += 1
                        results.append({"type": "tool_result", "tool_use_id": block.id,
                                        "is_error": True,
                                        "content": "Your edits do not apply:\n" + "\n".join(errors)})
                        continue

                    # 2. Static check: did the edits introduce a syntax error or an undefined
                    #    name (e.g. a missing import)? Warn once; if the model submits the same
                    #    edits again, it is sure, so accept them.
                    problems = [] if errors else static_problems(changed)
                    if problems and step < max_steps and edits != warned_edits:
                        warned_edits = edits
                        stats["check_retries"] += 1
                        results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                                        "content": "A static check found problems your edits introduce:\n"
                                                   + "\n".join(problems)
                                                   + "\nFix them (for example, add the missing import) and "
                                                     "submit again. If you are sure a flagged name exists "
                                                     "at runtime, submit the same edits again unchanged."})
                        continue
                    return {"plan": plan.model_dump(), "valid": True, "patch_errors": errors,
                            "check_problems": problems, **stats}

                return {"plan": plan.model_dump(), "valid": True, **stats}

            stats["tool_calls"] += 1
            output = run_tool(tools, block.name, block.input)
            if verbose:
                print(f"[step {step}] {block.name}({json.dumps(block.input)}) -> {len(output)} chars",
                      file=sys.stderr)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})

        # Warn the model one step before the end, so it can wrap up on its own.
        if step == max_steps - 1:
            results.append({"type": "text",
                            "text": "Your next turn is the last one: call submit_fix_plan with your best answer."})
        messages.append({"role": "user", "content": results})

    return {"plan": None, "valid": False, "error": f"No answer after {max_steps} steps", **stats}


def main():
    ap = argparse.ArgumentParser(description="Analyze a GitHub issue against a local repo.")
    ap.add_argument("--repo", required=True, help="Path to the local repository")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--issue", help="Issue text")
    group.add_argument("--issue-file", help="File containing the issue text")
    ap.add_argument("--patch", action="store_true", help="Also write the fix as edits (not applied)")
    args = ap.parse_args()

    issue = args.issue or open(args.issue_file, encoding="utf-8").read()
    result = analyze_issue(issue, args.repo, mode="patch" if args.patch else "plan")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
