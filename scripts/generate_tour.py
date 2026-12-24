"""Phase 4: generate the tour with Gemini from the saved summary, then check it.

Usage: .venv/bin/python -m scripts.generate_tour [--project ID]
Needs .cache/summary-<project>.json (run scripts.build_map first).
Writes .cache/tour-<project>.md and .cache/tour-<project>.report.json.
"""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from app.agent.tour import check_tour, generate_tour
from app.config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project")
    args = parser.parse_args()
    settings = Settings.from_env(target_project=args.project)
    project = settings.target_project

    summary = json.loads(Path(f".cache/summary-{project}.json").read_text())
    print(f"Asking {settings.model} for a tour of {project}...")
    result = generate_tour(summary, settings)
    check = check_tour(result.markdown, summary)

    Path(f".cache/tour-{project}.md").write_text(result.markdown + "\n")
    report = {"run": {k: v for k, v in asdict(result).items() if k != "markdown"}, "check": check.to_dict()}
    Path(f".cache/tour-{project}.report.json").write_text(json.dumps(report, indent=2))

    r = result
    print(f"Done in {r.seconds}s · prompt {r.prompt_version} · tokens in/out/thinking "
          f"{r.input_tokens}/{r.output_tokens}/{r.thinking_tokens} · finish {r.finish_reason}"
          f" · {len(r.markdown.split())} words")
    complete = r.finish_reason == "STOP"
    print(f"\nCheck: {'PASS' if check.passed and complete else 'FAIL'}"
          + ("" if complete else f"  (answer incomplete: finish_reason={r.finish_reason})"))
    print(f"  grounded names:   {len(check.grounded)}")
    print(f"  UNGROUNDED names: {check.ungrounded or 'none'}")
    print(f"  missing sections: {check.missing_sections or 'none'}")
    print(f"  top resources mentioned: {check.top_mentioned}  missing: {check.top_missing or 'none'}")
    print(f"  looks-unused mentioned:  {check.unused_mentioned}/{check.unused_total}")
    print(f"\nTour saved to .cache/tour-{project}.md")


if __name__ == "__main__":
    main()
