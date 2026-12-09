"""Entry point for the Issue Fixer GitHub Action.

Runs when an issue gets the trigger label (default: "ai-fix"):
  1. Reads the issue from the GitHub event.
  2. Runs the agent in patch mode on the checked-out repository.
  3. If the fix applies: pushes a branch and opens a pull request ("Fixes #N").
  4. Comments on the issue with the root cause, plan, and patch.

Environment (set by action.yml):
  ANTHROPIC_API_KEY, GITHUB_TOKEN, AGENT_MODEL, OPEN_PR, TRIGGER_LABEL
  GITHUB_EVENT_PATH, GITHUB_REPOSITORY, GITHUB_WORKSPACE (set by GitHub)
  DRY_RUN=1  -> print the GitHub API calls and skip git push (for local testing)
"""

import json
import os
import subprocess
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from agent import MODEL, analyze_issue  # noqa: E402
from patching import apply_edits  # noqa: E402

DRY_RUN = os.environ.get("DRY_RUN") == "1"
MAX_ISSUE_CHARS = 20_000  # keep very long issues from blowing up the token budget


def gh_api(method: str, path: str, data: dict | None = None) -> dict:
    if DRY_RUN:
        print(f"[dry run] {method} {path}\n{json.dumps(data, indent=2)[:3000]}\n")
        return {"number": 0, "html_url": "https://example.com/dry-run"}
    url = os.environ.get("GITHUB_API_URL", "https://api.github.com") + path
    req = urllib.request.Request(
        url, method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "issue-fixer-agent",
        },
    )
    with urllib.request.urlopen(req) as resp:
        body = resp.read()
    return json.loads(body) if body else {}


def git(*args: str, check: bool = True) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def open_pull_request(repo: str, number: int, title: str, plan: dict, base: str | None) -> str | None:
    """Commit the applied edits on a new branch, push it, and open a PR. Returns its URL."""
    branch = f"ai-fix/issue-{number}"
    base = base or git("rev-parse", "--abbrev-ref", "HEAD").strip()
    git("config", "user.name", "issue-fixer-agent[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("checkout", "-b", branch)
    git("add", "-A")
    git("commit", "-m", f"Fix #{number}: {title[:60]}")
    if DRY_RUN:
        print(f"[dry run] git push origin {branch}")
    else:
        git("push", "--force", "origin", branch)
    body = (f"Fixes #{number}\n\n**Root cause:** {plan['root_cause']}\n\n"
            + "\n".join(f"{i}. {s}" for i, s in enumerate(plan["proposed_steps"], 1))
            + "\n\n_Opened automatically by [Issue Fixer Agent](https://github.com/angeliancoronaalejandre-bit/issue-fixer-agent). "
              "Please review and test before merging._")
    pr = gh_api("POST", f"/repos/{repo}/pulls",
                {"title": f"Fix #{number}: {title[:80]}", "head": branch, "base": base, "body": body})
    return pr.get("html_url")


def build_comment(plan: dict | None, diff: str, pr_url: str | None, patch_errors: list[str]) -> str:
    if not plan:
        return ("### 🤖 Issue Fixer Agent\n\nI investigated this issue but couldn't produce a fix plan. "
                "A human will need to take a look.")
    lines = [
        "### 🤖 Issue Fixer Agent",
        "",
        f"**Root cause:** {plan['root_cause']}",
        "",
        "**Relevant files:** " + ", ".join(f"`{f}`" for f in plan["relevant_files"]),
        "",
        "**Proposed steps:**",
        *[f"{i}. {s}" for i, s in enumerate(plan["proposed_steps"], 1)],
        "",
        f"**Confidence:** {plan['confidence_score']}/100",
    ]
    if pr_url:
        lines += ["", f"**Pull request with the fix:** {pr_url}"]
    elif patch_errors:
        lines += ["", "_I wrote a fix, but it didn't apply cleanly, so no pull request was opened._"]
    if diff:
        lines += ["", "<details><summary>Proposed patch</summary>", "", "```diff", diff.strip(), "```", "", "</details>"]
    lines += ["", "_Automated suggestion. Please review it before merging._"]
    return "\n".join(lines)


def main():
    # A key pasted with a trailing newline, spaces or quotes makes every API call fail
    # with "LocalProtocolError". Clean it before the client reads it.
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip().strip('"').strip("'").strip()
    if not key:
        sys.exit("ANTHROPIC_API_KEY is empty: add it as a repository secret.")
    os.environ["ANTHROPIC_API_KEY"] = key

    event = json.load(open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8"))
    issue = event.get("issue") or {}
    if not issue or "pull_request" in issue:
        print("Not an issue event; nothing to do.")
        return

    trigger = os.environ.get("TRIGGER_LABEL", "ai-fix")
    if event.get("action") == "labeled" and (event.get("label") or {}).get("name") != trigger:
        print(f"Label is not '{trigger}'; nothing to do.")
        return

    repo = os.environ["GITHUB_REPOSITORY"]
    number, title = issue["number"], issue.get("title", "")
    text = f"{title}\n\n{issue.get('body') or ''}"[:MAX_ISSUE_CHARS]
    workspace = os.environ.get("GITHUB_WORKSPACE", ".")
    os.chdir(workspace)

    print(f"Analyzing issue #{number} with {MODEL}...")
    result = analyze_issue(text, workspace, verbose=True, mode="patch")
    plan = result.get("plan")

    diff, pr_url, errors = "", None, []
    if plan and plan.get("edits"):
        errors = apply_edits(workspace, plan["edits"])
        if not errors:
            diff = git("diff")
            if os.environ.get("OPEN_PR", "true").lower() == "true":
                try:
                    default_branch = (event.get("repository") or {}).get("default_branch")
                    pr_url = open_pull_request(repo, number, title, plan, default_branch)
                except Exception as e:  # still post the comment if the PR fails
                    print(f"Could not open a pull request: {e}")

    gh_api("POST", f"/repos/{repo}/issues/{number}/comments",
           {"body": build_comment(plan, diff, pr_url, errors)})
    print(f"Done. tool calls={result.get('tool_calls')}, "
          f"tokens={result.get('input_tokens', 0) + result.get('output_tokens', 0)}")


if __name__ == "__main__":
    main()
