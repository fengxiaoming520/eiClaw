"""
ResilienceRunner - 三层重试洋葱。

三层结构：
- Layer 1: Auth Rotation - 遍历多个 API 配置
- Layer 2: Overflow Recovery - 上下文溢出时压缩消息
- Layer 3: Tool-Use Loop - 标准工具调用循环

适配 OpenAI API (DeepSeek)。
"""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from openai import OpenAI

from eiClaw.session.guard import ContextGuard
from eiClaw.resilience.failover import FailoverReason, classify_failure, is_overflow_error
from eiClaw.resilience.profile import AuthProfile, ProfileManager
from eiClaw.resilience.simulate import SimulatedFailure


# 默认重试参数
BASE_RETRY = 24
PER_PROFILE = 8
MAX_OVERFLOW_COMPACTION = 3
MAX_ITERATIONS = 160


class ResilienceRunner:
    """三层重试洋葱执行器。
    
    封装每次 Agent 执行，提供故障转移、溢出保护和工具调用功能。
    
    适配 OpenAI API (DeepSeek)。
    """
    
    def __init__(
        self,
        profile_manager: ProfileManager,
        model_id: str,
        fallback_models: Optional[List[str]] = None,
        guard: Optional[ContextGuard] = None,
        simulated_failure: Optional[SimulatedFailure] = None,
        max_iterations: int = MAX_ITERATIONS,
    ):
        self.profile_manager = profile_manager
        self.model_id = model_id
        self.fallback_models = fallback_models or []
        self.guard = guard or ContextGuard()
        self.simulated_failure = simulated_failure
        self.max_iterations = max_iterations
        
        # 统计信息
        self.total_attempts = 0
        self.total_successes = 0
        self.total_failures = 0
        self.total_compactions = 0
        self.total_rotations = 0
    
    def run(
        self,
        system: str,
        messages: List[Dict],
        tools: Optional[List[Dict]] = None,
        tool_handler: Optional[Callable[[str, Dict], str]] = None,
    ) -> tuple[Any, List[Dict]]:
        """执行三层重试洋葱。
        
        Args:
            system: System prompt
            messages: 对话消息列表
            tools: 工具定义列表
            tool_handler: 工具调用处理器函数
            
        Returns:
            (response, updated_messages)
            
        Raises:
            RuntimeError: 所有配置和备选模型都失败
        """
        current_messages = list(messages)
        profiles_tried: set = set()
        
        # ===== LAYER 1: Auth Rotation =====
        for rotation in range(len(self.profile_manager.profiles)):
            profile = self.profile_manager.select_profile()
            if profile is None:
                break
            if profile.name in profiles_tried:
                break
            profiles_tried.add(profile.name)
            
            if len(profiles_tried) > 1:
                self.total_rotations += 1
            
            api_client = OpenAI(
                api_key=profile.api_key,
                base_url=profile.base_url,
            )
            
            # ===== LAYER 2: Overflow Recovery =====
            layer2_messages = list(current_messages)
            for compact_attempt in range(MAX_OVERFLOW_COMPACTION):
                try:
                    self.total_attempts += 1
                    
                    # 检查模拟失败
                    if self.simulated_failure:
                        self.simulated_failure.check_and_fire()
                    
                    # ===== LAYER 3: Tool-Use Loop =====
                    result, layer2_messages = self._run_attempt(
                        api_client,
                        self.model_id,
                        system,
                        layer2_messages,
                        tools,
                        tool_handler,
                    )
                    
                    # 成功
                    self.profile_manager.mark_success(profile)
                    self.total_successes += 1
                    return result, layer2_messages
                
                except Exception as exc:
                    reason = classify_failure(exc)
                    self.total_failures += 1
                    
                    if is_overflow_error(exc):
                        # 溢出：尝试压缩
                        if compact_attempt < MAX_OVERFLOW_COMPACTION - 1:
                            self.total_compactions += 1
                            layer2_messages = self._compact_messages(
                                layer2_messages, api_client
                            )
                            continue
                        else:
                            # 压缩次数用尽，切换配置
                            self.profile_manager.mark_failure(
                                profile, reason, cooldown_seconds=600
                            )
                            break
                    
                    elif reason in (FailoverReason.auth, FailoverReason.billing):
                        # 认证/计费错误：切换配置
                        self.profile_manager.mark_failure(profile, reason)
                        break
                    
                    elif reason == FailoverReason.rate_limit:
                        # 速率限制：冷却后切换
                        self.profile_manager.mark_failure(profile, reason)
                        break
                    
                    elif reason == FailoverReason.timeout:
                        # 超时：短冷却后切换
                        self.profile_manager.mark_failure(
                            profile, reason, cooldown_seconds=60
                        )
                        break
                    
                    else:
                        # 未知错误：冷却后切换
                        self.profile_manager.mark_failure(profile, reason)
                        break
        
        # ===== Fallback Models =====
        if self.fallback_models:
            for fallback_model in self.fallback_models:
                profile = self.profile_manager.select_profile()
                if profile is None:
                    # 重置某些冷却中的配置
                    for p in self.profile_manager.profiles:
                        if p.failure_reason in (
                            FailoverReason.rate_limit.value,
                            FailoverReason.timeout.value,
                        ):
                            p.cooldown_until = 0.0
                    profile = self.profile_manager.select_profile()
                if profile is None:
                    continue
                
                api_client = OpenAI(
                    api_key=profile.api_key,
                    base_url=profile.base_url,
                )
                
                try:
                    self.total_attempts += 1
                    if self.simulated_failure:
                        self.simulated_failure.check_and_fire()
                    
                    result, updated = self._run_attempt(
                        api_client,
                        fallback_model,
                        system,
                        current_messages,
                        tools,
                        tool_handler,
                    )
                    
                    self.profile_manager.mark_success(profile)
                    self.total_successes += 1
                    return result, updated
                
                except Exception as exc:
                    reason = classify_failure(exc)
                    self.total_failures += 1
                    continue
        
        # 所有配置和备选模型都失败
        raise RuntimeError(
            f"All profiles and fallback models exhausted. "
            f"Tried {len(profiles_tried)} profiles, "
            f"{len(self.fallback_models)} fallback models."
        )
    
    def _run_attempt(
        self,
        api_client: OpenAI,
        model: str,
        system: str,
        messages: List[Dict],
        tools: Optional[List[Dict]],
        tool_handler: Optional[Callable],
    ) -> tuple[Any, List[Dict]]:
        """Layer 3: 标准工具调用循环 (OpenAI 格式)。"""
        current_messages = list(messages)
        iteration = 0
        
        while iteration < self.max_iterations:
            iteration += 1
            
            # OpenAI 格式：系统消息单独处理
            kwargs = {
                "model": model,
                "max_tokens": 4096,
                "messages": [{"role": "system", "content": system}] + current_messages,
            }
            if tools:
                kwargs["tools"] = tools
            
            response = api_client.chat.completions.create(**kwargs)
            
            # 获取 assistant 消息
            assistant_msg = response.choices[0].message
            current_messages.append({
                "role": "assistant",
                "content": assistant_msg.content,
                "tool_calls": assistant_msg.tool_calls,
            })
            
            # 检查 stop_reason
            finish_reason = response.choices[0].finish_reason
            
            if finish_reason == "stop":
                return response, current_messages
            
            elif finish_reason == "tool_calls":
                # 处理工具调用 - 每个工具结果作为独立的 tool 消息
                if assistant_msg.tool_calls:
                    for tc in assistant_msg.tool_calls:
                        if tool_handler:
                            # 修复：先将 JSON 字符串解析为 dict
                            args = json.loads(tc.function.arguments)
                            result = tool_handler(tc.function.name, args)
                        else:
                            result = f"Tool '{tc.function.name}' not implemented"
                        
                        # 添加单独的 tool 消息，content 必须是字符串
                        current_messages.append({
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": str(result),  # 确保是字符串
                        })
                continue
            
            else:
                # 其他 finish_reason 视为结束
                return response, current_messages
        
        raise RuntimeError(
            f"Tool-use loop exceeded {self.max_iterations} iterations"
        )
    
    def _compact_messages(
        self,
        messages: List[Dict],
        api_client: OpenAI,
    ) -> List[Dict]:
        """压缩消息历史以处理溢出。"""
        # Stage 1: 截断工具输出
        messages = self.guard._truncate_large_tool_results(messages)
        
        # Stage 2: LLM 摘要压缩
        messages = self.guard.compact_history(
            messages, api_client, self.model_id
        )
        
        return messages
    
    def get_stats(self) -> Dict[str, Any]:
        """获取弹性统计信息。"""
        return {
            "total_attempts": self.total_attempts,
            "total_successes": self.total_successes,
            "total_failures": self.total_failures,
            "total_compactions": self.total_compactions,
            "total_rotations": self.total_rotations,
            "max_iterations": self.max_iterations,
        }
    
    def reset_stats(self) -> None:
        """重置统计信息。"""
        self.total_attempts = 0
        self.total_successes = 0
        self.total_failures = 0
        self.total_compactions = 0
        self.total_rotations = 0

    # =========================================================================
    # 异步支持：用于 Gateway 调用
    # =========================================================================

    async def run_async(
        self,
        system: str,
        messages: List[Dict],
        tools: Optional[List[Dict]] = None,
        tool_handler: Optional[Callable[[str, Dict], str]] = None,
    ) -> tuple[Any, List[Dict]]:
        """异步执行三层重试洋葱。

        将同步的 run() 方法包装到线程池中执行，
        以支持 Gateway 的异步调用。

        Args:
            system: System prompt
            messages: 对话消息列表
            tools: 工具定义列表
            tool_handler: 工具调用处理器函数

        Returns:
            (response, updated_messages)

        Raises:
            RuntimeError: 所有配置和备选模型都失败
        """
        loop = asyncio.get_event_loop()
        
        # 在线程池中执行同步的 run() 方法
        return await loop.run_in_executor(
            None,
            lambda: self.run(
                system=system,
                messages=messages,
                tools=tools,
                tool_handler=tool_handler,
            )
        )

    async def run_with_fallback(
        self,
        system: str,
        messages: List[Dict],
        tools: Optional[List[Dict]] = None,
        tool_handler: Optional[Callable[[str, Dict], str]] = None,
    ) -> tuple[Any, List[Dict]]:
        """带降级的异步执行。

        如果 ResilienceRunner 不可用（未初始化），降级到普通调用。
        
        Args:
            system: System prompt
            messages: 对话消息列表
            tools: 工具定义列表
            tool_handler: 工具调用处理器函数

        Returns:
            (response, updated_messages)
        """
        try:
            return await self.run_async(
                system=system,
                messages=messages,
                tools=tools,
                tool_handler=tool_handler,
            )
        except Exception as exc:
            # 降级：直接调用，不经过 Resilience
            from eiClaw.client import get_client
            client = get_client()
            
            # 简单的单次调用（无容错）
            response = client.chat.completions.create(
                model=self.model_id,
                max_tokens=4096,
                messages=[{"role": "system", "content": system}] + messages,
            )
            return response, messages
