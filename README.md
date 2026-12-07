# GitHub Issue Analyzer Agent

An AI agent that reads a bug report, investigates a local code repository with its own tools, and returns a structured fix plan: the root cause, the files to change, and step-by-step instructions.

Built from scratch in Python on the Anthropic API, without an agent framework, and **evaluated on 15 real, already-fixed bugs** from the open-source [`humanize`](https://github.com/python-humanize/humanize) library.

## Results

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
4. The loop stops after a fix plan or a maximum of 10 steps. One step before the limit, the agent is warned, and on the last step it is forced to submit its best plan, so it always returns an answer.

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

## Evaluation

`eval.py` checks the agent against real bugs instead of hand-picked demos:

1. Each case in `test_cases.json` comes from a real fix commit in `humanize`.
2. For each case, the repo is checked out at the **commit just before the fix**, so the bug really exists in the code the agent sees.
3. The agent runs on the issue text, and its `relevant_files` are compared with the files the real fix changed.
4. The script reports hit rate, precision, schema validity, tool calls and tokens, and exits with an error code if the hit rate is below 85%.

The 15 cases cover four modules: `number.py` (9), `time.py` (3), `filesize.py` (2) and `i18n.py` (1). One case is deliberately tricky: the symptom appears in number functions, but the fix belongs in the translation module.

**Limitations:** the issue descriptions were written from the fix commits, not copied from the original GitHub issues. `humanize` is a small library with few source files, so file-finding is easier than in a large codebase. Each configuration was run only once or twice, and the Haiku runs show that results can vary between runs.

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
```

## Project structure

```
agent.py           # agent loop, FixPlan schema, CLI
tools.py           # list_files, search_code, read_file + tool schemas
eval.py            # evaluation script
test_cases.json    # 15 real bugs: issue text, expected files, commits
eval_results.json  # first full evaluation results
compare.py         # turns several eval results into a comparison table
results/           # eval results per model and version
```

## Next steps

- Evaluate on a larger repository where finding the right file is harder
- Run each model 3–5 times and report the average and spread, since single runs vary
- Have the agent write the patch and run the repo's tests to check the fix really works
- Check the quality of `proposed_steps`, not just the files, for example by comparing with the real diff
