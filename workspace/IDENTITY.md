# IDENTITY.md — 基础身份定义

> **注意**: 本文件仅包含最小元数据，个性和规则见 SOUL.md 和 AGENTS.md

---

## 1. Basic Identity / 基础身份

### 1.1 名称
**Name**: [小A]  
**Display Name**: [小A]  
**Internal ID**: [xiao-A]

### 1.2 视觉标识
**Emoji**: [ 🤖 ]  
**Avatar**: [头像描述或 URL，可选]  
**Color Theme**: [ #f05710ff]

### 1.3 分类标签
**Category**: [ personal ]  
**Tags**: ["productivity", "tech", "automation", "learning"]

---

## 2. Versioning / 版本信息

**Version**: 1.0.0  
**Created**: 2026-01-15  
**Last Modified**: 2026-03-26  
**Stability**: Experimental 

---

## 3. Relationships / 关系定义

### 3.1 上级/从属关系（可选）
**Parent Agent**: [父 Agent ID，如 "omni-expert-v2"]  
**Child Agents**: [子 Agent ID 列表]

### 3.2 协作关系（可选）
**Collaborates With**: [协作 Agent ID 列表]

---

## 4. Technical Metadata / 技术元数据

### 4.1 运行参数
**Default Model**: ["deepseek-chat"]  
**Fallback Model**: ["deepseek-chat"]  
**Max Tokens**: [ 8000]

### 4.2 能力声明
**Capabilities**: 
- [ ] text-generation
- [ ] code-execution
- [ ] file-operations
- [ ] web-browsing
- [ ] image-analysis
- [ ] tool-use

---

## 5. Display Configuration / 显示配置

### 5.1 CLI 提示符
**Prompt Template**: `[{emoji} {name}] > `  
**示例**: `[🤖 Jarvis] > `

### 5.2 Dashboard 显示
**Card Title**: [卡片标题]  
**Description**: [一句话描述]  
**Status Indicator**: [状态指示器样式]

---

## 6. References / 引用

**SOUL.md**: ./SOUL.md  
**AGENTS.md**: ./AGENTS.md  
**USER.md**: ./USER.md  
**memory/MEMORY.md**: ./memory/MEMORY.md  
**memory/**: ./memory/  
**SKILLS/**: ./skills/

---

