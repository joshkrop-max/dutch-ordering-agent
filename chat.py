"""Chat with the agent in your terminal.

    python chat.py              # as Café De Gouden Leeuw (OUT-1001)
    python chat.py OUT-1002     # outlet that is almost at its credit limit
    python chat.py OUT-1003     # outlet with a late delivery

Type /trace to see which tools were called, /quit to stop.
"""

import json
import sys

from agent import Agent


def main():
    outlet = sys.argv[1] if len(sys.argv) > 1 else "OUT-1001"
    bot = Agent(outlet_id=outlet)
    print(f"Ingelogd als {bot.ctx.db['outlets'][outlet]['name']}. Typ /quit om te stoppen.\n")
    while True:
        try:
            text = input("Jij: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text == "/quit":
            break
        if text == "/trace":
            print(json.dumps(bot.ctx.calls, indent=2, ensure_ascii=False))
            continue
        if text:
            print(f"\nZuid: {bot.send(text)}\n")


if __name__ == "__main__":
    main()
