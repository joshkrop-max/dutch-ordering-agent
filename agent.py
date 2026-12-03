"""The agent loop: send the conversation to the model, execute any tool calls,
feed results back, repeat until the model produces a final answer."""

import json
import os

from .data import TODAY, fresh_db
from .prompt import SYSTEM_PROMPT
from .tools import TOOLS, ToolContext, run_tool

DEFAULT_MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
MAX_TOOL_ROUNDS = 8  # safety stop against tool-call loops


class Agent:
    def __init__(self, outlet_id: str = "OUT-1001", client=None, model: str = DEFAULT_MODEL):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        self.client, self.model = client, model
        self.ctx = ToolContext(db=fresh_db(), outlet_id=outlet_id)
        self.messages: list[dict] = []
        self.system = SYSTEM_PROMPT.format(today=TODAY.isoformat())

    def send(self, user_text: str) -> str:
        """Process one customer message and return the agent's reply."""
        self.ctx.turn += 1
        self.messages.append({"role": "user", "content": user_text})

        for _ in range(MAX_TOOL_ROUNDS):
            response = self.client.messages.create(
                model=self.model, max_tokens=1024, system=self.system,
                tools=TOOLS, messages=self.messages,
            )
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                return "".join(b.text for b in response.content if b.type == "text").strip()

            results = []
            for block in response.content:
                if block.type == "tool_use":
                    output, is_error = run_tool(self.ctx, block.name, dict(block.input))
                    results.append({
                        "type": "tool_result", "tool_use_id": block.id,
                        "content": output if isinstance(output, str)
                        else json.dumps(output, ensure_ascii=False),
                        "is_error": is_error,
                    })
            self.messages.append({"role": "user", "content": results})

        # Fallback: never leave the customer hanging if the model loops.
        run_tool(self.ctx, "escalate_to_human",
                 {"reason": "agent_loop_limit", "summary": "Agent kwam er niet uit.", "urgency": "normaal"})
        return ("Sorry, dit lukt me nu niet goed. Ik heb een collega gevraagd je vandaag "
                "voor 17:00 terug te bellen.")
