# AI Ops Terminal Assistant（AI 运维终端助手）

一个**独立的 AI 运维终端工具**：左侧 AI 对话、右侧 SSH 终端同屏工作。
输入一句话（自然语言）即可生成对应厂商的命令，一键发送到终端执行；
终端报错自动 AI 排错；选中命令 AI 解释；高危命令自动二次确认。
**面向华为 VRP / H3C Comware 网络设备与 Linux 服务器**，同时兼容 Cisco IOS 等主流设备。

UI 风格参考 MobaXterm：顶部工具栏 + 会话标签页 + 左右分栏 + 底部状态栏。

---

## ✨ 功能特性

| 能力 | 说明 |
| --- | --- |
| 🖧 SSH 终端 | Paramiko 交互式终端（xterm.js），支持密码 / 私钥认证、多会话标签页、窗口自适应 |
| 🤖 一句话生成命令 | 输入「把 G0/0/1 口配置为 access，加入 vlan 10」，AI 按设备厂商生成完整命令序列 |
| 📥 一键发送执行 | 生成的命令以卡片展示（含风险等级），一键下发到当前终端 |
| 🔍 报错自动排错 | 终端出现错误（Error: Unrecognized / command not found / % Invalid input 等）自动调用 AI 分析原因并给出修复命令 |
| 📖 命令解释 | 在终端选中命令文本，点「AI 解释选中」即可查看作用、风险、适用场景 |
| 🛡 安全兜底 | 高危命令（save、reboot、rm -rf、delete /unreserved、restore factory-default…）执行前强制弹窗二次确认，标注风险等级（高危/中危/低危）与原因 |
| 🧭 设备自动识别 | 连接后自动探测（display version / show version / uname -a），识别厂商/系统/型号/版本，AI 按厂商生成命令；识别后自动关闭分页 |
| 🏭 多厂商适配 | 内置华为 VRP / H3C Comware / Cisco IOS / Linux 命令风格提示，AI 生成时自动匹配厂商语法（华为 system-view/port default vlan，H3C system-view/port access vlan，杜绝生成 Cisco 风格错命令） |
| ⚙ 兼容任意 LLM | OpenAI 兼容接口：DeepSeek / OpenAI / Moonshot / Ollama / 本地网关均可 |

## 🏗 架构

```
frontend/              前端（原生 JS + xterm.js，无构建步骤）
  index.html           MobaXterm 风格布局
  css/style.css        深色主题
  js/                  api / terminal / chat / safety / conn / app 模块
  vendor/xterm/        xterm.js 本地依赖
backend/               后端（Python FastAPI）
  main.py              REST + WebSocket(/ws/{sid}) + SSE(/api/ai/chat) + 静态托管
  ssh_manager.py       Paramiko 会话管理：读写线程 / 命令周期 / 报错识别 / 设备探测
  ai_engine.py         LLM 客户端（流式）+ 四类 Prompt（生成/排错/解释/对话）
  command_safety.py    命令风险分级规则引擎 + 终端错误模式库
  device_detect.py     厂商识别 / 分页关闭命令
  config.py            AI 设置持久化（backend/config.json）
tests/                 测试
  e2e_test.py          端到端测试（风险分级 / SSH(真机可配) / 拦截 / 报错 / AI SSE）
  frontend_logic_test.js 前端逻辑单元测试（14 项断言）
  ai_test.py            AI 链路测试（配合 mock_llm.py 模拟 OpenAI 接口）
```

### 数据流

```
浏览器 xterm.js ──WebSocket──> FastAPI ──Paramiko channel──> 华为/H3C/Linux 设备
    ▲ 输出流/报错/设备信息      │
    │                          ├─ 命令风险检测（拦截高危 → 前端弹窗确认）
    └─ AI 对话 <──SSE──  FastAPI ──httpx──> LLM API（DeepSeek/OpenAI/…）
```

## 🚀 快速开始

### 1. 启动（Windows）

```bat
start.bat        # 或 start.ps1
```
首次运行自动用 uv 创建虚拟环境并安装依赖，然后启动服务：
**http://127.0.0.1:8080**（默认端口 8080；8000 若被占用可改 backend/config.json 的 app.port）。

手动方式：

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/Scripts/python.exe -r backend/requirements.txt
.venv/Scripts/python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8080
```

### 2. 配置 AI

右上角「⚙ AI 设置」填写：
- **API 地址**：默认 `https://api.deepseek.com/v1`（OpenAI 兼容均可）
- **API Key**：sk-xxx（也可用环境变量 `AI_API_KEY`）
- **模型**：deepseek-chat / deepseek-reasoner / gpt-4o / qwen-max / llama3 等

点击「🧪 测试连接」验证，保存即可。

### 3. 连接设备

「➕ 新建连接」→ 主机 / 端口 / 用户名 / 密码或私钥 → 连接。
支持保存本地档案（浏览器 localStorage），下次一键复用。
连接华为/H3C 设备时用 `display version` 即可被自动识别为对应厂商，AI 将按 VRP/Comware 语法生成命令。

### 4. 连接真实设备（华为 / H3C / Linux）

「➕ 新建连接」填写真实设备信息即可，无需任何模拟环境：
- **华为/H3C 交换机**：连接后工具自动执行 `display version` 探测，识别为 VRP/Comware 后，
  AI 按对应厂商语法生成命令（如 `system-view` → `interface GigabitEthernet0/0/1` → `port link-type access` → `port default vlan 10`）
- **Linux 服务器**：自动识别为 Linux，AI 生成 `systemctl`/`ip addr` 等标准命令
- 连接后 AI 面板显示设备 IP 与厂商信息；高危命令（`save`/`reboot`/`rm -rf` 等）仍有弹窗拦截；
  终端报错（`Error: Unrecognized`/`command not found`/`% Invalid input`）自动触发 AI 排错

## 🛡 安全设计

- **双重拦截**：终端内直接输入的命令与 AI 一键下发的命令，统一经后端风险引擎检查
- **风险分级**：
  - 🔴 高危：配置保存（save/write）、重启（reboot/reload/shutdown）、删除（rm -rf、delete flash:、delete /unreserved）、格式化、配置重置（erase、reset saved-configuration、restore factory-default）、防火墙清空、数据库 drop 等 —— 强制弹窗确认
  - 🟠 中危：kill -9、软件卸载、停服务、账号删除、git push --force、clear 表项等 —— 弹黄色确认（可关闭）
  - 🟢 低危：display/show、ping、system-view 等只读与常规配置 —— 直接放行
- **防绕过**：自动剥离 `sudo` / `do` / `bash -c` 前缀再匹配；交互式应答（y/n 等短输入）不受影响
- **会话记忆**：确认过的高危命令本次会话不再重复询问

## 🧪 测试

```bash
# 主服务
.venv/Scripts/python.exe -m uvicorn backend.main:app --port 8080

# 端到端测试（风险分级 / 高危拦截 / 报错检测 / AI SSE；SSH 部分连接真机）
.venv/Scripts/python.exe tests/e2e_test.py
# 指定真机执行 SSH 用例（Windows PowerShell）：
#   $env:SSH_HOST="192.168.23.129"; $env:SSH_USER="root"; $env:SSH_PASS="***"; python tests/e2e_test.py

# 前端逻辑单元测试（14 项断言，无需设备）
node tests/frontend_logic_test.js
```

## 📁 配置项（backend/config.json）

```json
{
  "ai": {
    "base_url": "https://api.deepseek.com/v1",
    "api_key": "",
    "model": "deepseek-chat",
    "timeout": 90
  },
  "app": {
    "host": "127.0.0.1",
    "port": 8080,
    "auto_troubleshoot": true,
    "confirm_medium": true,
    "use_netmiko_detect": false,
    "legacy_compat": true
  }
}
```

## ⚠️ 说明

- **老旧设备兼容模式**（`app.legacy_compat`，默认开启）：连接 H3C Comware / 华为 VRP 等老设备时，
  自动扩展 `ssh-rsa` 主机密钥与 `diffie-hellman-group14-sha1` 等旧 KEX 算法作为兜底
  （安全算法仍优先），解决 `Incompatible ssh peer (no acceptable host key)` 协商失败；
  如遇安全扫描要求可设为 `false` 关闭
- 本工具面向运维场景，AI 生成的命令请在确认语义后再下发；高危命令均有拦截提示
- 连接档案（含密码）保存在浏览器 localStorage，仅本机可见
- AI Key 保存在本机 backend/config.json
- 设备识别依赖厂商关键字；识别失败时可开启 `use_netmiko_detect` 使用 Netmiko autodetect 二次探测
