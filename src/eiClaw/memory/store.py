import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from eiClaw.config import get_config


class MemoryStore:
    """Two-layer memory: MEMORY.md (long-term) + daily JSONL logs.
    
    记忆存储采用两层结构：
    
    第一层：Evergreen Memory（长期记忆）
    - 来源：workspace/MEMORY.md
    - 特点：永久保存的重要信息
    - 分割方式：按段落分割成独立的 chunks
    
    第二层：Daily Memory（每日记忆）
    - 来源：workspace/memory/daily/YYYY-MM-DD.jsonl
    - 特点：按天存储的对话/事件记录
    - 格式：JSONL，每行包含 timestamp, category, content
    
    搜索采用混合策略，结合 TF-IDF 和向量搜索的优点。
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
        # 每日记忆的存储目录
        self.memory_dir = workspace_dir / "memory" / "daily"
        self.memory_dir.mkdir(parents=True, exist_ok=True)
    
    def write_memory(self, content: str, category: str = "general") -> str:
        """写入一条记忆到每日 JSONL 文件。
        
        记忆按天存储在对应的 JSONL 文件中。
        
        Args:
            content: 记忆内容
            category: 分类标签（如 "conversation", "fact", "preference"）
            
        Returns:
            操作结果字符串
        """
        # 获取当前日期作为文件名
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        path = self.memory_dir / f"{today}.jsonl"
        
        # 构建记忆条目
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "category": category,
            "content": content,
        }
        
        try:
            # 追加写入 JSONL 文件
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return f"Memory saved to {today}.jsonl ({category})"
        except Exception as exc:
            return f"Error writing memory: {exc}"
    
    def load_evergreen(self) -> str:
        """加载长期记忆。
        
        从 MEMORY.md 文件读取永久保存的信息。
        
        Returns:
            MEMORY.md 的完整内容，如果不存在返回空字符串
        """
        path = self.workspace_dir / "MEMORY.md"
        if not path.is_file():
            return ""
        try:
            return path.read_text(encoding="utf-8").strip()
        except Exception:
            return ""
        
    def _load_all_chunks(self) -> list[dict[str, str]]:
        """加载并分割所有记忆为 chunks（文本块）。
        
        将两层记忆来源分割成统一格式的文本块列表：
        - Evergreen: 按段落分割
        - Daily: 每个 JSONL 条目作为一个 chunk
        
        Returns:
            chunks 列表，每个元素包含:
            - path: 来源标识（如 "MEMORY.md" 或 "2024-01-15.jsonl [conversation]"）
            - text: 文本内容
        """
        chunks: list[dict[str, str]] = []

        # ===== 第一层：Evergreen Memory =====
        # 按段落分割（空行分隔）
        evergreen = self.load_evergreen()
        if evergreen:
            for para in evergreen.split("\n\n"):
                para = para.strip()
                if para:
                    chunks.append({"path": "MEMORY.md", "text": para})

        # ===== 第二层：Daily Memory =====
        # 遍历所有每日 JSONL 文件
        if self.memory_dir.is_dir():
            for jf in sorted(self.memory_dir.glob("*.jsonl")):
                try:
                    for line in jf.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        entry = json.loads(line)
                        text = entry.get("content", "")
                        if text:
                            # 构建来源标签
                            cat = entry.get("category", "")
                            label = f"{jf.name} [{cat}]" if cat else jf.name
                            chunks.append({"path": label, "text": text})
                except Exception:
                    continue
                    
        return chunks
    
    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """分词：将文本分割成词汇列表。
        
        处理规则：
        - 英文：转小写，提取字母数字组合
        - 中文：提取单个汉字
        - 过滤：去掉单字符（除非是中文单字）
        
        Args:
            text: 输入文本
            
        Returns:
            分词后的词汇列表
        """
        # 匹配英文单词和中文汉字
        tokens = re.findall(r"[a-z0-9\u4e00-\u9fff]+", text.lower())
        # 过滤：保留长度>1的英文词，或所有中文词
        return [t for t in tokens if len(t) > 1 or "\u4e00" <= t <= "\u9fff"]
    
    # ==================== TF-IDF 搜索 ====================
    
    def _tfidf_search(self, query: str, chunks: list[dict[str, str]], top_k: int = 10) -> list[dict[str, Any]]:
        """基于 TF-IDF 的关键词搜索。
        
        TF-IDF 是一种传统的文本检索算法：
        - TF (Term Frequency): 词在当前文档中出现的频率
        - IDF (Inverse Document Frequency): 词在整个语料库中的稀有程度
        
        计算过程：
        1. 对查询和所有文档分词
        2. 计算每个文档的 TF-IDF 向量
        3. 计算查询与各文档的余弦相似度
        4. 返回 top_k 个最相似的结果
        
        Args:
            query: 查询文本
            chunks: 待搜索的文本块列表
            top_k: 返回结果数量
            
        Returns:
            搜索结果列表，每个包含 path, score, snippet
        """
        # 1. 对查询分词
        query_tokens = self._tokenize(query)
        if not query_tokens:
            return []

        # 2. 对所有 chunks 分词
        chunk_tokens = [self._tokenize(c["text"]) for c in chunks]
        n = len(chunks)

        # 3. 计算 Document Frequency（词在多少个文档中出现）
        df: dict[str, int] = {}
        for tokens in chunk_tokens:
            for t in set(tokens):
                df[t] = df.get(t, 0) + 1

        # 4. TF-IDF 计算函数
        def tfidf(tokens: list[str]) -> dict[str, float]:
            """计算 TF-IDF 向量"""
            tf: dict[str, int] = {}
            for t in tokens:
                tf[t] = tf.get(t, 0) + 1
            # TF * (IDF + 1)，+1 防止 log(0)
            return {t: c * (math.log((n + 1) / (df.get(t, 0) + 1)) + 1) for t, c in tf.items()}

        # 5. 余弦相似度计算函数
        def cosine(a: dict[str, float], b: dict[str, float]) -> float:
            """计算两个向量的余弦相似度"""
            common = set(a) & set(b)
            if not common:
                return 0.0
            dot = sum(a[k] * b[k] for k in common)
            na = math.sqrt(sum(v * v for v in a.values()))
            nb = math.sqrt(sum(v * v for v in b.values()))
            return dot / (na * nb) if na and nb else 0.0

        # 6. 计算查询的 TF-IDF 向量
        qvec = tfidf(query_tokens)
        
        # 7. 计算每个 chunk 与查询的相似度
        scored = []
        for i, tokens in enumerate(chunk_tokens):
            if not tokens:
                continue
            score = cosine(qvec, tfidf(tokens))
            if score > 0.0:
                snippet = chunks[i]["text"]
                # 截断过长的摘要
                if len(snippet) > 200:
                    snippet = snippet[:200] + "..."
                scored.append({
                    "path": chunks[i]["path"],
                    "score": round(score, 4),
                    "snippet": snippet
                })

        # 8. 排序并返回 top_k
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]
    
    # ==================== 向量搜索（模拟） ====================
    
    @staticmethod
    def _hash_vector(text: str, dim: int = 64) -> list[float]:
        """生成模拟向量嵌入（基于哈希的随机投影）。
        
        这是一个简化的向量嵌入实现，不需要外部向量库。
        
        原理：
        1. 对文本分词
        2. 每个词计算一个 hash 值
        3. 使用 hash 值的每一位决定向量对应维度是 +1 还是 -1
        4. 最后归一化向量
        
        Args:
            text: 输入文本
            dim: 向量维度（默认 64）
            
        Returns:
            归一化的向量列表
        """
        tokens = MemoryStore._tokenize(text)
        vec = [0.0] * dim
        
        # 对每个词进行处理
        for token in tokens:
            h = hash(token)  # 获取词的 hash 值
            for i in range(dim):
                # 使用 hash 值的每一位决定方向
                bit = (h >> (i % 62)) & 1
                vec[i] += 1.0 if bit else -1.0
                
        # 归一化
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    @staticmethod
    def _vector_cosine(a: list[float], b: list[float]) -> float:
        """计算两个向量的余弦相似度。
        
        Args:
            a, b: 两个向量
            
        Returns:
            余弦相似度值（-1 到 1 之间）
        """
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(x * x for x in b))
        return dot / (na * nb) if na and nb else 0.0

    def _vector_search(self, query: str, chunks: list[dict[str, str]], top_k: int = 10) -> list[dict[str, Any]]:
        """基于模拟向量的相似度搜索。
        
        Args:
            query: 查询文本
            chunks: 待搜索的文本块列表
            top_k: 返回结果数量
            
        Returns:
            搜索结果列表
        """
        # 1. 计算查询的向量
        q_vec = self._hash_vector(query)
        
        # 2. 计算每个 chunk 的向量和相似度
        scored = []
        for chunk in chunks:
            c_vec = self._hash_vector(chunk["text"])
            score = self._vector_cosine(q_vec, c_vec)
            if score > 0.0:
                scored.append({"chunk": chunk, "score": score})
                
        # 3. 排序并返回 top_k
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
        """合并向量搜索和关键词搜索的结果。
        
        合并策略：
        1. 对于两种方法都返回的结果，累加分数
        2. 只被一种方法返回的结果，按对应权重计算分数
        3. 按最终分数排序
        
        Args:
            vector_results: 向量搜索结果
            keyword_results: 关键词搜索结果
            vector_weight: 向量结果权重（默认 70%）
            text_weight: 关键词结果权重（默认 30%）
            
        Returns:
            合并后的排序结果
        """
        merged: dict[str, dict[str, Any]] = {}
        
        # 1. 处理向量结果
        for r in vector_results:
            # 使用文本前 100 字符作为唯一标识
            key = r["chunk"]["text"][:100]
            merged[key] = {
                "chunk": r["chunk"],
                "score": r["score"] * vector_weight
            }
            
        # 2. 处理关键词结果（累加或新增）
        for r in keyword_results:
            key = r["chunk"]["text"][:100]
            if key in merged:
                # 已有结果，累加分数
                merged[key]["score"] += r["score"] * text_weight
            else:
                # 新结果，按权重计算
                merged[key] = {
                    "chunk": r["chunk"],
                    "score": r["score"] * text_weight
                }
                
        # 3. 转换为列表并排序
        result = list(merged.values())
        result.sort(key=lambda x: x["score"], reverse=True)
        return result
    
    def hybrid_search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """完整的混合搜索流程。
        
        搜索流程：
        1. 加载所有记忆 chunks
        2. 并行执行 TF-IDF 和向量搜索
        3. 合并结果（权重：向量 70%，关键词 30%）
        4. 格式化输出并返回 top_k
        
        Args:
            query: 用户查询
            top_k: 返回结果数量
            
        Returns:
            搜索结果列表，每项包含 path, score, snippet
        """
        # 1. 加载所有 chunks
        chunks = self._load_all_chunks()
        if not chunks:
            return []

        # 2. 执行两种搜索
        keyword_results = self._tfidf_search(query, chunks, top_k=10)
        vector_results = self._vector_search(query, chunks, top_k=10)

        # 3. 统一格式
        keyword_formatted = [
            {"chunk": {"path": r["path"], "text": r["snippet"]}, "score": r["score"]}
            for r in keyword_results
        ]

        # 4. 合并结果
        merged = self._merge_hybrid_results(vector_results, keyword_formatted)

        # 5. 格式化输出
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
        return result

    def get_stats(self) -> dict[str, Any]:
        """获取记忆系统统计信息。
        
        Returns:
            包含以下字段的字典：
            - evergreen_chars: 长期记忆字符数
            - daily_files: 每日记忆文件数
            - daily_entries: 每日记忆条目总数
        """
        evergreen = self.load_evergreen()
        daily_files = list(self.memory_dir.glob("*.jsonl")) if self.memory_dir.is_dir() else []
        
        # 统计所有文件的总条目数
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
            "daily_files": len(daily_files),
            "daily_entries": total_entries
        }


# ==================== 全局单例 ====================

# 全局记忆存储实例
_memory_store: Optional[MemoryStore] = None

def get_memory_store() -> MemoryStore:
    """获取全局记忆存储实例（单例模式）。
    
    Returns:
        全局 MemoryStore 实例
    """
    global _memory_store
    if _memory_store is None:
        _memory_store = MemoryStore()
    return _memory_store
