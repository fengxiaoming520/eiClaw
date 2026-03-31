import sys
from pathlib import Path
import time
  
# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from eiClaw.agent.runner import AgentRunner
from eiClaw.config import Config
 

def main(): 
    # Configure
    config = Config.from_env(Path(__file__).parent.parent / ".env")
    config.workspace_dir = Path(__file__).parent.parent / "workspace"

    # Validate
    try:
        config.validate()
    except ValueError as e:
        print(f"Configuration error: {e}")
        print("Please copy .env.example to .env and fill in your API key.")
        sys.exit(1)
 
    # Create agent
    agent = AgentRunner(workspace_dir=config.workspace_dir)
    agent.start()

    # Start Gateway WebSocket server
    try:
        agent.start_gateway()
        print(f"Gateway: {agent.gateway.url}")
        time.sleep(0.5)
    except Exception as e:
        print(f"Gateway 启动失败: {e}")

    agent.run()

    agent.stop()


if __name__ == "__main__":
    main()

