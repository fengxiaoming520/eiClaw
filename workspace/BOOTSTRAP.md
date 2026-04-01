# BOOTSTRAP.md — eiClaw 系统启动配置

> **项目**: eiClaw (消息推送系统)  
> **技术栈**: Python  
> **最后更新**: 2026-04-01  
> **警告**: 本文件影响 Agent 核心行为，修改前请备份

---

## 1. Resource Limits / 资源限制

### 1.1 Token 预算管理
```yaml
token_budget:
  total_limit: 8192              # DeepSeek 标准上下文
  reserved_for_output: 2048      # 保留给输出
  reserved_for_tools: 1024       # 保留给工具调用
  effective_input: 5120          # 实际可用输入
  
  # 文件加载限制
  max_file_tokens: 4096          # 单个文件最大 token
  max_total_files: 5              # 最大同时加载文件数
  
  # 动态调整
  compression_threshold: 0.7      # 超过 70% 触发压缩
  summary_trigger: 0.8            # 超过 80% 触发总结
```

### 1.2 计算资源
```yaml
compute:
  max_tool_calls_per_turn: 10   # 每轮最大工具调用
  max_execution_time: 300        # 单次执行超时（秒）
  max_concurrent_lanes: 4         # 最大并发 Lane
  enable_caching: true            # 启用响应缓存
```

---

## 2. File Loading Strategy / 文件加载策略

### 2.1 核心文件（必须加载）
```yaml
core_files:
  - path: IDENTITY.md
    priority: critical
    inject_position: system_start
    
  - path: SOUL.md
    priority: high
    inject_position: after_identity
    
  - path: AGENTS.md
    priority: high
    inject_position: after_soul
    
  - path: USER.md
    priority: high
    inject_position: after_agents
    
  - path: TOOLS.md
    priority: medium
    inject_position: after_user
```

### 2.2 记忆文件（按需加载）
```yaml
memory_files:
  index: memory/MEMORY.md         # 记忆索引
  strategy: selective            # 加载策略: full / selective / lazy
  
  selective_config:
    auto_load_patterns:           # 自动加载匹配（每会话必读）
      - "@identity.md"            # 用户身份
      - "@tech-context.md"       # 技术上下文
      
    context_load_patterns:        # 上下文相关加载
      - "@preferences.md"        # 交互偏好
      
    dynamic_load_triggers:        # 动态加载触发词
      "技术栈": "@tech-context.md"
      "项目": "@tech-context.md"
      "偏好": "@preferences.md"
      "称呼": "@identity.md"
```

### 2.3 工具配置（条件加载）
```yaml
tool_profiles:
  default: messaging              # 默认安全配置
  
  escalation_rules:              # 权限提升规则
    - trigger: file_write
      requires_confirmation: true
      max_file_size: 1MB
      
    - trigger: code_execution
      requires_confirmation: true
      sandbox: isolated
      timeout: 60
      
    - trigger: network_request
      allowlist_domains: 
        - "*.openclaw.dev"
        - "api.github.com"
      blocklist_patterns:
        - "*internal*"
        - "*admin*"
```

---

## 3. Initialization Sequence / 初始化序列

### 3.1 启动阶段
```yaml
boot_sequence:
  phase_1_system:
    - load_bootstrap_config       # 加载本配置
    - initialize_tokenizer        # 初始化分词器
    - setup_sandbox               # 设置安全沙箱
    
  phase_2_identity:
    - load_identity_md            # 加载身份
    - validate_identity           # 验证身份完整性
    - setup_display               # 配置 CLI/Dashboard 显示
    
  phase_3_persona:
    - load_soul_md                # 加载个性
    - calibrate_tone              # 校准语气
    - initialize_memory_index     # 初始化记忆索引
    
  phase_4_capabilities:
    - load_agents_md              # 加载规则
    - register_tools              # 注册工具
    - setup_channels              # 初始化通道
    
  phase_5_ready:
    - health_check                # 健康检查
    - send_ready_signal           # 发送就绪信号
    - log_startup_telemetry       # 记录启动遥测
```

### 3.2 错误恢复
```yaml
error_handling:
  on_identity_missing:           # IDENTITY.md 缺失
    action: fallback_to_default
    default_identity: "generic-assistant"
    
  on_soul_corrupted:             # SOUL.md 损坏
    action: load_backup
    backup_path: ".backups/soul.md.bak"
    
  on_token_overflow:             # Token 超限
    action: progressive_pruning
    prune_order: ["history", "examples", "metadata"]
```

---

## 4. Security Sandbox / 安全沙箱

### 4.1 文件系统隔离
```yaml
filesystem:
  root_jail: ~/.openclaw/sandbox  # 根目录限制
  allow_write_paths:
    - ~/.openclaw/workspace
    - ~/.openclaw/memory
    - /tmp/openclaw
    
  deny_access_paths:
    - ~/.ssh
    - ~/.aws
    - /etc/passwd
    - /proc/*
    
  max_file_size: 10MB
  max_total_size: 1GB
```

### 4.2 网络隔离
```yaml
network:
  mode: restricted               # restricted / proxy / full
  
  restricted_config:
    allow_dns_resolution: true
    allow_outbound_https: true
    block_private_ips: true      # 禁止访问内网 IP
    max_connections_per_minute: 60
```

### 4.3 执行隔离
```yaml
execution:
  shell_access: false          # 默认禁止 shell
  allowed_binaries:              # 允许执行的程序
    - python
    - python3
    - pip
    - git
    
  blocked_patterns:             # 禁止的命令模式
    - "rm -rf /"
    - "curl .* | sh"
    - "eval\\("
    - "exec\\("
```

---

## 5. Performance Tuning / 性能调优

### 5.1 缓存策略
```yaml
caching:
  enable_response_cache: true
  cache_ttl: 3600               # 缓存有效期（秒）
  
  cache_key_factors:            # 缓存键构成
    - user_id
    - session_id
    - message_hash
    - tool_context_hash
    
  invalidate_on:
    - file_change
    - tool_update
    - explicit_clear_command
```

### 5.2 压缩策略
```yaml
compression:
  algorithm: smart_summary      # smart_summary / truncation / semantic
  
  smart_summary_config:
    preserve_sections:           # 保留的关键部分
      - "Core Identity"
      - "Safety Rules"
      - "Active Tasks"
      
    compress_sections:         # 可压缩的部分
      - "Historical Examples"
      - "Completed Tasks"
      - "Verbose Explanations"
```

---

## 6. Observability / 可观测性

### 6.1 日志配置
```yaml
logging:
  level: info                   # debug / info / warn / error
  destinations:
    - file: ~/.openclaw/logs/agent.log
    - stderr: true
    - dashboard: true
    
  sensitive_redaction: true     # 脱敏敏感信息
  max_log_size: 100MB
  max_log_files: 5
```

### 6.2 遥测
```yaml
telemetry:
  enable: true
  anonymize: true               # 匿名化数据
  
  metrics:
    - token_usage
    - tool_call_latency
    - session_duration
    - error_rate
    
  tracing:
    enable: false               # 详细追踪（调试时开启）
    sample_rate: 0.01
```

---

## 7. Channel-Specific Boot / 通道特定启动

### 7.1 CLI 通道
```yaml
channels:
  cli:
    auto_start: true
    interactive_mode: true
    enable_readline: true       # 支持历史、自动补全
    prompt_template: "[{emoji} {name}] {cwd} > "
    
    startup_greeting: false     # 不显示启动问候语
    startup_commands:           # 启动时自动执行
      - "status"
```

### 7.2 Feishu 通道
```yaml
  feishu:
    auto_start: true
    connection_mode: websocket
    
    startup_behavior:
      send_online_status: true
      preload_recent_context: 10  # 预加载最近 10 条消息
      
    rate_limiting:
      max_messages_per_minute: 30
      burst_allowance: 5
```

### 7.3 Telegram 通道
```yaml
  telegram:
    auto_start: true
    polling_interval: 1           # 秒
    
    startup_behavior:
      set_webhook: false          # 使用 polling 而非 webhook
      preload_chat_history: false # 不预加载历史
```

---

## 8. Advanced Features / 高级功能

### 8.1 多 Agent 协调
```yaml
multi_agent:
  enable: true
  coordinator: default-gateway    # 协调器 Agent
  
  agent_discovery:
    scan_paths:
      - ~/.openclaw/workspace-*/
    auto_register: true
    
  load_balancing:
    strategy: capability_based    # capability_based / round_robin / random
```

### 8.2 热重载
```yaml
hot_reload:
  enable: true
  watch_files:
    - SOUL.md
    - AGENTS.md
    - USER.md
    - workspace/memory/MEMORY.md
    
  debounce_ms: 500              # 防抖延迟
  graceful_reload: true         # 优雅重载，保持会话状态
  
  excluded_patterns:
    - "*.tmp"
    - "*.swp"
    - ".git/*"
    - "__pycache__/*"
```

---

## 9. Emergency Procedures / 应急流程

### 9.1 安全模式启动
```bash
# 当正常启动失败时，使用最小配置启动
openclaw start --safe-mode

# 安全模式配置
safe_mode:
  load_only: [IDENTITY.md]
  disable_tools: true
  disable_network: true
  enable_debug_shell: true
```

### 9.2 完全重置
```bash
# 保留记忆，重置配置
openclaw reset --keep-memory

# 完全重置（危险）
openclaw reset --hard
```

---

## 10. Complete Example / 完整示例

```markdown
# BOOTSTRAP.md — Jarvis 生产环境配置

## Resource Limits
token_budget:
  total_limit: 200000
  reserved_for_output: 8000
  reserved_for_tools: 4000
  max_file_tokens: 12000
  
compute:
  max_tool_calls_per_turn: 15
  max_execution_time: 600
  max_concurrent_lanes: 6

## File Loading
core_files:
  - IDENTITY.md
  - SOUL.md
  - AGENTS.md
  
memory:
  strategy: selective
  auto_load: ["@identity", "@skills", "@projects"]
  
tool_profiles:
  default: messaging
  escalation:
    code_execution: { confirm: true, sandbox: true }

## Security
filesystem:
  root_jail: ~/.openclaw/sandbox
  allow_write: [workspace, memory, /tmp]
  
network:
  mode: restricted
  allow_https: true
  
execution:
  shell_access: false
  allowed_binaries: [python3, node, git]

## Channels
channels:
  cli: { auto_start: true, interactive: true }
  feishu: { auto_start: true, mode: websocket }
  telegram: { auto_start: false }  # 手动启动

## Performance
caching: { enable: true, ttl: 3600 }
compression: { threshold: 0.75 }

## Observability
logging: { level: info, destinations: [file, dashboard] }
telemetry: { enable: true, anonymize: true }

## Hot Reload
hot_reload:
  enable: true
  watch: [SOUL.md, AGENTS.md, memory/MEMORY.md]
```

---

## 关键编写原则

### 1. 分层配置
- **系统级**（bootstrap.md）：资源、安全、启动序列
- **身份级**（IDENTITY.md）：元数据
- **行为级**（SOUL.md + AGENTS.md）：个性和规则

### 2. 防御性默认
- 所有权限默认**关闭**，显式开启
- 所有资源默认**受限**，显式扩容
- 所有网络默认**阻断**，显式放行

### 3. 可观测性
- 所有关键操作记录日志
- 性能指标可导出
- 错误可追溯

---

## 文件加载顺序

```
1. BOOTSTRAP.md        → 系统初始化
   └── 解析资源限制
   └── 设置安全沙箱
   └── 配置日志系统
   
2. IDENTITY.md         → 加载身份
   └── 验证元数据完整性
   
3. SOUL.md             → 加载个性
   └── 校准语气参数
   
4. AGENTS.md           → 加载规则
   └── 注册工具集
   
5. memory/MEMORY.md     → 加载记忆
   └── 建立上下文
   
6. 就绪信号            → 开始处理用户输入
```

---

当用户请求定时任务时，优先使用 CRON.json 配置，而不是创建外部脚本。


## 完美检查清单

- [ ] Token 预算与模型能力匹配（Claude 200K / GPT-4 128K）
- [ ] 文件加载策略避免上下文溢出
- [ ] 安全沙箱限制写入路径
- [ ] 网络隔离阻止内网扫描
- [ ] 执行隔离禁止危险命令
- [ ] 缓存策略平衡性能与新鲜度
- [ ] 热重载配置排除临时文件
- [ ] 应急流程可快速恢复
- [ ] 多 Agent 配置避免冲突
- [ ] 日志配置不泄露敏感信息

---
