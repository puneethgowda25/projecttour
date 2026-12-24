"""The agent loop: Gemini decides which tool to call, our code runs it, repeat until it answers.

    question ─► Gemini ─┬─ answer text ─────────────────────────► done
                        └─ function call(s) ─► tools.run() ─► results back to Gemini ─► repeat

Hand-written on purpose (no agent framework): this IS what frameworks do for you.
Safeguards: MAX_STEPS stops runaway loops; every step is logged (tool, args, size, time) so a
wrong answer can be traced to the tool result behind it.
"""

import time
from dataclasses import dataclass, field

from google.genai import types

from app.agent.prompts import CHAT_PROMPT_VERSION, build_chat_system
from app.agent.tools import DECLARATIONS, ProjectTools, resource_index
from app.config import Settings

MAX_STEPS = 8


@dataclass
class Step:
    tool: str
    args: dict
    result_chars: int
    seconds: float
    error: str | None = None


@dataclass
class ChatAnswer:
    text: str
    steps: list[Step] = field(default_factory=list)
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    finish_reason: str = ""
    seconds: float = 0.0
    hit_step_limit: bool = False
    prompt_version: str = CHAT_PROMPT_VERSION


class ChatSession:
    """One conversation. Keeps history so follow-ups ("and who can access it?") work."""

    def __init__(self, tools: ProjectTools, settings: Settings, client=None):
        if client is None:
            from app.agent.gemini import make_client
            client = make_client(settings)
        self.client, self.tools, self.settings = client, tools, settings
        self.history: list = []
        system = build_chat_system(tools.map.project_id, resource_index(tools.map))
        self.config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.2,
            max_output_tokens=32768,
            tools=[types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in DECLARATIONS])],
            # We run the loop ourselves, so the SDK must not call functions automatically.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        # Used only if the step limit is hit: force a final answer with no more tool calls.
        self.final_config = self.config.model_copy(update={"tool_config": types.ToolConfig(
            function_calling_config=types.FunctionCallingConfig(mode="NONE"))})

    def _call_model(self, answer: ChatAnswer, config):
        response = self.client.models.generate_content(
            model=self.settings.model, contents=self.history, config=config)
        usage = getattr(response, "usage_metadata", None)
        answer.model_calls += 1
        answer.input_tokens += getattr(usage, "prompt_token_count", 0) or 0
        answer.output_tokens += (getattr(usage, "candidates_token_count", 0) or 0) + \
                                (getattr(usage, "thoughts_token_count", 0) or 0)
        candidate = (response.candidates or [None])[0]
        answer.finish_reason = getattr(getattr(candidate, "finish_reason", None), "name", "")
        if candidate is not None and candidate.content is not None:
            self.history.append(candidate.content)   # keep the model's turn (incl. thought signatures)
        return response

    def ask(self, question: str) -> ChatAnswer:
        start = time.monotonic()
        answer = ChatAnswer(text="")
        self.history.append(types.Content(role="user", parts=[types.Part.from_text(text=question)]))

        for _ in range(MAX_STEPS):
            response = self._call_model(answer, self.config)
            calls = response.function_calls or []
            if not calls:                                   # no tool needed: this is the answer
                answer.text = (response.text or "").strip()
                break
            results = []
            for call in calls:                              # run every tool Gemini asked for
                t0 = time.monotonic()
                args = dict(call.args or {})
                result = self.tools.run(call.name, args)
                answer.steps.append(Step(call.name, args, len(str(result)),
                                         round(time.monotonic() - t0, 3), result.get("error")))
                results.append(types.Part.from_function_response(name=call.name, response={"result": result}))
            self.history.append(types.Content(role="user", parts=results))
        else:                                               # loop never broke: step limit reached
            answer.hit_step_limit = True
            self.history.append(types.Content(role="user", parts=[types.Part.from_text(
                text="Step limit reached. Do not call more tools. Answer now using what you have "
                     "found, and say clearly what you could not check.")]))
            response = self._call_model(answer, self.final_config)
            text = "".join(p.text for p in (response.candidates[0].content.parts or [])
                           if getattr(p, "text", None)) if response.candidates and response.candidates[0].content else ""
            # Never return a blank answer: fall back to an honest note of what was checked.
            answer.text = text.strip() or (
                f"I hit my limit of {MAX_STEPS} lookups before finishing. I checked: "
                + ", ".join(sorted({s.tool for s in answer.steps}))
                + ". Try a narrower question, e.g. about one resource.")

        answer.seconds = round(time.monotonic() - start, 1)
        return answer
