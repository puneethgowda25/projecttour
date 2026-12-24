"""Phase 5: chat with the ProjectTour agent in the terminal, showing every tool step.

Usage:
  .venv/bin/python -m scripts.chat                                  # interactive (Ctrl+D to quit)
  .venv/bin/python -m scripts.chat --ask "What feeds daily_sales?"  # one question
  .venv/bin/python -m scripts.chat --ask "Tell me about poc" --ask "Who can access it?"  # follow-up
"""

import argparse

from app.agent.chat import ChatSession
from app.agent.loader import load_tools
from app.config import Settings


def show(answer) -> None:
    for i, s in enumerate(answer.steps, 1):
        args = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in s.args.items())
        print(f"  [{i}] {s.tool}({args}) -> {s.result_chars} chars" + (f"  ERROR: {s.error}" if s.error else ""))
    print(f"  ({answer.model_calls} model calls, {answer.input_tokens:,} in / {answer.output_tokens:,} out tokens, "
          f"{answer.seconds}s, finish {answer.finish_reason}{', STEP LIMIT' if answer.hit_step_limit else ''})\n")
    print(answer.text, "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project")
    parser.add_argument("--ask", action="append", help="question (repeat for follow-ups)")
    args = parser.parse_args()
    settings = Settings.from_env(target_project=args.project)
    chat = ChatSession(load_tools(settings.target_project), settings)
    print(f"ProjectTour chat: {settings.target_project} ({settings.model})\n")

    if args.ask:
        for q in args.ask:
            print(f"> {q}")
            show(chat.ask(q))
        return
    while True:
        try:
            q = input("> ").strip()
        except EOFError:
            break
        if q:
            show(chat.ask(q))


if __name__ == "__main__":
    main()
