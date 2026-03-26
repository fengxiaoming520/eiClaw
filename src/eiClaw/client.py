from typing import Optional

from openai import OpenAI

from eiClaw.config import Config, get_config

# Global client instance
_client: Optional[OpenAI] = None

def get_client(config: Optional[Config] = None) -> OpenAI:
    """Get or create the OpenAI client."""
    global _client

    if _client is not None:
        return _client

    if config is None:
        config = get_config()

    _client = OpenAI(
        api_key=config.deepseek_api_key,
        base_url=config.deepseek_base_url,
    )

    return _client


def reset_client() -> None:
    """Reset the global client (useful for testing)."""
    global _client
    _client = None
