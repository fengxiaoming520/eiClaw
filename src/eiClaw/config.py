from dataclasses import dataclass
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


@dataclass
class Config:
    # LLM settings
    deepseek_api_key: str
    model_id: str
    deepseek_base_url: Optional[str] = None

    # Workspace
    workspace_dir: Path = Path(__file__).parent.parent.parent / "workspace"

    # Heartbeat settings
    heartbeat_interval: float = 1800.0
    heartbeat_active_start: int = 9
    heartbeat_active_end: int = 22

    # Tool settings
    max_tool_output: int = 50000

    # Channel settings (optional)
    telegram_bot_token: Optional[str] = None
    feishu_app_id: Optional[str] = None
    feishu_app_secret: Optional[str] = None
    feishu_domain: str = "feishu"

    # Delivery settings
    enable_delivery: bool = True
    delivery_queue_dir: Path = Path(__file__).parent.parent.parent / "workspace" / "delivery-queue"

    # Gateway settings
    gateway_enabled: bool = False  # 默认手动启动
    gateway_port: int = 8765

    @classmethod
    def from_env(cls, env_file: Optional[Path] = None) -> "Config":
        """Load configuration from environment variables."""
        if env_file is None:
            env_file = Path(__file__).parent.parent.parent / ".env"

        load_dotenv(env_file, override=True)

        # 默认使用 eiClaw/src 所在目录的 workspace
        default_workspace = Path(__file__).parent.parent.parent / "workspace"

        return cls(
            deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", ""),
            model_id=os.getenv("MODEL_ID", "deepseek-chat"),
            deepseek_base_url=os.getenv("DEEPSEEK_BASE_URL"),
            workspace_dir=Path(os.getenv("WORKSPACE_DIR", default_workspace)),
            heartbeat_interval=float(os.getenv("HEARTBEAT_INTERVAL", "1800")),
            heartbeat_active_start=int(os.getenv("HEARTBEAT_ACTIVE_START", "9")),
            heartbeat_active_end=int(os.getenv("HEARTBEAT_ACTIVE_END", "22")),
            max_tool_output=int(os.getenv("MAX_TOOL_OUTPUT", "50000")),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN"),
            feishu_app_id=os.getenv("FEISHU_APP_ID"),
            feishu_app_secret=os.getenv("FEISHU_APP_SECRET"),
            feishu_domain=os.getenv("FEISHU_DOMAIN", "feishu"),
            gateway_enabled=os.getenv("GATEWAY_ENABLED", "false").lower() == "true",
            gateway_port=int(os.getenv("GATEWAY_PORT", "8765")),
        )
    
    def validate(self) -> None:
        """Validate required configuration."""
        if not self.deepseek_api_key:
            raise ValueError("DEEPSEEK_API_KEY is required")
        
# Global config instance
_config: Optional[Config] = None


def get_config() -> Config:
    """Get the global configuration instance."""
    global _config
    if _config is None:
        _config = Config.from_env()
    return _config


def set_config(config: Config) -> None:
    """Set the global configuration instance."""
    global _config
    _config = config