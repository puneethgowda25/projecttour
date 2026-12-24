"""Run the chat eval set: fixed questions with an answer key, each in a fresh session.

Checks per question:
  must_include  every listed text appears in the answer (case-insensitive)
  any_of        at least one text from each group appears
  grounded      every `backticked` name exists in what the tools can return (map + snapshot);
                code blocks and CLI tool names are advice, not claims, so they're skipped
  complete      finish_reason STOP and the step limit was not hit
Usage: .venv/bin/python -m scripts.eval_chat [--project ID] [--only ID]
"""

import argparse
import json
import re
from pathlib import Path

from app.agent.chat import ChatSession
from app.agent.loader import load_tools
from app.config import Settings


# Command-line tool names the agent may mention when advising the user; not resource names.
CLI_WORDS = {"gcloud", "bq", "gsutil", "kubectl", "terraform"}


def is_grounded(name: str, known: str) -> bool:
    """A backticked snippet is grounded if it (or each half of a `key: value`, or the part before
    a trailing '...') appears in the data. Checks facts, not formatting."""
    name = name.strip()
    if name in known or name in CLI_WORDS:
        return True
    if name.endswith("..."):
        return name.rstrip("./") in known
    if ": " in name:
        key, value = name.split(": ", 1)
        return key in known and value.strip("\"'") in known
    return False


def check(answer, case: dict, known: str) -> list[str]:
    text = answer.text.lower()
    problems = [f"missing '{m}'" for m in case.get("must_include", []) if m.lower() not in text]
    problems += [f"none of {g}" for g in case.get("any_of", []) if not any(x.lower() in text for x in g)]
    prose = re.sub(r"```.*?```", "", answer.text, flags=re.DOTALL)    # code blocks are advice, not claims
    names = dict.fromkeys(re.findall(r"`([^`\n]+)`", prose))
    problems += [f"ungrounded `{n}`" for n in names if not is_grounded(n, known)]
    if answer.finish_reason != "STOP" or answer.hit_step_limit:
        problems.append(f"incomplete (finish={answer.finish_reason}, step_limit={answer.hit_step_limit})")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project")
    parser.add_argument("--only")
    args = parser.parse_args()
    settings = Settings.from_env(target_project=args.project)
    project = settings.target_project
    cases = json.loads(Path(f"evals/chat_{project}.json").read_text())
    tools = load_tools(project)
    # Grounding = anything the tools can return: the map AND the (redacted) snapshot configs.
    snapshot_text = Path(f".cache/snapshot-{project}.json").read_text()
    known = json.dumps(tools.map.to_dict(), default=str) + snapshot_text

    passed, total_in, results = 0, 0, []
    for case in cases:
        if args.only and case["id"] != args.only:
            continue
        answer = ChatSession(tools, settings).ask(case["question"])   # fresh session per case
        problems = check(answer, case, known)
        passed += not problems
        total_in += answer.input_tokens
        tools_used = " -> ".join(s.tool for s in answer.steps) or "(none)"
        print(f"{'PASS' if not problems else 'FAIL'}  {case['id']:<26} {len(answer.steps)} tools, "
              f"{answer.seconds:>5}s  [{tools_used}]")
        for p in problems:
            print(f"        - {p}")
        results.append({"id": case["id"], "problems": problems, "answer": answer.text,
                        "steps": [vars(s) for s in answer.steps], "input_tokens": answer.input_tokens})

    print(f"\n{passed}/{len(results)} passed · {total_in:,} input tokens total")
    out = Path(f".cache/eval-chat-{project}.json")
    out.write_text(json.dumps(results, indent=2, default=str))
    print(f"Answers saved to {out}")


if __name__ == "__main__":
    main()
