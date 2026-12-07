"""GitHub Issue Analyzer Agent, Milestone 1 (plus a head start on Milestone 2).

Usage:
    export ANTHROPIC_API_KEY=...
    python agent.py --repo ./some_repo --issue "TypeError when calling parse() with None"
    python agent.py --repo ./some_repo --issue-file issue.txt

How it works:
    1. Send the issue plus the tool definitions to the model.
    2. When the model asks for a tool, run the Python function and send back the result.
    3. Repeat until the model calls `submit_fix_plan`, which is the structured final
       answer, or until MAX_STEPS is reached.
"""

import argparse
import json
import os
import sys

import anthropic
from pydantic import BaseModel, Field, ValidationError

from tools import TOOL_SCHEMAS, RepoTools, run_tool

MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
MAX_STEPS = 10


# ---------- Structured output (Milestone 2) ----------
class FixPlan(BaseModel):
    root_cause: str = Field(description="One or two sentences on why the bug happens.")
    relevant_files: list[str] = Field(description="Repo-relative paths that need to change.")
    proposed_steps: list[str] = Field(description="Ordered, concrete steps to fix the bug.")
    confidence_score: int = Field(ge=0, le=100, description="0-100: how sure you are.")


# The final answer is itself a tool call. The model's arguments must match
# FixPlan's schema, so the result is always parseable JSON.
SUBMIT_TOOL = {
    "name": "submit_fix_plan",
    "description": "Submit your final fix plan. Call this exactly once, after investigating the code.",
    "input_schema": FixPlan.model_json_schema(),
}

SYSTEM_PROMPT = """You are a senior engineer triaging a GitHub issue in a local repository.
Investigate before you answer: use search_code to find the functions or error messages
named in the issue, then read_file to confirm what the code does. Only list files you
have actually seen in tool results. Do not guess paths.
When you are confident, call submit_fix_plan. Keep proposed_steps concrete
(which function, what change)."""


def analyze_issue(issue: str, repo_path: str, verbose: bool = True) -> dict:
    """Run the agent loop. Returns a dict with the plan plus stats for evals later."""
    client = anthropic.Anthropic()
    tools = RepoTools(repo_path)
    messages = [{"role": "user", "content": f"GitHub issue:\n\n{issue}"}]
    stats = {"tool_calls": 0, "input_tokens": 0, "output_tokens": 0, "steps": 0,
             "forced_final": False}

    for step in range(1, MAX_STEPS + 1):
        stats["steps"] = step
        request = dict(
            model=MODEL,
            max_tokens=2048,
            system=SYSTEM_PROMPT,
            tools=TOOL_SCHEMAS + [SUBMIT_TOOL],
            messages=messages,
        )
        # Last step: no more exploring. Force the model to hand in its best plan
        # instead of ending with no answer at all.
        if step == MAX_STEPS:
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
                    plan = FixPlan.model_validate(block.input)
                    return {"plan": plan.model_dump(), "valid": True, **stats}
                except ValidationError as e:
                    # Send the schema error back so the model can fix its answer.
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "is_error": True, "content": f"Invalid plan: {e}"})
                    continue

            stats["tool_calls"] += 1
            output = run_tool(tools, block.name, block.input)
            if verbose:
                print(f"[step {step}] {block.name}({json.dumps(block.input)}) -> {len(output)} chars",
                      file=sys.stderr)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})

        # Warn the model one step before the end, so it can wrap up on its own.
        if step == MAX_STEPS - 1:
            results.append({"type": "text",
                            "text": "Your next turn is the last one: call submit_fix_plan with your best answer."})
        messages.append({"role": "user", "content": results})

    return {"plan": None, "valid": False, "error": f"No plan after {MAX_STEPS} steps", **stats}


def main():
    ap = argparse.ArgumentParser(description="Analyze a GitHub issue against a local repo.")
    ap.add_argument("--repo", required=True, help="Path to the local repository")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--issue", help="Issue text")
    group.add_argument("--issue-file", help="File containing the issue text")
    args = ap.parse_args()

    issue = args.issue or open(args.issue_file, encoding="utf-8").read()
    result = analyze_issue(issue, args.repo)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
