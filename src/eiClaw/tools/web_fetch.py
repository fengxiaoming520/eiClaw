"""Web fetch tool for fetching web pages and extracting content."""

import os
import re
import html
import urllib.request
import urllib.error
from typing import Optional

from eiClaw.tools.registry import ToolRegistry


# 完整的浏览器请求头 - 模拟真实浏览器
DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

DEFAULT_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "Accept-Encoding": "gzip, deflate",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
}


def get_proxy() -> Optional[dict]:
    """从环境变量获取代理配置"""
    http_proxy = os.getenv("HTTP_PROXY") or os.getenv("http_proxy")
    https_proxy = os.getenv("HTTPS_PROXY") or os.getenv("https_proxy")
    
    if http_proxy or https_proxy:
        proxy_dict = {}
        if http_proxy:
            proxy_dict["http"] = http_proxy
        if https_proxy:
            proxy_dict["https"] = https_proxy
        return proxy_dict
    return None


def _fetch_with_proxy(url: str, headers: dict, timeout: int, proxy: Optional[dict] = None) -> str:
    """使用指定代理获取页面"""
    proxy_handler = None
    if proxy:
        proxy_handler = urllib.request.ProxyHandler(proxy)
    
    if proxy_handler:
        opener = urllib.request.build_opener(proxy_handler)
    else:
        opener = urllib.request.build_opener()
    
    request = urllib.request.Request(url, headers=headers)
    
    with opener.open(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def tool_web_fetch(
    registry: ToolRegistry,
    url: str,
    extractMode: str = "text",
    maxChars: int = 8000,
    timeout: int = 30
) -> str:
    """Fetch a web page and extract its content.
    
    Args:
        registry: The tool registry instance
        url: The URL to fetch
        extractMode: How to extract content:
            - 'text': plain text using BeautifulSoup
            - 'markdown': preserve basic HTML formatting
            - 'search_results': extract structured search results
        maxChars: Maximum characters to return
        timeout: Request timeout in seconds
    
    Returns:
        The extracted content or error message
    """
    # 获取代理配置
    proxy = get_proxy()
    
    # 尝试使用代理
    html_content = None
    last_error = None
    
    if proxy:
        try:
            html_content = _fetch_with_proxy(url, DEFAULT_HEADERS, timeout, proxy)
        except Exception as e:
            last_error = str(e)
            # 代理失败，记录错误
    
    # 如果代理失败，尝试直连
    if html_content is None:
        try:
            html_content = _fetch_with_proxy(url, DEFAULT_HEADERS, timeout, None)
        except Exception as e:
            last_error = str(e)
    
    # 如果仍然失败，返回错误
    if html_content is None:
        if "timed out" in last_error.lower():
            return f"Error: 请求超时 - {last_error}"
        elif "connection" in last_error.lower():
            return f"Error: 连接失败 - {last_error}"
        else:
            return f"Error: 网络请求失败 - {last_error}"
    
    # 提取内容
    try:
        if extractMode == "search_results":
            content = extract_search_results(html_content)
        elif extractMode == "markdown":
            # 保留格式 - 只移除 script/style
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html_content, 'html.parser')
                for tag in soup(['script', 'style']):
                    tag.decompose()
                content = str(soup)
            except ImportError:
                content = re.sub(r'<script[^>]*>.*?</script>', '', html_content, flags=re.DOTALL | re.IGNORECASE)
                content = re.sub(r'<style[^>]*>.*?</style>', '', content, flags=re.DOTALL | re.IGNORECASE)
        else:
            # text 模式 - 使用 BeautifulSoup
            content = strip_html_tags(html_content)
    except Exception as e:
        return f"Error: 解析内容失败 - {str(e)}"
    
    # 截断
    if len(content) > maxChars:
        content = content[:maxChars] + f"\n\n... [truncated, {len(content)} total chars]"
    
    return content


def strip_html_tags(html_content: str) -> str:
    """使用 BeautifulSoup 提取纯文本"""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        # 如果没有 bs4，回退到正则
        return _strip_html_tags_regex(html_content)
    
    soup = BeautifulSoup(html_content, 'html.parser')
    
    # 移除 script 和 style 标签
    for tag in soup(['script', 'style']):
        tag.decompose()
    
    # 获取文本
    text = soup.get_text()
    
    # 清理空白字符：分割每行，去除首尾空格，去除空行
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            lines.append(line)
    
    # 用单个空格连接
    text = ' '.join(lines)
    
    return text


def _strip_html_tags_regex(html_content: str) -> str:
    """备用：使用正则表达式提取纯文本（当没有 bs4 时使用）"""
    # 移除 script 和 style 标签及其内容
    text = re.sub(r'<script[^>]*>.*?</script>', '', html_content, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL | re.IGNORECASE)
    # 移除所有 HTML 标签
    text = re.sub(r'<[^>]+>', ' ', text)
    # 解码 HTML 实体
    text = html.unescape(text)
    # 合并多余空白
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def extract_search_results(html_content: str, max_results: int = 10) -> str:
    """提取搜索结果（标题+链接+摘要）"""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return "Error: beautifulsoup4 未安装，无法提取搜索结果。请运行: pip install beautifulsoup4"
    
    soup = BeautifulSoup(html_content, 'html.parser')
    results = []
    
    # DuckDuckGo Lite 结果选择器
    result_links = soup.select('a.result__a')
    
    for i, link in enumerate(result_links[:max_results], 1):
        title = link.get_text(strip=True)
        href = link.get('href', '')
        
        # 获取摘要 - 查找相邻的 result__snippet
        snippet_elem = link.find_next_sibling('a', class_='result__snippet')
        snippet = snippet_elem.get_text(strip=True) if snippet_elem else ''
        
        results.append(f"{i}. {title}\n   链接: {href}\n   摘要: {snippet}")
    
    return '\n\n'.join(results) if results else '未找到搜索结果'


def register_web_fetch_tools(registry: ToolRegistry) -> None:
    """Register web fetch tools to the registry."""
    registry.register(
        "web_fetch",
        lambda **kwargs: tool_web_fetch(registry, **kwargs),
        "Fetch a web page and extract its text content. Use this to access URLs and get their content.",
        {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL to fetch. Must be a valid HTTP/HTTPS URL."
                },
                "extractMode": {
                    "type": "string",
                    "enum": ["text", "markdown", "search_results"],
                    "description": "How to extract content: 'text' (plain text), 'markdown' (preserve formatting), or 'search_results' (structured results for search engines)."
                },
                "maxChars": {
                    "type": "integer",
                    "description": "Maximum number of characters to return. Default is 8000."
                },
                "timeout": {
                    "type": "integer",
                    "description": "Request timeout in seconds. Default is 30."
                }
            },
            "required": ["url"]
        }
    )