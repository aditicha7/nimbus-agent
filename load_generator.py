"""
Generates a batch of scripted multi-turn conversations against the agent so
there's enough trace data to actually analyze: follow-ups that depend on
earlier turns, retrieval over internal docs, notes that persist across
sessions, a flaky upstream that needs retries, and a few deliberate edge
cases that should produce tool errors -- so you have real error traces to
look at, not just happy path.

Run this AFTER your telemetry backend is reachable and your .env is set
(see README.md), e.g.:

    python load_generator.py               # all conversations, notes DB reset first
    python load_generator.py --keep-notes  # keep notes from previous runs
    python load_generator.py --only tokyo-trip policy-questions
"""

import argparse
import time

import notes_store
from agent import Conversation, flush_observability, init_observability, run_turn

# Conversations run in order. "tokyo-trip-followup" reuses alice's user_id in a
# new session, so it only works if "tokyo-trip" ran first and saved a note.
CONVERSATIONS = [
    {
        "name": "tokyo-trip",
        "user_id": "alice",
        "turns": [
            "I'm flying to Tokyo next week for a customer visit. What's the weather there right now?",
            "What's the hotel limit per night there, and what meal per diem do I get?",
            "My trip is 4 nights. What's my max total for hotel plus meals, in USD and in yen?",
            "Save a note titled 'Tokyo trip budget' with those numbers.",
        ],
    },
    {
        "name": "policy-questions",
        "user_id": "bob",
        "turns": [
            "How many PTO days do I get? I joined NewCo about a year ago.",
            "Does unused PTO roll over?",
            "If I have 9 days left at the end of the year, how many do I lose?",
            "And how far in advance do I need to request a 5-day vacation?",
        ],
    },
    {
        "name": "oncall-incident",
        "user_id": "carol",
        "turns": [
            "I just got paged for elevated 5xx errors on the public API. What do I do?",
            "We deployed 20 minutes ago. What's the exact rollback command?",
            "It's been 35 minutes and it's still not mitigated. Now what?",
            "Errors are hitting about 15% of requests. Does that change anything?",
            "Save the escalation steps as a note tagged 'oncall' so I have them next time.",
        ],
    },
    {
        "name": "tokyo-trip-followup",
        "user_id": "alice",
        "turns": [
            "What did I save about my Tokyo trip?",
            "The trip got cancelled. Please delete that note.",
            "Also delete note 9999.",  # nonexistent note -> expected tool error
            "What notes do I have left?",
        ],
    },
    {
        "name": "currency-errors",
        "user_id": "dave",
        "turns": [
            "Convert 250 USD to XYZ.",  # bad currency code -> permanent, not retried
            "Oops, I meant euros.",
            "And what's that in Indian rupees?",
            "What's 15% of the rupee amount?",
        ],
    },
    {
        "name": "mixed-research",
        "user_id": "erin",
        "turns": [
            "Tell me about OpenTelemetry in one sentence.",
            "Does NewCo have any requirements about OpenTelemetry for LLM features?",
            "Can I paste customer data into a random AI chatbot to debug something?",
            "How long would a security review take if I wanted a new LLM vendor approved?",
            "What's the weather in Atlantis?",  # no such place -> expected tool error
        ],
    },
    {
        "name": "docs-gap",
        "user_id": "frank",
        "turns": [
            "What's NewCo's policy on bringing dogs to the office?",  # not in the docs
            "OK, what about the 401k match?",  # also not in the docs
            "Fine. What are the laptop security requirements then?",
        ],
    },
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-notes", action="store_true", help="don't wipe the notes DB first")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="run only these conversations")
    args = parser.parse_args()

    if not args.keep_notes:
        notes_store.reset()

    init_observability()
    selected = [c for c in CONVERSATIONS if not args.only or c["name"] in args.only]
    for i, spec in enumerate(selected, start=1):
        conversation = Conversation(user_id=spec["user_id"])
        print(f"\n##### [{i}/{len(selected)}] {spec['name']} "
              f"(user={spec['user_id']}, session={conversation.session_id})")
        for prompt in spec["turns"]:
            print(f"\n  you> {prompt}")
            try:
                print(f"  nimbus> {run_turn(conversation, prompt)}")
            except Exception as exc:  # noqa: BLE001
                print(f"  nimbus> AGENT ERROR: {type(exc).__name__}: {exc}")
            time.sleep(0.5)
        time.sleep(1)  # small gap so conversations are easy to tell apart by timestamp
    flush_observability()


if __name__ == "__main__":
    main()
