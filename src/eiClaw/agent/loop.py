

import json
from typing import Any
from eiClaw.client import get_client
from eiClaw.config import get_config
from eiClaw.tools.registry import ToolRegistry


class AgentLoop:
    def __init__(
        self,
        tool_registry: ToolRegistry,
        system_prompt: str = "You are a helpful AI assistant.",
    ) -> None:
        self.tool_registry = tool_registry
        self.system_prompt = system_prompt
        self.messages: list[dict[str, Any]] = []

    def reset(self) -> None:
        """Reset conversation history."""
        self.messages = []
    
    def process_tool_calls(self, response: list[Any]) -> list[dict[str, Any]]:
        tool_calls = response.choices[0].message.tool_calls
        
        assistant_msg = {
            "role": "assistant",
            "content": response.choices[0].message.content,
            "tool_calls": tool_calls
        }
        messages= [assistant_msg]

        for tc in tool_calls:
            args = json.loads(tc.function.arguments)
            result = self.tool_registry.process_tool_call(tc.function.name, args)
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": str(result),
            })
        return messages

    def run_turn(self, user_input: str) -> str:
        """Run a single agent turn with the user input."""
        config = get_config()
        client = get_client()

        if not any(m.get("role") == "system" for m in self.messages):
            self.messages.insert(0, {"role": "system", "content": self.system_prompt})

        self.messages.append({"role": "user", "content": user_input})

        # Inner loop: handle multiple tool calls
        while True:
            try:
                response = client.chat.completions.create(
                    model=config.model_id,
                    max_tokens=8096,
                    tools=self.tool_registry.get_schemas(),
                    messages=self.messages,
                )
            except Exception as exc:
                # Rollback on error
                while self.messages and self.messages[-1]["role"] != "user":
                    self.messages.pop()
                if self.messages:
                    self.messages.pop()
                return f"[API Error: {exc}]"

            self.messages.append({"role": "assistant", "content": response.choices[0].message.content})

            finish_reason = response.choices[0].finish_reason
            if finish_reason == "stop":
                # Model finished with text response
                return response.choices[0].message.content

            elif finish_reason == "tool_calls":
                # Process tool calls
                tool_results = self.process_tool_calls(response)
                self.messages.extend(tool_results)
                # Continue the loop to let model see tool results
                continue

            else:
                # max_tokens or other stop reasons
                return response.choices[0].message.content
    
    def run(self) -> None:
        """Run the agent in REPL mode."""
        print("=" * 60)
        print("  eiClaw Agent")
        print("  Type 'quit' or 'exit' to exit")
        print("=" * 60)
        print()

        while True:
            try:
                user_input = input("\033[36m\033[1mYou > \033[0m").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nGoodbye.")
                break

            if not user_input:
                continue
            if user_input.lower() in ("quit", "exit"):
                print("Goodbye.")
                break

            response = self.run_turn(user_input)
            if response:
                print(f"\n\033[32m\033[1mAssistant:\033[0m {response}\n")


