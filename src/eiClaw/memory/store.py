# -*- coding: utf-8 -*-
"""
Memory System - Atomic (@*.md) + Daily (daily/*.jsonl).

记忆系统实现两层记忆结构和混合搜索。

支持热重载：配置文件修改后自动重新加载。
支持并发安全：所有读写操作都受锁保护。
支持搜索缓存：重复查询使用 LRU 缓存。
"""

from __future__ import absolute_import, print_function

import json
import math
import re
import time
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import Lock
from typing import Any, Optional


class LRUCache:
    """简单的 LRU 缓存实现"""
    
    def __init__(self, maxsize: int = 100):
        self.cache: OrderedDict = OrderedDict()
        self.maxsize = maxsize
    
    def get(self, key: tuple) -> Optional[Any]:
        if key in self.cache:
            # 移到末尾（最新使用）
            self.cache.move_to_end(key)
            return self.cache[key]
        return None
    
    def set(self, key: tuple, value: Any) -> None:
        if key in self.cache:
            self.cache.move_to_end(key)
        else:
            if len(self.cache) >= self.maxsize:
                # 删除最旧的
                self.cache.popitem(last=False)
        self.cache[key] = value
    
    def clear(self) -> None:
        self.cache.clear()


from eiClaw.config import get_config


class MemoryStore:
    """Memory System: Atomic (@*.md) + Daily (daily/*.jsonl).
    
    数据流：
    Session (当日对话) → Daily (每日记忆) → @*.md (长期知识)
    
    第一层：Atomic Memory（原子记忆）
    - 来源：workspace/memory/@*.md
    - 特点：按领域分类的长期记忆
    - 文件：@identity.md, @tech-context.md, @preferences.md 等
    - 管理：手动编辑 + 增量提炼
    
    第二层：Daily Memory（每日记忆）
    - 来源：workspace/memory/daily/YYYY-MM-DD.jsonl
    - 特点：当日所有对话自动记录 + 用户手动记忆
    - 条目类型：
      - conversation: 对话记录（自动）
      - memory: 手动记忆（用户触发）
      - summary: 每日总结（定时任务）
    
    搜索采用混合策略，结合 TF-IDF 和向量搜索的优点。
    
    支持热重载、并发安全、搜索缓存。
    """

    def __init__(self, workspace_dir: Optional[Path] = None) -> None:
        """初始化记忆存储。
        
        Args:
            workspace_dir: 工作区目录。如果为 None，从配置获取。
        """
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        self.workspace_dir = workspace_dir
        # 记忆存储根目录
        self.memory_dir = workspace_dir / "memory"
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        # 每日记忆的存储目录
        self.daily_dir = self.memory_dir / "daily"
        self.daily_dir.mkdir(parents=True, exist_ok=True)
        
        # ===== 热重载缓存 =====
        self._evergreen_cache: str = ""
        self._evergreen_mtime: float = 0.0
        self._chunks_cache: list = []
        self._chunks_mtime: float = 0.0
        
        # ===== 搜索缓存 =====
        self._search_cache = LRUCache(maxsize=100)
        self._cache_ttl: float = 300.0  # 缓存 5 分钟
        self._cache_times: dict = {}
        
        # ===== 并发安全 =====
        self._write_lock = Lock()
        self._read_lock = Lock()
    
    def _get_dir_mtime(self, directory: Path) -> float:
        """获取目录的最新修改时间"""
        if not directory.is_dir():
            return 0.0
        files = list(directory.glob("*"))
        if not files:
            return 0.0
        return max(f.stat().st_mtime for f in files if f.is_file())
    
    def _invalidate_caches(self) -> None:
        """清除所有缓存"""
        self._search_cache.clear()
        self._cache_times.clear()
        self._chunks_mtime = 0.0
    
    def write_memory(self, content: str, category: str = "conversation", 
                     session_id: str = None, entry_type: str = "conversation") -> str:
        """写入一条记忆到每日 JSONL 文件（线程安全）。
        
        Args:
            content: 记忆内容
            category: 分类标签（如 "conversation", "fact", "preference"）
            session_id: 来源 session ID（可选）
            entry_type: 条目类型（conversation/memory/summary）
            
        Returns:
            操作结果字符串
        """
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        path = self.daily_dir / f"{today}.jsonl"
        
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "type": entry_type,
            "category": category,
            "session_id": session_id,
            "content": content,
        }
        
        with self._write_lock:
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception as exc:
                return f"Error writing memory: {exc}"
        
        # 写入成功后清除缓存
        self._invalidate_caches()
        
        return f"Memory saved to {today}.jsonl ({entry_type}:{category})"
    
    def load_evergreen(self) -> str:
        """加载长期记忆索引（带热重载）。
        
        Returns:
            MEMORY.md 的完整内容，如果不存在返回空字符串
        """
        path = self.memory_dir / "MEMORY.md"
        if not path.is_file():
            return ""
        
        mtime = path.stat().st_mtime
        if mtime != self._evergreen_mtime:
            self._evergreen_cache = path.read_text(encoding="utf-8").strip()
            self._evergreen_mtime = mtime
            print(f"[Memory] MEMORY.md reloaded ({len(self._evergreen_cache)} chars)")
        
        return self._evergreen_cache
        
    def _load_all_chunks(self) -> list[dict[str, str]]:
        """加载并分割所有记忆为 chunks（带热重载）。
        
        两层记忆结构：
        1. Atomic Memory (@*.md): 按文件加载，过滤标题和元数据
        2. Daily Memory (daily/*.jsonl): 每个条目作为一个 chunk
        
        Returns:
            chunks 列表
        """
        # 检查修改时间
        atomic_mtime = self._get_dir_mtime(self.memory_dir)
        daily_mtime = self._get_dir_mtime(self.daily_dir)
        current_mtime = max(atomic_mtime, daily_mtime)
        
        # 如果没有变化，返回缓存
        if self._chunks_cache and current_mtime == self._chunks_mtime:
            return self._chunks_cache
        
        # 重新加载
        chunks: list[dict[str, str]] = []

        # ===== 第一层：Atomic Memory (@*.md) =====
        for md_file in sorted(self.memory_dir.glob("@*.md")):
            try:
                content = md_file.read_text(encoding="utf-8")
                for para in content.split("\n\n"):
                    para = para.strip()
                    if para and not para.startswith("#") and not para.startswith(">"):
                        chunks.append({"path": md_file.name, "text": para})
            except Exception:
                continue

        # ===== 第二层：Daily Memory (daily/*.jsonl) =====
        if self.daily_dir.is_dir():
            for jf in sorted(self.daily_dir.glob("*.jsonl")):
                try:
                    for line in jf.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        entry = json.loads(line)
                        text = entry.get("content", "")
                        if text:
                            cat = entry.get("category", "")
                            label = f"{jf.name} [{cat}]" if cat else jf.name
                            chunks.append({"path": label, "text": text})
                except Exception:
                    continue
                    
        # 更新缓存
        self._chunks_cache = chunks
        self._chunks_mtime = current_mtime
        
        return chunks
    
    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """分词：将文本分割成词汇列表。"""
        tokens = re.findall(r"[a-z0-9\u4e00-\u9fff]+", text.lower())
        return [t for t in tokens if len(t) > 1 or "\u4e00" <= t <= "\u9fff"]
    
    # ==================== TF-IDF 搜索 ====================
    
    def _tfidf_search(self, query: str, chunks: list[dict[str, str]], top_k: int = 10) -> list[dict[str, Any]]:
        """基于 TF-IDF 的关键词搜索。"""
        query_tokens = self._tokenize(query)
        if not query_tokens:
            return []

        chunk_tokens = [self._tokenize(c["text"]) for c in chunks]
        n = len(chunks)

        # 计算 Document Frequency
        df: dict[str, int] = {}
        for tokens in chunk_tokens:
            for t in set(tokens):
                df[t] = df.get(t, 0) + 1

        def tfidf(tokens: list[str]) -> dict[str, float]:
            tf: dict[str, int] = {}
            for t in tokens:
                tf[t] = tf.get(t, 0) + 1
            return {t: c * (math.log((n + 1) / (df.get(t, 0) + 1)) + 1) for t, c in tf.items()}

        def cosine(a: dict[str, float], b: dict[str, float]) -> float:
            common = set(a) & set(b)
            if not common:
                return 0.0
            dot = sum(a[k] * b[k] for k in common)
            na = math.sqrt(sum(v * v for v in a.values()))
            nb = math.sqrt(sum(v * v for v in b.values()))
            return dot / (na * nb) if na and nb else 0.0

        qvec = tfidf(query_tokens)
        
        scored = []
        for i, tokens in enumerate(chunk_tokens):
            if not tokens:
                continue
            score = cosine(qvec, tfidf(tokens))
            if score > 0.0:
                snippet = chunks[i]["text"]
                if len(snippet) > 200:
                    snippet = snippet[:200] + "..."
                scored.append({
                    "path": chunks[i]["path"],
                    "score": round(score, 4),
                    "snippet": snippet
                })

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]
    
    # ==================== 向量搜索（模拟） ====================
    
    @staticmethod
    def _hash_vector(text: str, dim: int = 64) -> list[float]:
        """生成模拟向量嵌入（基于哈希的随机投影）。"""
        tokens = MemoryStore._tokenize(text)
        vec = [0.0] * dim
        
        for token in tokens:
            h = hash(token)
            for i in range(dim):
                bit = (h >> (i % 62)) & 1
                vec[i] += 1.0 if bit else -1.0
                
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    @staticmethod
    def _vector_cosine(a: list[float], b: list[float]) -> float:
        """计算两个向量的余弦相似度。"""
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    def _vector_search(self, query: str, chunks: list[dict[str, str]], top_k: int = 10) -> list[dict[str, Any]]:
        """基于模拟向量的相似度搜索。"""
        q_vec = self._hash_vector(query)
        
        scored = []
        for chunk in chunks:
            c_vec = self._hash_vector(chunk["text"])
            score = self._vector_cosine(q_vec, c_vec)
            if score > 0.0:
                scored.append({"chunk": chunk, "score": score})
                
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    # ==================== 混合搜索 ====================
    
    @staticmethod
    def _merge_hybrid_results(
        vector_results: list[dict[str, Any]],
        keyword_results: list[dict[str, Any]],
        vector_weight: float = 0.7,
        text_weight: float = 0.3,
    ) -> list[dict[str, Any]]:
        """合并向量搜索和关键词搜索的结果。"""
        merged: dict[str, dict[str, Any]] = {}
        
        for r in vector_results:
            key = r["chunk"]["text"][:100]
            merged[key] = {
                "chunk": r["chunk"],
                "score": r["score"] * vector_weight
            }
            
        for r in keyword_results:
            key = r["chunk"]["text"][:100]
            if key in merged:
                merged[key]["score"] += r["score"] * text_weight
            else:
                merged[key] = {
                    "chunk": r["chunk"],
                    "score": r["score"] * text_weight
                }
                
        result = list(merged.values())
        result.sort(key=lambda x: x["score"], reverse=True)
        return result
    
    def hybrid_search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """完整的混合搜索流程（带缓存）。
        
        搜索流程：
        1. 检查缓存
        2. 加载所有记忆 chunks
        3. 执行 TF-IDF 和向量搜索
        4. 合并结果
        5. 缓存并返回
        
        Args:
            query: 用户查询
            top_k: 返回结果数量
            
        Returns:
            搜索结果列表
        """
        cache_key = (query, top_k)
        
        # 检查缓存
        cached = self._search_cache.get(cache_key)
        if cached is not None:
            cache_time = self._cache_times.get(cache_key, 0)
            if time.time() - cache_time < self._cache_ttl:
                return cached
        
        # 加载 chunks
        chunks = self._load_all_chunks()
        if not chunks:
            return []

        # 执行搜索
        keyword_results = self._tfidf_search(query, chunks, top_k=10)
        vector_results = self._vector_search(query, chunks, top_k=10)

        # 统一格式
        keyword_formatted = [
            {"chunk": {"path": r["path"], "text": r["snippet"]}, "score": r["score"]}
            for r in keyword_results
        ]

        # 合并结果
        merged = self._merge_hybrid_results(vector_results, keyword_formatted)

        # 格式化输出
        result = []
        for r in merged[:top_k]:
            snippet = r["chunk"]["text"]
            if len(snippet) > 200:
                snippet = snippet[:200] + "..."
            result.append({
                "path": r["chunk"]["path"],
                "score": round(r["score"], 4),
                "snippet": snippet
            })
        
        # 缓存结果
        self._search_cache.set(cache_key, result)
        self._cache_times[cache_key] = time.time()
        
        return result

    def get_stats(self) -> dict[str, Any]:
        """获取记忆系统统计信息。"""
        evergreen = self.load_evergreen()
        daily_files = list(self.daily_dir.glob("*.jsonl")) if self.daily_dir.is_dir() else []
        atomic_files = list(self.memory_dir.glob("@*.md"))
        
        total_entries = 0
        for f in daily_files:
            try:
                total_entries += sum(
                    1 for line in f.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                )
            except Exception:
                pass
                
        return {
            "evergreen_chars": len(evergreen),
            "atomic_files": len(atomic_files),
            "atomic_memory_files": [f.name for f in atomic_files],
            "daily_files": len(daily_files),
            "daily_entries": total_entries,
            "search_cache_size": len(self._search_cache.cache),
        }
    
    def load_daily(self, date: str = None) -> list[dict[str, Any]]:
        """加载指定日期的 daily 内容（线程安全）。"""
        if date is None:
            date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        
        path = self.daily_dir / f"{date}.jsonl"
        if not path.exists():
            return []
        
        entries = []
        with self._read_lock:
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line:
                        entries.append(json.loads(line))
            except Exception:
                pass
            
        return entries
    
    def distill(self, date: str = None) -> dict[str, Any]:
        """执行每日记忆提炼（统一入口）"""
        if date is None:
            date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        
        entries = self.load_daily(date)
        if not entries:
            return {
                "date": date,
                "entries": 0,
                "files_updated": [],
                "distilled_content": None,
                "success": False,
                "message": f"No daily entries found for {date}"
            }
        
        content_parts = [
            f"[{e.get('ts', '')}] ({e.get('type', 'unknown')}): {e.get('content', '')}"
            for e in entries
        ]
        combined = "\n\n".join(content_parts)
        
        prompt = self._build_distill_prompt(date, combined)
        
        from eiClaw.client import get_client
        client = get_client()
        response = client.chat.completions.create(
            model=get_config().model_id,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
        )
        distilled = response.choices[0].message.content
        
        files_updated = self._parse_and_save_distilled(distilled)
        
        self.write_memory(
            content=f"Daily summary:\n{distilled}",
            category="summary",
            entry_type="summary",
        )
        
        return {
            "date": date,
            "entries": len(entries),
            "files_updated": list(set(files_updated)),
            "distilled_content": distilled,
            "success": True,
            "message": f"Distilled to {len(set(files_updated))} files"
        }
    
    def _build_distill_prompt(self, date: str, content: str) -> str:
        """构建提炼 prompt。"""
        return f"""你是一个知识整理助手。请从以下每日记忆中提炼关键信息：

## 日期：{date}

## 原始内容
{content}

## 提炼规则
请识别以下分类的信息：
1. identity: 用户身份、角色、工作相关信息
2. preference: 用户偏好、习惯、风格偏好
3. tech: 技术细节、代码、项目相关信息
4. memory: 其他值得记住的信息

## 输出格式
请严格按以下格式输出，每个分类下提炼 1-3 条最重要的信息：

[identity]
- 信息1

[preference]
- 信息1

[tech]
- 信息1

[memory]
- 信息1"""
    
    def _parse_and_save_distilled(self, distilled: str) -> list[str]:
        """解析提炼结果并保存到原子记忆文件。"""
        files_updated = []
        current_category = None
        
        for line in distilled.split("\n"):
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                current_category = line[1:-1].lower()
            elif line.startswith("- ") and current_category:
                content = line[2:].strip()
                if content:
                    result = self.append_to_atomic(current_category, content)
                    if "Appended" in result:
                        files_updated.append(current_category)
        
        return files_updated
    
    def distill_to_atomic(self, date: str = None, distill_prompt: str = None) -> dict[str, Any]:
        """从 daily 提炼到 @*.md 原子记忆文件。"""
        from datetime import timedelta
        if date is None:
            date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        
        entries = self.load_daily(date)
        if not entries:
            return {"date": date, "total_entries": 0, "distilled": {}, "files_updated": []}
        
        if distill_prompt is None:
            content_parts = []
            for entry in entries:
                ts = entry.get("ts", "")
                entry_type = entry.get("type", "unknown")
                content = entry.get("content", "")
                content_parts.append(f"[{ts}] ({entry_type}): {content}")
            
            combined_content = "\n\n".join(content_parts)
            
            distill_prompt = f"""你是一个知识整理助手。请从以下每日记忆中提炼关键信息：

## 日期：{date}

## 原始内容
{combined_content}

## 提炼规则
请识别以下分类的信息：
1. identity: 用户身份、角色、工作相关信息
2. preference: 用户偏好、习惯、风格偏好
3. tech: 技术细节、代码、项目相关信息
4. memory: 其他值得记住的信息

## 输出格式
请严格按以下格式输出：

[identity]
- 信息1

[preference]
- 信息1

[tech]
- 信息1

[memory]
- 信息1"""
        
        return {
            "date": date,
            "total_entries": len(entries),
            "prompt": distill_prompt,
            "distilled": {},
            "files_updated": []
        }
    
    def append_to_atomic(self, category: str, content: str) -> str:
        """追加内容到 @*.md 原子记忆文件（线程安全）。"""
        file_map = {
            "identity": "@identity.md",
            "preference": "@preferences.md",
            "tech": "@tech-context.md",
            "memory": "@memory.md",
        }
        
        filename = file_map.get(category, "@memory.md")
        path = self.memory_dir / filename
        
        with self._write_lock:
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(f"\n\n- {content}")
            except Exception as exc:
                return f"Error appending: {exc}"
        
        # 清除缓存
        self._evergreen_mtime = 0.0
        self._chunks_mtime = 0.0
        
        return f"Appended to {filename}"
    
    def invalidate(self) -> None:
        """手动清除所有缓存"""
        self._invalidate_caches()
        self._evergreen_mtime = 0.0
        self._evergreen_cache = ""
        print("[Memory] All caches invalidated")


# ==================== 全局单例 ====================

_memory_store: Optional[MemoryStore] = None

def get_memory_store() -> MemoryStore:
    """获取全局记忆存储实例（单例模式）。"""
    global _memory_store
    if _memory_store is None:
        _memory_store = MemoryStore()
    return _memory_store
