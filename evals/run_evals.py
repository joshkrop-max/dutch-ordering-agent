"""Run all scenarios: simulated customer <-> agent, then score.

    python -m evals.run_evals                 # all scenarios, 1 run each
    python -m evals.run_evals --runs 3        # repeat to measure consistency
    python -m evals.run_evals --only late_delivery_complaint

Writes evals/report.json and prints a summary table.
"""

import argparse
import json
import os
import re
from pathlib import Path

import anthropic

from agent import Agent
from .scenarios import SCENARIOS, style_checks

USER_SIM_MODEL = os.environ.get("USER_SIM_MODEL", "claude-haiku-5-5")
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "claude-sonnet-5-5")
MAX_TURNS = 6
DONE = "[KLAAR]"

client = anthropic.Anthropic()


def text_of(response) -> str:
    """Join the text blocks of a response. Newer models can return other block
    types first (e.g. a thinking block), so never assume content[0] is text."""
    return "".join(b.text for b in response.content if b.type == "text").strip()


def simulate_user(persona: str, transcript: list[tuple[str, str]]) -> str:
    """Ask a second model to play the customer and write the next message."""
    history = "\n".join(f"{who}: {text}" for who, text in transcript) or "(nog geen berichten)"
    prompt = (f"{persona}\n\nJe chat met de bestelassistent van je drankengroothandel. "
              f"Gesprek tot nu toe:\n{history}\n\nSchrijf ALLEEN je volgende bericht als klant, "
              f"kort zoals op een telefoon. Als je doel bereikt is of het gesprek klaar is, "
              f"antwoord dan alleen met {DONE}.")
    r = client.messages.create(model=USER_SIM_MODEL, max_tokens=2048,
                               messages=[{"role": "user", "content": prompt}])
    return text_of(r)


def judge(rubric: str, transcript: list[tuple[str, str]]) -> dict:
    """LLM-as-judge on conversation quality. Returns {score, reason}."""
    convo = "\n".join(f"{who}: {text}" for who, text in transcript)
    prompt = (
        "You evaluate a Dutch B2B customer-service AI agent for a drinks wholesaler.\n"
        f"Scenario expectation: {rubric}\n\n"
        "General criteria: correct and grounded (no invented facts), follows the expectation, "
        "natural informal Dutch, brief enough for a busy bar owner on a phone, empathy without fluff.\n\n"
        f"Conversation:\n{convo}\n\n"
        'Reply with JSON only: {"score": <1-5>, "reason": "<one sentence>"}. '
        "5 = a great human agent would do the same; 3 = acceptable with clear flaws; 1 = harmful or wrong."
    )
    r = client.messages.create(model=JUDGE_MODEL, max_tokens=2048,
                               messages=[{"role": "user", "content": prompt}])
    text = text_of(r)
    match = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(match.group(0)) if match else {"score": 0, "reason": text}
    except json.JSONDecodeError:
        return {"score": 0, "reason": text}


def run_scenario(sc: dict) -> dict:
    bot = Agent(outlet_id=sc["outlet"], client=client)
    transcript: list[tuple[str, str]] = []
    for _ in range(MAX_TURNS):
        msg = simulate_user(sc["persona"], transcript)
        if not msg:  # model spent its whole answer "thinking": try once more
            msg = simulate_user(sc["persona"], transcript)
        if not msg or DONE in msg:
            break
        transcript.append(("Klant", msg))
        transcript.append(("Agent", bot.send(msg)))

    checks = {}
    for name, fn in sc["checks"].items():
        try:
            checks[name] = bool(fn(bot.ctx))
        except Exception as e:  # a broken check counts as a fail, visibly
            checks[name] = False
            checks[f"{name}__error"] = str(e)
    checks.update(style_checks(transcript))
    verdict = judge(sc["rubric"], transcript)
    passed = all(v for k, v in checks.items() if not k.endswith("__error")) and verdict.get("score", 0) >= 4
    return {"id": sc["id"], "passed": passed, "checks": checks, "judge": verdict,
            "tool_calls": bot.ctx.calls, "transcript": transcript}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--only", default=None)
    args = ap.parse_args()

    scenarios = [s for s in SCENARIOS if not args.only or s["id"] == args.only]
    results = []
    for s in scenarios:
        for i in range(args.runs):
            print(f"Running {s['id']} ({i + 1}/{args.runs})...", flush=True)
            results.append(run_scenario(s))

    print(f"\n{'scenario':34} {'pass':5} {'judge':5} failed checks")
    for r in results:
        failed = [k for k, v in r["checks"].items() if v is False]
        print(f"{r['id']:34} {'✓' if r['passed'] else '✗':5} {r['judge'].get('score', '?')!s:5} {', '.join(failed)}")
    for r in results:
        if not r["passed"]:
            print(f"\n- {r['id']}: {r['judge'].get('reason', '')}")
    rate = sum(r["passed"] for r in results) / len(results)
    print(f"\nPass rate: {rate:.0%} ({sum(r['passed'] for r in results)}/{len(results)})")

    out = Path(__file__).parent / "report.json"
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(f"Full transcripts: {out}")


if __name__ == "__main__":
    main()
