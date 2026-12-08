"""
A minimal agent: "an LLM using tools based on environmental feedback in a
loop" (Anthropic's definition, per the take-home prompt). Kept deliberately
small -- a handful of tools, a bounded loop -- because the point of this
exercise is what we learn from the telemetry, not the sophistication of the
agent.

Multi-turn: a Conversation holds the full message history (including tool
calls and tool results) for one session, so follow-ups like "convert that to
yen" or "save that as a note" work. Each user turn is one agent span; the
session_id/user_id ride along as association properties so turns from the
same conversation can be grouped together.

Instrumentation: OpenLLMetry (traceloop-sdk) auto-instruments the Anthropic
Python client, so every model call and the surrounding agent loop become
OTel spans. Traceloop.init() is called once, at process start, before any
Anthropic client is created. See .env.example for the environment variables
that point the exporter at your local Observe Agent.
"""

import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date

from anthropic import Anthropic
from opentelemetry import context
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from traceloop.sdk import Traceloop
from traceloop.sdk.decorators import agent as traceloop_agent

from tools import TOOLS, ToolContext, execute_tool

MODEL = os.environ.get("AGENT_MODEL", "claude-haiku-4-5")
MAX_STEPS = 8  # model calls per user turn; hard cap so a looping agent can't run forever

SYSTEM_PROMPT = f"""You are Nimbus, a helpful research assistant agent for NewCo employees.
Today's date is {date.today().isoformat()}.

You have these tools:
- calculator: exact arithmetic. Never do non-trivial math in your head.
- get_weather: current weather for a city.
- wikipedia_lookup: short summaries of public, general-knowledge topics.
- search_docs / read_doc: NewCo's internal documentation (HR, travel and expenses,
  security, on-call runbooks, onboarding). For any question about NewCo policy or
  process, search the docs first and base your answer only on what they say. Cite
  the doc_id you used, e.g. (source: pto-policy). If the docs don't cover it, say so
  instead of guessing.
- save_note / list_notes / delete_note: the user's persistent notes, which survive
  across conversations. Only save or delete notes when the user asks. Before
  deleting, use list_notes to find the right note_id.
- get_exchange_rate: currency conversion. The upstream is unreliable; if it fails
  after its built-in retries, tell the user rather than inventing a rate.

You may call several tools in one step when they are independent, chain tools when
one result feeds another, and retry or try a different tool if a call fails.
This is a multi-turn conversation: resolve follow-ups like "that" or "it" from the
earlier turns. Once you have what you need, give a single, direct, concise answer."""


@dataclass
class Conversation:
    """One session with one user. `messages` is the full Anthropic message
    history, so every turn sees every earlier turn, tool call, and tool result."""

    user_id: str = "demo-user"
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    messages: list = field(default_factory=list)
    turn_index: int = 0


class LLMExplorerSpanProcessor(BatchSpanProcessor):
    """Marks the first LLM-related span in a trace as the 'root' span that
    Observe's (beta) LLM Explorer looks for. Straight from Observe's own
    instrumentation docs: without this, a bare OpenLLMetry span with no
    wrapping workflow/task span (exactly our case -- one Claude call, no
    parent span) never surfaces in the LLM Explorer, even though it shows
    up fine everywhere else (plain Traces, the per-span "LLM" detail tab).
    That gap -- and needing this workaround at all -- is itself worth
    noting in the write-up."""

    def on_start(self, span, parent_context=None):
        association_properties = context.get_value("association_properties", parent_context)
        parent_is_llm_span = context.get_value("IS_LLM_SPAN", parent_context)
        if association_properties is not None:
            if not parent_is_llm_span or (
                isinstance(parent_is_llm_span, str) and parent_is_llm_span.lower() == "false"
            ):
                span.set_attribute("gen_ai.is_llm_root", True)
            is_llm_span = "True"
        else:
            is_llm_span = "False"
        context.attach(context.set_value("IS_LLM_SPAN", is_llm_span, parent_context))


_span_processor = None


def init_observability():
    """Wire up OpenLLMetry so every Claude call + tool call in this process
    becomes an OTel span shipped to the local Observe Agent collector."""
    global _span_processor
    endpoint = os.environ.get("TRACELOOP_BASE_URL", "http://localhost:4318") + "/v1/traces"
    _span_processor = LLMExplorerSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
    Traceloop.init(
        app_name="newco-research-agent",
        processor=_span_processor,  # custom processor replaces disable_batch -- see flush_observability()
        telemetry_enabled=False,  # don't send anonymous usage stats to Traceloop itself
    )


def flush_observability():
    """Force any batched-but-not-yet-exported spans out before the process
    exits. Needed because a custom `processor` (used above for the root-span
    fix) bypasses Traceloop's own disable_batch handling."""
    if _span_processor is not None:
        _span_processor.force_flush()


@traceloop_agent(name="nimbus_research_agent")
def run_turn(conversation: Conversation, user_prompt: str, client: Anthropic | None = None) -> str:
    """Run the agent loop for one user turn of `conversation` and return the
    final answer. The conversation's history is updated in place.

    Correction to an earlier theory: the @agent/@tool decorators (above/in
    tools.py) create named entity spans -- useful, and visible as e.g.
    "get_weather.tool" in plain Traces -- but they do NOT set the
    `association_properties` OTel context value on their own. That value is
    only populated by an *explicit* call to Traceloop.set_association_properties().
    Observe's LLMExplorerSpanProcessor (above) reads association_properties
    to decide which span is a trace's "LLM root" (sets gen_ai.is_llm_root).
    Without ever calling set_association_properties, that context value was
    always None, so the processor's root-marking branch never fired -- which
    is why the LLM Explorer stayed empty even after adding the decorators."""
    conversation.turn_index += 1
    Traceloop.set_association_properties(
        {
            "agent": "nimbus_research_agent",
            "session_id": conversation.session_id,
            "user_id": conversation.user_id,
            "turn_index": str(conversation.turn_index),
            "request_id": str(uuid.uuid4()),
        }
    )
    client = client or Anthropic()
    ctx = ToolContext(user_id=conversation.user_id, session_id=conversation.session_id)
    messages = conversation.messages
    history_len_before_turn = len(messages)
    messages.append({"role": "user", "content": user_prompt})

    try:
        for _ in range(MAX_STEPS):
            response = client.messages.create(
                model=MODEL,
                max_tokens=1024,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
            )

            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                return "".join(
                    block.text for block in response.content if block.type == "text"
                ).strip()

            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                outcome = execute_tool(block.name, block.input, ctx)
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": outcome["content"],
                        "is_error": outcome["is_error"],
                    }
                )

            messages.append({"role": "user", "content": tool_results})
    except Exception:
        # A half-finished turn (e.g. a tool_use with no tool_result) would make
        # every later request in this conversation invalid, so drop it.
        del messages[history_len_before_turn:]
        raise

    give_up = "(gave up after hitting the step limit without a final answer)"
    messages.append({"role": "assistant", "content": give_up})
    return give_up


def _repl(conversation: Conversation) -> None:
    print(f"Nimbus (session {conversation.session_id}, user {conversation.user_id})")
    print("Type /new for a fresh conversation, /quit to exit.\n")
    while True:
        try:
            prompt = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not prompt:
            continue
        if prompt in ("/quit", "/exit"):
            return
        if prompt == "/new":
            conversation = Conversation(user_id=conversation.user_id)
            print(f"(new session {conversation.session_id})\n")
            continue
        try:
            print(f"nimbus> {run_turn(conversation, prompt)}\n")
        except Exception as exc:  # noqa: BLE001 - keep the chat alive on API errors
            print(f"nimbus> (error: {type(exc).__name__}: {exc})\n")


if __name__ == "__main__":
    init_observability()
    conversation = Conversation(user_id=os.environ.get("NIMBUS_USER_ID", "demo-user"))
    try:
        if len(sys.argv) > 1:
            prompt = " ".join(sys.argv[1:])
            print(f"> {prompt}\n")
            print(run_turn(conversation, prompt))
        else:
            _repl(conversation)
    finally:
        flush_observability()
