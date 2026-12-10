# GitHub Issue Fixer Agent

An AI agent that reads a bug report, investigates a local code repository with its own tools, finds the root cause, and **writes the fix**. The fix is then checked by running the project's own tests.

Built from scratch in Python on the Anthropic API, without an agent framework, and **evaluated on real, already-fixed bugs**: 8/10 tasks resolved on **SWE-bench Lite** (official harness), and 13/13 bugs fixed in the open-source [`humanize`](https://github.com/python-humanize/humanize) library.

It also runs as a **GitHub Action**: label a bug report `ai-fix`, and the agent comments with the root cause and opens a pull request with the fix.

## See it in action

Live demo: [issue-fixer-demo](https://github.com/angeliancoronaalejandre-bit/issue-fixer-demo), a small library with planted bugs. The agent fixed **3/3 planted bugs**, each merged after human review, in 22–31 seconds per run. One fix went beyond the report: asked to stop `truncate` returning text longer than `max_length`, it also handled limits smaller than 3, where a simple fix would still return text that is too long.

**1. A bug is reported and labeled `ai-fix`. The agent investigates and comments with the root cause and plan:**

![Agent comment on the issue](docs/demo-comment.png)

**2. It opens a pull request with the fix:**

![Pull request with the fix](docs/demo-pr.png)

**3. A maintainer reviews and merges it, and the issue closes automatically:**

![Issue closed by the pull request](docs/demo-merged.png)

## Use it in your repository

1. Add your Anthropic API key as a repository secret named `ANTHROPIC_API_KEY` (**Settings → Secrets and variables → Actions**).
2. Allow Actions to open pull requests: **Settings → Actions → General → Workflow permissions →** "Read and write permissions" and "Allow GitHub Actions to create and approve pull requests".
3. Add this file as `.github/workflows/issue-fixer.yml`:

```yaml
name: Issue Fixer Agent
on:
  issues:
    types: [labeled]
permissions:
  contents: write
  issues: write
  pull-requests: write
jobs:
  fix:
    if: github.event.label.name == 'ai-fix'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: angeliancoronaalejandre-bit/issue-fixer-agent@main
        with:
          anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}
```

4. Label any bug report `ai-fix`.

Optional inputs: `model` (default `claude-sonnet-5-5`), `open_pr` (`false` to only comment), `trigger_label` (default `ai-fix`).

**Safety:** the agent only runs when someone with triage access adds the label. Its tools are read-only and cannot leave the repository. Every fix arrives as a pull request for a human to review, never as a direct change to your main branch. You pay for your own API usage.

## Results

### SWE-bench Lite: 8/10 resolved, checked with the official harness

| Metric | Result |
|---|---|
| Tasks resolved (official SWE-bench harness, in Docker) | **8/10 (80%)** |
| Found a file the real fix changed | 10/10 |
| Patches that applied | 10/10 |
| Average tool calls per task | 5.0 |
| Average tokens per task | ~39,400 |

Model: `claude-sonnet-5-5`. The 10 tasks are a fixed-seed sample spread across 10 different projects in SWE-bench Lite (including scikit-learn and matplotlib), not the full 300-task benchmark. The harness setup was validated first: the real fix for `sympy__sympy-20590` was resolved. Unresolved: `psf__requests-1963` and `scikit-learn__scikit-learn-25570` (the patches applied, but the official tests failed). Official report: [`results/swebench_lite_official.json`](results/swebench_lite_official.json).

### Does the language of the bug report matter? English vs Spanish

Many developers report bugs in their own language. I translated the same 10 SWE-bench Lite bug reports into Spanish and ran the agent again, checked with the official harness. Code, names and error messages stayed in their original form, as a real Spanish-speaking user would write them, and I checked every translation by hand as a native speaker.

| Task | English | Spanish, run 1 | Spanish, run 2 |
|---|---|---|---|
| `astropy__astropy-14995` | ✅ | ✅ | ✅ |
| `django__django-13551` | ✅ | ✅ | ✅ |
| `matplotlib__matplotlib-24970` | ✅ | ✅ | ✅ |
| `mwaskom__seaborn-2848` | ✅ | ✅ | ✅ |
| `pallets__flask-5063` | ✅ | ❌ | ✅ |
| `psf__requests-1963` | ❌ | ❌ | ❌ |
| `pydata__xarray-4094` | ✅ | ✅ | ✅ |
| `pylint-dev__pylint-7080` | ✅ | ✅ | ✅ |
| `pytest-dev__pytest-5495` | ✅ | ✅ | ✅ |
| `scikit-learn__scikit-learn-25570` | ❌ | ❌ | ✅ |
| **Resolved** | **8/10** | **7/10** | **9/10** |

| Metric | English | Spanish, run 1 | Spanish, run 2 |
|---|---|---|---|
| Found a file the real fix changed | 10/10 | 10/10 | 10/10 |
| Patches that applied | 10/10 | 10/10 | 10/10 |
| Average tool calls per task | 5.0 | 6.0 | 5.0 |
| Average tokens per task | 39,403 | 46,176 | 39,210 |

**Run 1's one difference, investigated.** On `pallets__flask-5063` (show the domain of each route in `flask routes`), both versions found the right file and built the feature, with a different design. The Spanish version failed 4 of the project's tests with `NameError: name 'itemgetter' is not defined`: it used `itemgetter` but never imported it, so the command crashed every time it ran.

**Run 2.** After that, I added a static check (below) and ran the Spanish set again. It scored 9/10, solving both `flask-5063` and `scikit-learn-25570`, which had failed in every earlier run. But the static check **never fired** in run 2: the agent simply didn't make the same mistake. So the improvement came from run-to-run variation, not from the check.

**What I conclude:**
- **With 10 tasks, the language effect can't be measured.** The same Spanish setup scored 7/10 in one run and 9/10 in the next, and English (8/10) falls in between. Differences of 1–2 tasks are normal run-to-run variation.
- **The cost difference was also noise.** Run 1 used 17% more tokens in Spanish; run 2 used the same as English.
- **One run can mislead.** After run 1 it was tempting to conclude "Spanish is worse". Repeating the experiment showed that conclusion wasn't supported.
- To measure a real language effect, the next step is more tasks (50+) and several runs per language.

**The static check.** Run 1's crash led me to add a check that runs before the agent submits a fix: it flags syntax errors and names that are used but never defined or imported. If it finds a problem the edit introduced, the agent gets the error and corrects its fix. It's written with Python's built-in `ast` module, so it needs no extra dependency. It catches the `itemgetter` crash in tests, and on 10,499 working files from Python's standard library it flagged only 60 (0.6%), mostly old Python 2 names and names created at runtime. Pre-existing flags in a file are ignored, and if the agent is sure a flagged name exists, it can submit the same fix again. It can be turned off with `AGENT_STATIC_CHECK=0` to measure its effect.

**Limits:** 10 tasks, one English run and two Spanish runs. Translations were made with Claude and reviewed by hand. Raw results: [`results/swebench_lite_official.json`](results/swebench_lite_official.json) (English), [`results/swebench_lite_official_es.json`](results/swebench_lite_official_es.json) (Spanish, run 1), [`results/swebench_lite_official_es_check.json`](results/swebench_lite_official_es_check.json) (Spanish, run 2), [`translations/es.jsonl`](translations/es.jsonl).

### Fixing bugs in humanize: 13/13 fixed, verified by the project's tests

| Metric | Result |
|---|---|
| Bugs fixed (the real fix's tests pass) | **13/13 (100%)** |
| Patches that applied cleanly | **100%** |
| Average tool calls per bug | 3.1 |
| Average tokens per bug | ~14,200 |
| Average time per bug | 11.2 s |

Model: `claude-sonnet-5-5`. 2 of the 15 cases are skipped here because their real fix added no tests. Details: [`results/patch_sonnet.json`](results/patch_sonnet.json).

The test setup itself was validated first, the same way SWE-bench validates its tasks:

| Check | Result | What it proves |
|---|---|---|
| No patch applied (`--mode empty`) | 0/13 pass | The tests really catch each bug |
| Real fix from the commit (`--mode gold`) | 13/13 pass | The tests pass when a bug is truly fixed |

### Finding bugs: right file for 15/15

| Metric | Result |
|---|---|
| Found the file the real fix changed | **15/15 (100%)** |
| Valid structured JSON output | **100%** |
| Precision (listed files that were correct) | 90% |
| Average tool calls per issue | 3.5 |
| Average tokens per issue | ~13,400 |

Full per-case results are in [`eval_results.json`](eval_results.json).

### Model comparison

The same 15-case eval, run with a small and a mid-size model:

| Run | Model | Right file | Precision | Valid JSON | Avg tool calls | Avg tokens | Avg seconds |
|---|---|---|---|---|---|---|---|
| haiku (v1) | claude-haiku-5-5 | 13/15 (87%) | 83% | 87% | 3.1 | 29,793 | 14.1 |
| haiku (v2) | claude-haiku-5-5 | 15/15 (100%) | 90% | 100% | 2.7 | 15,808 | 10.3 |
| sonnet | claude-sonnet-5-5 | 15/15 (100%) | 90% | 100% | 3.1 | 10,521 | 10.5 |

**What I learned:**

- **The small model failed on quiet logic bugs.** In the v1 run, Haiku's two failures were both rounding bugs that give a wrong result without crashing (`naturaldelta` years, `intword` carry). With no error message to search for, it kept exploring until it ran out of its 10 steps and returned no plan.
- **The "cheap" model used more tokens.** Every extra step re-sends the whole conversation, so Haiku's failed cases made its average 3× more tokens than Sonnet's (29,793 vs 10,521). Its lower price per token does not automatically mean a lower cost per issue.
- **I added a safety net:** the agent now gets a warning one step before the limit, and on the last step it is *required* to submit its best plan (`tool_choice`), so it can never end with no answer.
- **The safety net did not cause the improvement in v2.** It never triggered (0 forced answers). Haiku simply did better on that run. LLM output varies between runs, so a single run is not enough to compare models: the same setup scored 87% and 100%.

## How it works

```mermaid
flowchart LR
    A[GitHub issue text] --> B[Claude]
    B -->|tool call| C{Tools}
    C --> D[list_files]
    C --> E[search_code]
    C --> F[read_file]
    D & E & F -->|result| B
    B -->|submit_fix_plan| G[Pydantic validation]
    G -->|valid| H[FixPlan JSON]
    G -->|invalid: error sent back| B
```

1. The agent receives an issue and three read-only tools.
2. In a loop, Claude decides which tool to call. The script runs it and sends back the result.
3. When Claude is confident, it calls `submit_fix_plan`. Its arguments are validated against a Pydantic schema. If validation fails, the error goes back to the model so it can correct itself.
4. The loop stops after a fix plan or a maximum of 10 steps (15 in patch mode). One step before the limit, the agent is warned, and on the last step it is forced to submit its best plan, so it always returns an answer.
5. **Patch mode** (`--patch`): the answer also contains `edits`, exact search-and-replace changes to the code. Before they are accepted, each edit is checked against the real file: `old_text` must appear exactly once. If an edit doesn't match, the error goes back to the model, which corrects it and tries again. A static check then looks for syntax errors and undefined names (like a missing import) that the edits introduce, and sends any it finds back to the model the same way.

### Tools

| Tool | What it does |
|---|---|
| `list_files(directory)` | Lists code files, skipping `.git`, `node_modules`, caches, etc. |
| `search_code(keyword)` | Case-insensitive search across the repo, returns `file:line: text` |
| `read_file(filepath, start_line)` | Returns up to 200 numbered lines, with a hint on how to continue |

The tools are read-only, cannot access paths outside the repository, and **return errors as text instead of crashing**. For example, a made-up path returns `"Error: File not found. Check list_files first."`, so the model can recover.

### Structured output

```python
class FixPlan(BaseModel):
    root_cause: str
    relevant_files: list[str]
    proposed_steps: list[str]
    confidence_score: int  # 0-100
```

Example of the output format:

```json
{
  "root_cause": "metric() calls math.log10(abs(value)), which raises 'math domain error' when value is 0.",
  "relevant_files": ["src/humanize/number.py"],
  "proposed_steps": [
    "In metric(), handle value == 0 before calling math.log10",
    "Set the exponent to 0 in that case",
    "Add a test for metric(0)"
  ],
  "confidence_score": 90
}
```

In patch mode, the answer also includes the fix:

```python
class Edit(BaseModel):
    file: str
    old_text: str   # copied exactly from the file, must appear once
    new_text: str

class FixPatch(FixPlan):
    edits: list[Edit]
```

## Evaluation

### Does the fix work? (`eval_patch.py`)

1. Check out `humanize` at the **commit just before the real fix**, so the bug exists.
2. The agent writes a fix, and its edits are applied (`patching.py` keeps Windows line endings intact).
3. Bring in the test files from the real fix commit. These tests check the bug: they fail on the buggy code and pass once it's fixed.
4. Run them with `pytest`. If they pass, the bug counts as **fixed**.
5. Reset the repo and move to the next case.

### Does it find the right file? (`eval.py`)

`eval.py` checks the agent against real bugs instead of hand-picked demos:

1. Each case in `test_cases.json` comes from a real fix commit in `humanize`.
2. For each case, the repo is checked out at the **commit just before the fix**, so the bug really exists in the code the agent sees.
3. The agent runs on the issue text, and its `relevant_files` are compared with the files the real fix changed.
4. The script reports hit rate, precision, schema validity, tool calls and tokens, and exits with an error code if the hit rate is below 85%.

The 15 cases cover four modules: `number.py` (9), `time.py` (3), `filesize.py` (2) and `i18n.py` (1). One case is deliberately tricky: the symptom appears in number functions, but the fix belongs in the translation module.

**Limitations:** the issue descriptions were written from the fix commits, not copied from the original GitHub issues. `humanize` is a small library with few source files, so file-finding is easier than in a large codebase. Each configuration was run only once or twice, and the Haiku runs show that results can vary between runs. `humanize` is public, so the model may have seen parts of its code or history during training. The bugs are small (often a few lines), so these results say more about simple, well-described bugs than about hard ones. The SWE-bench Lite result covers 10 of the 300 tasks in one run, so it is a sample, not a full benchmark score, and is not directly comparable to leaderboard results. SWE-bench is public, so models may have seen these issues or their fixes during training.

## Run it yourself

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...          # PowerShell: $env:ANTHROPIC_API_KEY="..."
git clone https://github.com/python-humanize/humanize

# Analyze one issue
python agent.py --repo ./humanize --issue "humanize.metric(0) raises ValueError: math domain error"

# Run the evaluation
python eval.py --repo ./humanize --limit 3   # quick check
python eval.py --repo ./humanize             # all 15 cases

# Compare models (PowerShell: $env:AGENT_MODEL="claude-haiku-5-5")
AGENT_MODEL=claude-haiku-5-5 python eval.py --repo ./humanize --out results/haiku.json
python compare.py results/haiku.json results/sonnet.json

# Write a fix for one issue (prints the edits, doesn't apply them)
python agent.py --repo ./humanize --patch --issue "humanize.metric(0) raises ValueError: math domain error"

# Patch eval: first validate the test setup (free, no API), then run the agent
python eval_patch.py --repo ./humanize --mode empty   # expect 0/13
python eval_patch.py --repo ./humanize --mode gold    # expect 13/13
python eval_patch.py --repo ./humanize --out results/patch_sonnet.json
```

On Windows, pause OneDrive while running the evals: it can lock files while Git switches versions.

### SWE-bench Lite

```bash
# 1. The agent writes fixes for 10 tasks (clones each project once)
python swebench_run.py --limit 10

# 2. Check them with the official harness (needs Docker; on Windows, run in WSL/Ubuntu)
pip install swebench
swebench eval lite --gold -i sympy__sympy-20590 --run-id validate-gold -j 1   # validate the setup
swebench eval lite -p swebench_out/predictions_claude-sonnet-5-5.jsonl --run-id sonnet-lite-10 -j 2
```

### Language benchmark (English vs Spanish)

```bash
python translate_issues.py --limit 10 --lang es --review   # translate; check translations/es_review.md by hand
python swebench_run.py --translations translations/es.jsonl
swebench eval lite -p swebench_out/predictions_claude-sonnet-5-5_es.jsonl --run-id sonnet-lite-10-es -j 2
python compare_lang.py --report-en <english report> --report-es <spanish report>
python show_task.py pallets__flask-5063                     # both fixes side by side
```

## Project structure

```
agent.py           # agent loop, FixPlan / FixPatch schemas, CLI
tools.py           # list_files, search_code, read_file + tool schemas
patching.py        # applies search-and-replace edits safely
checks.py          # static check: syntax errors and undefined names in edits
eval.py            # eval: does it find the right file?
eval_patch.py      # eval: does its fix pass the project's tests?
swebench_run.py    # runs the agent on SWE-bench Lite, saves predictions for the official harness
translate_issues.py # translates the bug reports for the language benchmark
compare_lang.py    # English vs Spanish results table
show_task.py       # one task's fixes in both languages, side by side
translations/      # the Spanish bug reports, checked by hand
action.yml         # makes the repo usable as a GitHub Action
action_main.py     # Action entry point: reads the issue, runs the agent, opens the PR, comments
examples/          # workflow file to copy into your repository
docs/              # demo screenshots
test_cases.json    # 15 real bugs: issue text, expected files, commits
eval_results.json  # first full evaluation results
compare.py         # turns several eval results into a comparison table
results/           # eval results per model and version
```

## Next steps

- Repeat the English run too, to measure its run-to-run variation
- Repeat the language benchmark on more tasks and several runs per language
- Run more SWE-bench Lite tasks (50–300) for a more reliable score
- Study the 2 unresolved SWE-bench tasks to see why the fixes fell short
- Run each model 3–5 times and report the average and spread, since single runs vary
- Compare models on patch mode too: can the small model fix bugs as well as find them?
