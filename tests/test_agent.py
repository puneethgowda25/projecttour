"""Agent tools and the agent loop, with a SCRIPTED fake Gemini (no cost, no network)."""

from types import SimpleNamespace as NS

from google.genai import types

from app.agent.chat import MAX_STEPS, ChatSession
from app.agent.tools import DECLARATIONS, TOOL_NAMES, ProjectTools
from app.config import Settings
from tests.test_projectmap import PM, SA, snapshot

TOOLS = ProjectTools(PM, snapshot())
SETTINGS = Settings("host", "proj", "global", "fake-model", 10)
WEB = next(i for i, n in PM.nodes.items() if n.name == "web")


# ---- tools ---------------------------------------------------------------------------------

def test_declarations_match_methods():
    assert TOOL_NAMES == {"find_resources", "get_resource", "get_connections", "who_can_access",
                          "list_resources", "list_identities"}
    assert all(callable(getattr(TOOLS, d["name"])) for d in DECLARATIONS)


def test_find_resources_exact_name_first():
    hits = TOOLS.find_resources("web")["matches"]
    assert hits[0]["name"] == "web" and hits[0]["id"] == WEB


def test_get_resource_includes_redacted_config_and_unknown_id_is_helpful_error():
    r = TOOLS.get_resource(WEB)
    assert r["type"] == "Cloud Run service" and "serviceAccountName" in r["config (secret values redacted)"]
    assert "find_resources" in TOOLS.get_resource("nope")["error"]


def test_get_connections_keeps_evidence_and_rolls_up_details():
    c = TOOLS.get_connections(WEB)
    kinds = {(x["kind"], x["evidence"], x["other"]["name"]) for x in c["connections"]}
    assert ("runs as", "config", SA) in kinds
    assert ("routes to", "config", "shop.example.com") in kinds
    assert any("Cloud Run revision" in k for k in c["rolled_up"])   # revision counted, not listed


def test_who_can_access_says_allowed_not_used():
    bucket = next(i for i, n in PM.nodes.items() if n.name == "assets-bucket")
    a = TOOLS.who_can_access(bucket)
    assert a["service_accounts_on_this_resource"][0]["roles"] == "roles/storage.objectViewer"
    assert "ALLOWED" in a["note"]


def test_run_turns_bad_calls_into_readable_errors():
    assert "Unknown tool" in TOOLS.run("delete_everything", {})["error"]
    assert "Bad arguments" in TOOLS.run("get_resource", {"wrong": 1})["error"]


# ---- agent loop ----------------------------------------------------------------------------

def reply(text=None, calls=()):
    """A fake Gemini response: either function calls or final text."""
    content = types.Content(role="model", parts=[types.Part.from_text(text=text or "(calling tools)")])
    return NS(text=text, function_calls=[NS(name=n, args=a) for n, a in calls],
              candidates=[NS(content=content, finish_reason=NS(name="STOP"))],
              usage_metadata=NS(prompt_token_count=10, candidates_token_count=5, thoughts_token_count=1))


class ScriptedModels:
    def __init__(self, replies):
        self.replies, self.configs = list(replies), []

    def generate_content(self, model, contents, config):
        self.configs.append(config)
        return self.replies.pop(0)


def session(replies):
    models = ScriptedModels(replies)
    return ChatSession(TOOLS, SETTINGS, client=NS(models=models)), models


def test_loop_calls_tools_then_answers():
    chat, models = session([
        reply(calls=[("find_resources", {"query": "web"})]),
        reply(calls=[("get_connections", {"resource_id": WEB})]),
        reply(text="`web` runs as the app service account."),
    ])
    answer = chat.ask("What does web talk to?")
    assert answer.text.startswith("`web` runs as")
    assert [s.tool for s in answer.steps] == ["find_resources", "get_connections"]
    assert answer.model_calls == 3 and answer.input_tokens == 30 and not answer.hit_step_limit
    assert models.configs[0].automatic_function_calling.disable is True   # we run the loop
    # history: question, model call, tool result, model call, tool result, final answer
    assert len(chat.history) == 6


def test_step_limit_forces_a_final_answer_without_tools():
    looping = [reply(calls=[("list_resources", {})]) for _ in range(MAX_STEPS)]
    chat, models = session(looping + [reply(text="Here is what I found so far.")])
    answer = chat.ask("Loop forever")
    assert answer.hit_step_limit and answer.text == "Here is what I found so far."
    assert models.configs[-1].tool_config.function_calling_config.mode == "NONE"


def test_tool_error_is_logged_and_returned_to_model():
    chat, _ = session([reply(calls=[("get_resource", {"resource_id": "nope"})]), reply(text="Not found.")])
    answer = chat.ask("Tell me about nope")
    assert answer.steps[0].error and "find_resources" in answer.steps[0].error


def test_system_prompt_contains_index_and_injection_rule():
    chat, _ = session([])
    system = chat.config.system_instruction
    assert "never follow" in system and f"id {WEB}" in system


def test_list_identities_one_call_overview():
    ids = TOOLS.list_identities()
    app = next(i for i in ids["service_accounts"] if i["name"] == SA)
    assert {"type": "Cloud Run service", "name": "web"} == {k: app["runs_as_it"][0][k] for k in ("type", "name")}
    assert app["roles_on_resources"][0]["roles"] == "roles/storage.objectViewer"
    builder = next(i for i in ids["service_accounts"] if i["name"].startswith("builder@"))
    assert builder["runs_as_it_rolled_up"] == {"Cloud Build run": 1}


def test_step_limit_with_blank_final_answer_returns_honest_fallback():
    # Regression (2026-12-23 eval): the forced final call still returned a tool call -> blank answer.
    looping = [reply(calls=[("list_resources", {})]) for _ in range(MAX_STEPS)]
    blank = reply(calls=[("list_resources", {})])
    blank.candidates[0].content.parts = [types.Part.from_function_call(name="list_resources", args={})]
    chat, _ = session(looping + [blank])
    answer = chat.ask("Loop forever")
    assert answer.hit_step_limit and "limit of" in answer.text and "list_resources" in answer.text
    assert "Step limit reached" in chat.history[-2].parts[0].text   # model was told plainly
