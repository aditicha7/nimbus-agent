"""
Tool implementations + JSON schemas for the agent's tool-use loop.

Tools, on purpose chosen to be genuinely useful (not toy no-ops) and to
produce realistic, varied telemetry once instrumented:
  - calculator:         pure local logic, essentially instant, never flaky
  - get_weather:        two real network calls (geocode -> forecast), so it has
                         real latency and can fail if the location doesn't resolve
  - wikipedia_lookup:   one real network call, can 404 for a bad/garbled topic
  - search_docs /
    read_doc:           retrieval over NewCo's internal docs (docs/*.md); the
                         agent can search, then read a full doc -- a two-step chain
  - save_note /
    list_notes /
    delete_note:        a persistent, per-user SQLite notes store; state carries
                         across turns *and* across conversations
  - get_exchange_rate:  an unreliable upstream with injected 503s, timeouts, and
                         slow responses, retried with backoff (see flaky_service.py)

That mix gives us: fast/reliable tools, multi-hop/slower tools, stateful
tools, and tools with natural error paths -- which maps directly to the kinds
of questions worth investigating in traces (latency bottlenecks, errors,
retries, whether the agent recovers sensibly, whether answers are grounded).
"""

import ast
import json
import operator
from dataclasses import dataclass

import requests
from traceloop.sdk.decorators import tool

import flaky_service
import knowledge_base
import notes_store

TOOLS = [
    {
        "name": "calculator",
        "description": (
            "Evaluate a basic arithmetic expression (+ - * / ** and parentheses) "
            "and return the numeric result. Use this instead of doing math yourself."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "e.g. '17 * 24' or '(3 + 4) / 2'",
                }
            },
            "required": ["expression"],
        },
    },
    {
        "name": "get_weather",
        "description": (
            "Get the current weather (temperature in Fahrenheit, windspeed) for a "
            "named city/region. Use this instead of guessing at current conditions."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "e.g. 'Berkeley, CA' or 'Tokyo, Japan'",
                }
            },
            "required": ["location"],
        },
    },
    {
        "name": "wikipedia_lookup",
        "description": "Look up a short factual summary of a topic from Wikipedia.",
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "e.g. 'Berkeley, California' or 'Large language model'",
                }
            },
            "required": ["topic"],
        },
    },
    {
        "name": "search_docs",
        "description": (
            "Search NewCo's internal documentation (HR policies, travel and expense "
            "policy, security policy, on-call runbooks, engineering onboarding). "
            "Returns the best-matching sections with a doc_id and a snippet. Use this "
            "for any question about how things work at NewCo. If a snippet is not "
            "enough, call read_doc with the doc_id."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Keywords or a question, e.g. 'PTO carryover' or 'meal per diem'",
                },
                "top_k": {
                    "type": "integer",
                    "description": "How many sections to return (1-5, default 3)",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_doc",
        "description": "Read the full text of an internal NewCo document by its doc_id (from search_docs).",
        "input_schema": {
            "type": "object",
            "properties": {
                "doc_id": {
                    "type": "string",
                    "description": "e.g. 'pto-policy' or 'oncall-runbook'",
                }
            },
            "required": ["doc_id"],
        },
    },
    {
        "name": "save_note",
        "description": (
            "Save a note to the user's persistent notes. Notes survive across "
            "conversations. Use when the user asks you to remember, save, or jot "
            "something down."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short title for the note"},
                "body": {"type": "string", "description": "The note content"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional lowercase tags, e.g. ['travel', 'tokyo']",
                },
            },
            "required": ["title", "body"],
        },
    },
    {
        "name": "list_notes",
        "description": (
            "List the user's saved notes, optionally filtered by a text query "
            "(matches title or body) or by a tag. Returns note_id, title, body, tags."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional text to match"},
                "tag": {"type": "string", "description": "Optional tag to filter by"},
            },
        },
    },
    {
        "name": "delete_note",
        "description": "Delete one of the user's notes by note_id (use list_notes to find it).",
        "input_schema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "integer", "description": "The note_id to delete"}
            },
            "required": ["note_id"],
        },
    },
    {
        "name": "get_exchange_rate",
        "description": (
            "Convert an amount between two currencies using the latest ECB reference "
            "rates. Currencies are ISO 4217 codes like USD, EUR, JPY, INR. The "
            "upstream service is occasionally slow or unavailable; the tool retries "
            "automatically, but it can still fail."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "base": {"type": "string", "description": "Currency to convert from, e.g. 'USD'"},
                "quote": {"type": "string", "description": "Currency to convert to, e.g. 'JPY'"},
                "amount": {"type": "number", "description": "Amount in the base currency (default 1)"},
            },
            "required": ["base", "quote"],
        },
    },
]


@dataclass
class ToolContext:
    """Who is calling. Supplied by the agent loop, never by the model, so the
    model can't read or delete another user's notes."""

    user_id: str
    session_id: str


# ---- calculator -------------------------------------------------------

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
}


def _safe_eval(node):
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("only numbers are allowed in expressions")
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError(f"unsupported expression near: {ast.dump(node)}")


@tool(name="calculator")
def calculator(expression: str):
    tree = ast.parse(expression, mode="eval")
    return _safe_eval(tree.body)


# ---- get_weather (Open-Meteo, free, no API key required) --------------


@tool(name="get_weather")
def get_weather(location: str):
    geo = requests.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": location, "count": 1},
        timeout=10,
    )
    geo.raise_for_status()
    results = geo.json().get("results")
    if not results:
        raise ValueError(f"couldn't find a location matching '{location}'")
    lat, lon = results[0]["latitude"], results[0]["longitude"]
    resolved_name = f"{results[0]['name']}, {results[0].get('country', '')}"

    wx = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat,
            "longitude": lon,
            "current_weather": "true",
            "temperature_unit": "fahrenheit",
        },
        timeout=10,
    )
    wx.raise_for_status()
    current = wx.json()["current_weather"]
    return {
        "location": resolved_name,
        "temperature_f": current["temperature"],
        "windspeed_mph": current["windspeed"],
        "weathercode": current["weathercode"],
    }


# ---- wikipedia_lookup ---------------------------------------------------


@tool(name="wikipedia_lookup")
def wikipedia_lookup(topic: str):
    resp = requests.get(
        "https://en.wikipedia.org/api/rest_v1/page/summary/"
        + requests.utils.quote(topic),
        timeout=10,
        headers={"User-Agent": "newco-research-agent/0.1 (take-home exercise)"},
    )
    if resp.status_code == 404:
        raise ValueError(f"no Wikipedia page found for '{topic}'")
    resp.raise_for_status()
    data = resp.json()
    return {"title": data.get("title"), "extract": data.get("extract")}


# ---- internal docs search -----------------------------------------------


@tool(name="search_docs")
def search_docs(query: str, top_k: int = 3):
    hits = knowledge_base.search(query, top_k=max(1, min(int(top_k), 5)))
    if not hits:
        return {"results": [], "message": f"no internal docs matched '{query}'"}
    return {"results": hits}


@tool(name="read_doc")
def read_doc(doc_id: str):
    return {"doc_id": doc_id, "content": knowledge_base.read(doc_id)}


# ---- notes (stateful, per user) -------------------------------------------


@tool(name="save_note")
def save_note(ctx: ToolContext, title: str, body: str, tags: list[str] | None = None):
    return notes_store.save(ctx.user_id, ctx.session_id, title, body, tags)


@tool(name="list_notes")
def list_notes(ctx: ToolContext, query: str | None = None, tag: str | None = None):
    notes = notes_store.list_notes(ctx.user_id, query=query, tag=tag)
    return {"count": len(notes), "notes": notes}


@tool(name="delete_note")
def delete_note(ctx: ToolContext, note_id: int):
    return {"deleted": notes_store.delete(ctx.user_id, int(note_id))}


# ---- exchange rate (flaky upstream, with retries) -----------------------


@tool(name="get_exchange_rate")
def get_exchange_rate(base: str, quote: str, amount: float = 1.0):
    result = flaky_service.get_rate_with_retries(base, quote)
    return {
        "base": base.upper(),
        "quote": quote.upper(),
        "rate": result["rate"],
        "amount": amount,
        "converted": round(amount * result["rate"], 2),
        "attempts": result["attempts"],
        "retry_errors": result["retry_errors"],
    }


# ---- dispatch -----------------------------------------------------------

_IMPL = {
    "calculator": lambda i, ctx: calculator(i["expression"]),
    "get_weather": lambda i, ctx: get_weather(i["location"]),
    "wikipedia_lookup": lambda i, ctx: wikipedia_lookup(i["topic"]),
    "search_docs": lambda i, ctx: search_docs(i["query"], i.get("top_k", 3)),
    "read_doc": lambda i, ctx: read_doc(i["doc_id"]),
    "save_note": lambda i, ctx: save_note(ctx, i["title"], i["body"], i.get("tags")),
    "list_notes": lambda i, ctx: list_notes(ctx, i.get("query"), i.get("tag")),
    "delete_note": lambda i, ctx: delete_note(ctx, i["note_id"]),
    "get_exchange_rate": lambda i, ctx: get_exchange_rate(
        i["base"], i["quote"], float(i.get("amount", 1.0))
    ),
}


def execute_tool(name: str, tool_input: dict, ctx: ToolContext):
    """Run a tool and normalize the outcome into a tool_result payload.
    Errors are caught and returned as is_error=True rather than raised, so
    the agent sees the failure and gets a chance to recover/respond --
    exactly the kind of behavior the exercise wants us to be able to inspect
    in a trace."""
    if name not in _IMPL:
        return {"content": f"UnknownTool: no tool named '{name}'", "is_error": True}
    try:
        result = _IMPL[name](tool_input, ctx)
        return {"content": json.dumps(result, default=str), "is_error": False}
    except Exception as exc:  # noqa: BLE001 - deliberately broad, this is a tool sandbox
        return {"content": f"{type(exc).__name__}: {exc}", "is_error": True}
