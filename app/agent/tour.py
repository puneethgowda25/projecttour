"""Generate the tour with Gemini, then CHECK it automatically.

generate_tour() calls the model once and records model, prompt version, tokens and time.
check_tour() is an evaluation ("eval"): it never trusts the model, it verifies:
  - grounding:  every `backticked` name must appear in the summary (catches invented names)
  - coverage:   the top-scored resources and the "looks unused" ones are mentioned
  - structure:  every required section heading is present
"""

import json
import re
import time
from dataclasses import asdict, dataclass, field

from google.genai import types

from app.agent.prompts import PROMPT_VERSION, SECTIONS, TOUR_SYSTEM, build_tour_prompt
from app.config import Settings

# Thinking + answer share this budget. 8192 cut the first tour off mid-sentence.
MAX_OUTPUT_TOKENS = 32768


@dataclass
class TourResult:
    project: str
    markdown: str
    model: str
    prompt_version: str
    input_tokens: int | None
    output_tokens: int | None
    thinking_tokens: int | None    # Gemini 3.x "thinks" first; these count toward max_output_tokens
    finish_reason: str             # STOP = finished; MAX_TOKENS = cut off
    seconds: float


@dataclass
class TourCheck:
    grounded: list[str] = field(default_factory=list)      # backticked names found in summary
    ungrounded: list[str] = field(default_factory=list)    # backticked names NOT in summary
    missing_sections: list[str] = field(default_factory=list)
    top_mentioned: list[str] = field(default_factory=list)
    top_missing: list[str] = field(default_factory=list)
    unused_mentioned: int = 0
    unused_total: int = 0

    @property
    def passed(self) -> bool:
        return not self.ungrounded and not self.missing_sections and not self.top_missing

    def to_dict(self) -> dict:
        return {**asdict(self), "passed": self.passed}


def generate_tour(summary: dict, settings: Settings, client=None) -> TourResult:
    """client is injectable so tests can pass a fake model (no cost, no network)."""
    if client is None:
        from app.agent.gemini import make_client
        client = make_client(settings)

    start = time.monotonic()
    response = client.models.generate_content(
        model=settings.model,
        contents=build_tour_prompt(summary),
        config=types.GenerateContentConfig(
            system_instruction=TOUR_SYSTEM,
            temperature=0.2,           # accuracy over creativity
            max_output_tokens=MAX_OUTPUT_TOKENS,
        ),
    )
    usage = getattr(response, "usage_metadata", None)
    candidates = getattr(response, "candidates", None) or []
    finish = getattr(candidates[0], "finish_reason", None) if candidates else None
    return TourResult(
        project=summary["project"],
        markdown=(response.text or "").strip(),
        model=settings.model,
        prompt_version=PROMPT_VERSION,
        input_tokens=getattr(usage, "prompt_token_count", None),
        output_tokens=getattr(usage, "candidates_token_count", None),
        thinking_tokens=getattr(usage, "thoughts_token_count", None),
        finish_reason=getattr(finish, "name", str(finish)),
        seconds=round(time.monotonic() - start, 1),
    )


def check_tour(markdown: str, summary: dict, top_n: int = 5) -> TourCheck:
    """Pure function: verify a tour against the summary it was written from."""
    check = TourCheck()
    haystack = json.dumps(summary, default=str)

    for name in dict.fromkeys(re.findall(r"`([^`\n]+)`", markdown)):   # unique, in order
        (check.grounded if name in haystack else check.ungrounded).append(name)

    headings = {h.strip().lower() for h in re.findall(r"^##\s+(.+)$", markdown, re.MULTILINE)}
    check.missing_sections = [s for s in SECTIONS if s.lower() not in headings]

    resources = [r for g in summary["groups"].values() for r in g["resources"] if not r.get("external")]
    for r in sorted(resources, key=lambda r: -r["score"])[:top_n]:
        (check.top_mentioned if r["name"] in markdown else check.top_missing).append(r["name"])

    unused = [r["name"] for r in resources if r.get("looks_unused")]
    check.unused_total = len(unused)
    check.unused_mentioned = sum(1 for name in unused if name in markdown)
    return check
