import sys
import select
import threading
from .base import Channel, InboundMessage


class CLIChannel(Channel):
    """CLI channel for local terminal interaction."""
    
    name = "cli"
    
    def __init__(self) -> None:
        self.account_id = "cli-local"
        self._input_buffer = ""
        self._buffer_lock = threading.Lock()
    
    def receive(self, timeout: float = 0.1) -> InboundMessage | None:
        """Read a line from stdin with non-blocking support.
        
        Args:
            timeout: Timeout in seconds (default 0.1). If 0, returns immediately.
            
        Returns:
            InboundMessage if input available, None otherwise.
        """
        # 使用 select 检测 stdin 是否有数据（非 Windows）
        if sys.platform != 'win32':
            if sys.stdin in select.select([sys.stdin], [], [], timeout)[0]:
                try:
                    text = sys.stdin.readline()
                    if not text:
                        return None
                    text = text.strip()
                except (KeyboardInterrupt, EOFError):
                    return None
                
                if not text:
                    return None
                
                return InboundMessage(
                    text=text,
                    sender_id="cli-user",
                    channel="cli",
                    account_id=self.account_id,
                    peer_id="cli-user",
                )
            else:
                # 超时，没有输入
                return None
        else:
            # Windows: 使用简单的超时处理
            import msvcrt
            import time
            
            start_time = time.time()
            text_chars = []
            
            while time.time() - start_time < timeout:
                if msvcrt.kbhit():
                    char = msvcrt.getch()
                    if char in (b'\r', b'\n'):
                        break
                    text_chars.append(char.decode('utf-8', errors='ignore'))
                time.sleep(0.01)
            
            if not text_chars:
                return None
            
            text = ''.join(text_chars).strip()
            if not text:
                return None
            
            return InboundMessage(
                text=text,
                sender_id="cli-user",
                channel="cli",
                account_id=self.account_id,
                peer_id="cli-user",
            )
    
    def send(self, to: str, text: str, **kwargs) -> bool:
        """Print text to stdout."""
        print(f"\n\033[32m\033[1mAssistant:\033[0m {text}\n")
        return True
