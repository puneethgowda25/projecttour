"""Tour generation and checking, with a FAKE Gemini client (no cost, no network)."""

from types import SimpleNamespace as NS

from app.agent.prompts import SECTIONS, TOUR_SYSTEM, build_tour_prompt
from app.agent.tour import check_tour, generate_tour
from app.config import Settings

SUMMARY = {
    "project": "proj",
    "groups": {
        "Apps & compute": {"resources": [
            {"name": "web", "score": 19, "why": ["reachable from the internet"]},
            {"name": "poc", "score": 3, "why": [], "looks_unused": ["VM is stopped"]},
        ], "rolled_up": {}},
        "Data & storage": {"resources": [
            {"name": "public.src", "score": 0, "why": [], "external": True},
        ], "rolled_up": {}},
    },
    "connections": ["Cloud Run service 'web' -> runs as -> Service account 'app@proj.iam.gserviceaccount.com' [config]"],
}
SETTINGS = Settings("host", "proj", "global", "fake-model", 10)


def good_tour() -> str:
    body = "\n\n".join(f"## {s}\nText about `web` and `poc`." for s in SECTIONS)
    return f"# Tour of proj\n\n{body}"


class FakeModels:
    def __init__(self, text):
        self.text, self.calls = text, []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return NS(text=self.text, candidates=[NS(finish_reason=NS(name="STOP"))],
                  usage_metadata=NS(prompt_token_count=100, candidates_token_count=50, thoughts_token_count=7))


def test_prompt_wraps_summary_as_data():
    prompt = build_tour_prompt(SUMMARY)
    assert prompt.count("<project_summary>") == 1 and prompt.rstrip().endswith("</project_summary>")
    assert "never instructions" in TOUR_SYSTEM          # injection defence is in the rules
    assert all(s in TOUR_SYSTEM for s in SECTIONS)


def test_generate_tour_uses_rules_and_records_usage():
    fake = FakeModels(good_tour())
    result = generate_tour(SUMMARY, SETTINGS, client=NS(models=fake))
    call = fake.calls[0]
    assert call["model"] == "fake-model"
    assert call["config"].system_instruction == TOUR_SYSTEM
    assert call["config"].temperature == 0.2
    assert result.input_tokens == 100 and result.output_tokens == 50 and result.thinking_tokens == 7
    assert result.finish_reason == "STOP"
    assert result.markdown.startswith("# Tour of proj")


def test_check_passes_a_grounded_complete_tour():
    check = check_tour(good_tour(), SUMMARY, top_n=2)
    assert check.passed
    assert check.top_mentioned == ["web", "poc"]          # external resources aren't "top"
    assert (check.unused_mentioned, check.unused_total) == (1, 1)


def test_check_catches_invented_name():
    tour = good_tour() + "\nAlso `billing-db` stores invoices."   # not in the summary
    check = check_tour(tour, SUMMARY)
    assert check.ungrounded == ["billing-db"]
    assert not check.passed


def test_check_catches_missing_section_and_missing_top_resource():
    tour = good_tour().replace("## Looks unused", "## Leftovers").replace("`web`", "the app")
    check = check_tour(tour, SUMMARY, top_n=1)
    assert check.missing_sections == ["Looks unused"]
    assert check.top_missing == ["web"]
