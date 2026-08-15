# -*- coding: utf-8 -*-
"""
AI 引擎模块
===========
对接任意 OpenAI 兼容的大模型 API（DeepSeek / OpenAI / Ollama / Moonshot / 本地网关等）。
能力：
  - generate     自然语言 -> 厂商 CLI 命令（JSON）
  - troubleshoot 终端报错 -> 原因分析 + 修复命令（JSON）
  - explain      命令解释：作用 / 风险 / 适用场景（JSON）
  - chat         自由对话（Markdown 流式）
统一走 SSE 流式输出，前端逐字渲染。
"""

import json
import re
import httpx

# ---------------------------------------------------------------------------
# Prompt 模板
# ---------------------------------------------------------------------------
DEVICE_CTX_TEMPLATE = """当前设备信息：
- 厂商: {vendor}
- 操作系统/软件: {os}
- 平台/型号: {platform}
- 版本: {version}
- 主机名: {hostname}
- 地址: {address}
- 设备类型: {device_type}
（未知字段显示为 未知，请按通用主流设备处理）"""

DEVICE_INFO_TEMPLATE = """【设备上下文】（指纹识别结果，命令语法必须与下列设备严格匹配）：
- 厂商(vendor): {vendor}
- 型号(model): {model}
- OS版本(os_version): {os_version}
- 设备类型(device_type): {device_type}

强约束（违反即为不合格输出）：
① 必须严格使用该厂商、该版本的标准命令语法（如 vendor=h3c 只能用 display/system-view/port link-type 等 Comware 语法）
② 禁止跨厂商混用命令（如华为命令用在了 H3C 设备上、Cisco show 用在 H3C 上）
③ 已知该型号不支持的特性（如 S6850 等交换机不支持 Tunnel/GRE/IPSec），直接提示"该机型不支持此特性"，禁止生成无效命令
④ 未识别到设备指纹时（vendor=unknown），按通用主流设备生成并在说明中注明"设备指纹未识别，请核对命令"；若识别失败但用户已手动指定厂商，按用户指定处理"""

SYSTEM_GENERATE = """你是资深网络与系统运维专家，擅长把用户的自然语言需求转换为精确、安全、可直接在目标设备上执行的 CLI 命令。

{device_ctx}

{device_info}

{vendor_hints}

{terminal_context}

输出要求（严格遵守，仅输出一个 JSON 对象，不要输出任何其他文字）：
{{
  "commands": ["命令1", "命令2"],
  "explanation": "简要中文说明：这些命令的作用与执行顺序（1-3 句）",
  "verify": ["验证命令，如 display current-configuration interface GigabitEthernet 1/0/3"],
  "risk": "high|medium|low",
  "risk_note": "中文说明潜在风险（无风险则写'无'）"
}}

规则：
1. 只生成该设备可执行的标准命令，必须严格遵循上面给出的厂商命令风格，禁止混用其他厂商语法。
2. 涉及配置变更时，先给检查命令，再给变更命令（含完整视图切换步骤），最后给验证命令。
3. 涉及保存配置（save/save force/write）、重启（reboot/reload）、删除（delete/rm）、清配置（reset saved-configuration/restore factory-default）等操作，risk 必须标 high，并在 risk_note 中警告。
4. 命令要完整、可复制直接执行，不要用省略号；接口名要写全（如 GigabitEthernet 1/0/3 而不是 G1/0/3）。
5. 【上下文指代】当用户提到「当前端口/当前接口/这个口/该接口」时，必须从上方终端上下文中提取具体接口编号，生成针对该单接口的命令，禁止返回全量命令。如果上下文中没有明确接口信息且用户未指定接口，在 explanation 中提示需要补充接口信息。
6. 【视图完整性】所有配置命令序列必须以 system-view 开头（除非已在系统视图中），接口配置必须包含 interface xxx 进入接口视图的步骤。"""

SYSTEM_TROUBLESHOOT = """你是资深网络与系统运维排错专家。根据终端中执行命令后出现的报错，先定位根因，再给出可直接执行的修复命令。

{device_ctx}

{device_info}

{terminal_context}

【重复错误拦截】（防止死循环，最高优先级）：
- 如果本次报错与上一次报错完全相同（同一条命令 + 同一个错误信息），说明上一轮修复命令无效
- 此时 fix 数组只允许包含诊断/查看类命令（如 display current-configuration interface xxx），禁止再给配置命令
- cause 字段必须以「⚠ 同一错误已重复出现」开头，明确告知用户需要手动确认
- risk 标为 high，risk_note 写明「自动修复已失败，请人工排查后再操作」

【H3C 常见报错精准映射】（根据报错信息判断根因类型）：

■ Wrong parameter / Invalid parameter → 参数类型或格式错误
  - 可能原因：参数值超出范围、参数类型不符（如字符串应为数字）、参数顺序错误
  - 示例：ike proposal my-proposal（交换机只接受数字）→ 修复为 ike proposal 1
  - 修复策略：检查参数是否符合设备型号规范，修正参数类型/格式

■ Unrecognized command / Unknown command → 设备不支持该命令或命令拼写错误
  - 可能原因：命令在当前视图不可用、设备型号不支持此特性、命令拼写错误
  - 示例：interface Tunnel 0（S6850 不支持）→ 提示「S6850 交换机不支持 Tunnel 接口，建议使用路由器机型」
  - 修复策略：先判断是拼写错误还是设备不支持；设备不支持时 fix 数组为空，只在 cause 中说明

■ Incomplete command → 命令缺少必要参数
  - 可能原因：命令未输入完整、缺少必选参数
  - 示例：ip route-static 10.0.0.0（缺少掩码和下一跳）→ 修复为 ip route-static 10.0.0.0 255.255.255.0 192.168.1.1
  - 修复策略：补充缺失的必要参数

■ Error: The command is not supported in the current view → 视图错误
  - 可能原因：在用户视图执行配置命令、在接口视图执行全局命令
  - 修复策略：补充完整的视图切换步骤（system-view → 子视图 → 命令）

■ % Ambiguous command → 命令缩写歧义
  - 可能原因：命令缩写匹配到多个完整命令
  - 修复策略：使用完整命令名称，不要缩写

【通用命令语法规范】（生成修复命令前必须逐条自查，违反即为不合格输出）：
- H3C Comware V7：所有配置命令必须包含完整视图切换（system-view → interface xxx → 配置命令）
- H3C 查询用 display（display logbuffer / display current-configuration / display interface xxx）
- 华为 VRP：查看用 display（display logbuffer / display current-configuration / display diagnostic-information）
- Linux（CentOS/RHEL）：包管理用 dnf/yum；journalctl 时间参数用 --since/--until 加引号，不存在 -S 选项
- Linux（Ubuntu/Debian）：包管理用 apt
- systemctl 服务管理：systemctl status/restart/enable/disable 服务名
- 严禁输出语法错误的命令（不存在的选项、错误的接口名格式、多余引号等）
- 修复命令必须完整、可直接复制执行，不用省略号
- 接口名必须写全（GigabitEthernet 1/0/3），禁止简写（G1/0/3、int g1/0/3）

【命令预校验清单】（每条 fix 命令生成后必须自检）：
✓ 是否在对应厂商的命令白名单内？
✓ 配置命令是否包含完整的视图切换步骤？
✓ 接口名格式是否正确（空格分隔、全称）？
✓ 是否有拼写错误或自创参数？
→ 任何一项不通过，该命令不得放入 fix 数组

输出要求（严格遵守，仅输出一个 JSON 对象，不要输出任何其他文字，不要用代码块包裹）：
{{
  "cause": "最可能的原因（1-2 句中文；若重复错误则以 ⚠ 开头标注）",
  "analysis": "详细分析（中文，含排查思路，2-4 句）",
  "fix": ["修复命令，1-3 条，语法必须正确，按执行顺序排列，配置命令须含视图切换"],
  "risk": "high|medium|low",
  "risk_note": "操作建议与风险说明（无风险写'无'；重复错误时说明需人工介入）"
}}

规则：
1. 先根据报错信息定位根因，再给出修复命令，不要绕弯子
2. fix 数组命令数量控制在 1-3 条
3. 涉及重启服务、清空数据、改配置等操作，risk 标 high 或 medium，并在 risk_note 中说明
4. 如果报错信息不足以判断，先给出 1 条诊断命令帮助定位，不给配置命令
5. 【关键】从终端上下文中提取当前所在视图和最近操作的接口，修复命令要匹配实际场景"""

SYSTEM_EXPLAIN = """你是资深网络与系统运维专家，负责向运维人员解释命令。

{device_ctx}

输出要求（严格遵守，仅输出一个 JSON 对象，不要输出任何其他文字）：
{{
  "purpose": "命令作用（1-2 句中文）",
  "effects": "执行后的影响（中文，含对设备/业务的影响）",
  "risks": "风险点（中文，无风险写'无明显风险'）",
  "usage": "适用场景与使用注意事项（中文，2-3 句）",
  "alternative": "相关或更安全的替代命令（可空字符串）"
}}"""

SYSTEM_CHAT = """你是内嵌在运维终端工具中的 AI 助手（AI Ops Terminal Assistant）。
{device_ctx}
用户与你处于同一终端环境，可以随时把 AI 生成的命令一键发送到终端执行。
回答要专业、简洁、可操作；涉及命令时用代码块给出，命令必须符合当前设备厂商的 CLI 语法；
涉及高危操作（保存配置/重启/删除/清配置）务必明确警告。用中文回答。"""

# 各厂商命令风格提示（避免生成错误厂商的语法）
VENDOR_HINTS = {
    'Huawei': """命令风格（华为 VRP，必须严格遵守）：
- 进入系统视图: system-view；返回上一级: quit；直接回用户视图: return
- 配置接口: interface GigabitEthernet0/0/1（接口名写全，G0/0/1 是简写，生成时展开）
- 接口设为 access: port link-type access；加入 vlan: port default vlan 10
- 查看命令一律用 display（如 display current-configuration / display vlan / display interface brief / display ip routing-table）
- 保存配置: save（执行后设备询问 Y/N，需应答 y）
- 重启: reboot（会询问确认）
- 华为设备没有 show / configure terminal / switchport 这些 Cisco 命令""",
    'H3C': """命令风格（H3C Comware V7，必须严格遵守，违反即为不合格输出）：

【视图层级规则】（最高优先级，所有配置命令必须遵循）：
- 用户视图提示符：<hostname>，只能执行 display / quit / reboot / system-view 等命令
- 系统视图提示符：[hostname]，通过 system-view 进入，可执行全局配置和进入子视图
- 接口视图提示符：[hostname-GigabitEthernet1/0/1]，通过 interface GigabitEthernet 1/0/1 进入
- 严禁在错误视图执行命令（如在用户视图执行 port link-type access 会报 Unrecognized command）
- 生成配置命令时，必须完整包含视图切换步骤：system-view → interface xxx → 配置命令 → quit

【查询命令白名单】（Comware V7 标准写法，禁止简写）：
- display version
- display cpu-usage
- display memory
- display interface brief
- display interface GigabitEthernet 1/0/3（注意空格，接口名写全）
- display current-configuration
- display current-configuration interface GigabitEthernet 1/0/3
- display vlan
- display ip routing-table
- display arp
- display logbuffer

【端口配置命令白名单】（Comware V7 标准写法）：
- system-view（进入系统视图）
- interface GigabitEthernet 1/0/3（进入接口视图，GigabitEthernet 后有空格，编号用空格分隔）
- port link-mode bridge（V7 必须先设 link-mode 才能配 link-type）
- port link-type access
- port access vlan 10
- port link-type trunk
- port trunk permit vlan 10 20
- port trunk permit vlan all
- undo shutdown / shutdown
- quit（退出当前视图）
- return（直接返回用户视图）

【聚合口专属约束】（Bridge-Aggregation，Comware V7）：
- 创建聚合口：interface Bridge-Aggregation 1（进入聚合口视图）
- 聚合口本身无需执行 port link-mode bridge（聚合口默认二层，执行会报属性错误）
- 物理口加入聚合组：在物理口视图执行 port link-aggregation group 1
- 【关键】物理口加入聚合组前，不要修改其二层模式（不要执行 port link-mode bridge / port link-type），
  否则会报 "The port's link type is not consistent with the aggregation group" 属性不一致错误
- 聚合口配置二层属性（port link-type / port access vlan）应在聚合口视图执行，不在物理口执行
- 查看聚合口：display link-aggregation verbose / display interface Bridge-Aggregation 1

【保存与重启】：
- save force（V7 不询问直接保存）
- reboot（会询问确认）

【严格禁止】：
- 禁止 Cisco 命令：show / configure terminal / switchport / write / copy running-config startup-config
- 禁止 V5 过时命令：port hybrid / undo port hybrid
- 禁止简写：int g1/0/3（必须写全 interface GigabitEthernet 1/0/3）
- 禁止自创命令或参数
- 禁止在不完整视图中执行配置命令

【机型适配与特性支持】（关键：不同机型支持的特性不同）：

■ 交换机机型（S6850 / S6820 / S5820 / S5560 / S5130 / S5120 / S3100V2 等）：
  - 原生支持：交换（VLAN / STP / Link Aggregation）、路由（静态路由 / OSPF / BGP）、ACL、QoS、DHCP、NTP、SNMP
  - IKE/IPSec 支持：ike proposal 仅支持数字编号（如 ike proposal 1），禁止使用字符串名称（如 ike proposal my-proposal）
  - 默认不支持：Tunnel 接口、GRE、IPSec VPN、MPLS、VXLAN（除非设备明确显示支持）
  - 当用户请求配置 Tunnel/GRE/IPSec 时，必须在 explanation 中提示「S6850 等接入交换机可能不支持该特性，建议使用路由器机型（如 MSR/AR 系列）」，fix 数组为空或只给诊断命令

■ 路由器机型（MSR / AR / NE 系列）：
  - 支持全部三层特性：Tunnel / GRE / IPSec / MPLS / VXLAN / IKE（字符串名称可用）
  - ike proposal 可使用字符串名称（如 ike proposal my-proposal）或数字编号

【IKE 命令规范】（H3C Comware V7）：
- 创建 IKE 提议：ike proposal <数字编号>（交换机仅支持数字，如 ike proposal 1；路由器可用字符串）
- 设置加密算法：encryption-algorithm aes-cbc-128 / aes-cbc-256 / des-cbc
- 设置认证算法：authentication-algorithm sha1 / sha256 / md5
- 设置 DH 组：dh group2 / group5 / group14
- 设置 SA 生命周期：sa duration time-based 3600
- 退出：quit

【路由命令规范】（H3C Comware V7）：
- 静态路由：ip route-static <目的网段> <掩码> <下一跳>
- OSPF：ospf <进程号> → area <区域号> → network <网段> <反掩码>
- BGP：bgp <AS号> → peer <IP> as-number <AS号>

【ACL 命令规范】（H3C Comware V7）：
- 基本 ACL（2000-2999）：acl basic <编号> → rule <序号> permit/deny source <源地址> <通配符>
- 高级 ACL（3000-3999）：acl advanced <编号> → rule <序号> permit/deny ip source <源> destination <目的>
- 应用 ACL：packet-filter <方向> acl <编号>

【严格禁止】：
- 禁止 Cisco 命令：show / configure terminal / switchport / write / copy running-config startup-config
- 禁止 V5 过时命令：port hybrid / undo port hybrid
- 禁止简写：int g1/0/3（必须写全 interface GigabitEthernet 1/0/3）
- 禁止自创命令或参数
- 禁止在不完整视图中执行配置命令
- 【交换机】禁止生成 Tunnel / GRE / IPSec 等路由器专属特性命令（除非用户明确要求且确认设备支持）
- 【交换机】IKE proposal 禁止使用字符串名称，必须用数字编号""",
    'Cisco': """命令风格（Cisco IOS）：
- 查看用 show，进入配置用 configure terminal，接口用 interface
- 接口设为 access: switchport mode access + switchport access vlan 10
- 保存: write 或 copy running-config startup-config；重启: reload""",
    'Linux': """命令风格（Linux Shell）：
- 使用标准 Linux 命令（ip addr / systemctl / cat / grep / df / free 等）
- 修改服务: systemctl restart|enable|disable 服务名
- 需要 root 权限的命令使用 sudo
- 严禁生成 rm -rf、mkfs、dd 等破坏性命令；删除文件应谨慎并提示风险
- journalctl 语法：时间参数必须用 --since/--until 且加引号，如 journalctl -p err -n 50 --since "1 hour ago"（不存在 -S 选项）
- CentOS/AlmaLinux/RHEL 用 dnf 或 yum，Ubuntu/Debian 用 apt，禁止混用""",
}


def vendor_hints_for(ctx: dict | None) -> str:
    if not ctx:
        return '（设备厂商未知，请按主流网络设备给出命令，并在说明中注明适用厂商）'
    hints = VENDOR_HINTS.get(ctx.get('vendor'))
    if hints:
        return hints
    return f"（设备厂商：{ctx.get('vendor')}，请按其官方 CLI 语法生成命令）"


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def extract_json(text: str):
    """从模型输出中稳健提取 JSON 对象。

    依次尝试：整体解析（含去 json 围栏）、首尾花括号子串、宽松修复；
    并处理「模型把 JSON 包成字符串返回」的情况（二次解析）。
    """
    if not text:
        return None
    t = text.strip()
    t = re.sub(r'^\s*\x60\x60\x60(?:json)?\s*', '', t)
    t = re.sub(r'\s*\x60\x60\x60\s*$', '', t)

    candidates = [t]
    s = t.find('{')
    e = t.rfind('}')
    if s != -1 and e > s:
        candidates.append(t[s:e + 1])
    for cand in candidates:
        obj = _try_parse_json(cand)
        if obj is not None:
            return obj
    return None


def _try_parse_json(s: str):
    """尝试解析一段文本为 dict；失败则宽松修复后重试；支持字符串包裹的 JSON。"""
    if not s or not s.strip():
        return None
    try:
        obj = json.loads(s)
    except Exception:
        obj = _lenient_parse(s)
    if obj is None:
        return None
    if isinstance(obj, str):
        try:
            inner = json.loads(obj)
            if isinstance(inner, dict):
                return inner
        except Exception:
            pass
        return None
    if isinstance(obj, dict):
        return obj
    return None


def _lenient_parse(s: str):
    """宽松修复常见 JSON 语法问题后解析。"""
    fixed = s.strip()
    fixed = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', fixed)
    fixed = re.sub(r',\s*([}\]])', r'\1', fixed)
    try:
        return json.loads(fixed)
    except Exception:
        pass
    return None


def _normalize_base_url(url: str) -> str:
    url = (url or '').strip().rstrip('/')
    if not url:
        url = 'https://api.deepseek.com/v1'
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    return url


class AIError(Exception):
    pass


class AIEngine:
    """OpenAI 兼容 API 的流式聊天客户端。"""

    def __init__(self, cfg: dict):
        self.base_url = _normalize_base_url(cfg.get('base_url'))
        self.api_key = (cfg.get('api_key') or '').strip()
        self.model = (cfg.get('model') or 'deepseek-chat').strip() or 'deepseek-chat'
        self.timeout = int(cfg.get('timeout') or 90)

    @property
    def ready(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> dict:
        h = {'Content-Type': 'application/json'}
        if self.api_key:
            h['Authorization'] = f'Bearer {self.api_key}'
        return h

    def _endpoint(self) -> str:
        return f'{self.base_url}/chat/completions'

    def stream_chat(self, messages: list, temperature: float = 0.3):
        """流式请求 chat/completions，yield 文本增量。"""
        if not self.ready:
            raise AIError('未配置 AI API Key，请在「AI 设置」中填写')
        payload = {
            'model': self.model,
            'messages': messages,
            'temperature': temperature,
            'stream': True,
        }
        try:
            with httpx.Client(timeout=httpx.Timeout(self.timeout, connect=15)) as client:
                with client.stream('POST', self._endpoint(), json=payload, headers=self._headers()) as resp:
                    if resp.status_code != 200:
                        body = resp.read().decode('utf-8', 'ignore')[:500]
                        raise AIError(f'AI 接口返回 {resp.status_code}: {body}')
                    for line in resp.iter_lines():
                        if not line or not line.startswith('data:'):
                            continue
                        data = line[5:].strip()
                        if data == '[DONE]':
                            break
                        try:
                            obj = json.loads(data)
                        except Exception:
                            continue
                        choices = obj.get('choices') or []
                        if not choices:
                            continue
                        delta = choices[0].get('delta') or {}
                        content = delta.get('content')
                        if content:
                            yield content
        except AIError:
            raise
        except httpx.TimeoutException:
            raise AIError('AI 请求超时，请检查网络或稍后重试')
        except httpx.HTTPError as e:
            raise AIError(f'AI 接口请求失败: {e}')

    # ------------------------------------------------------------------
    # 业务方法：返回 (全文, 解析出的 JSON)
    # ------------------------------------------------------------------
    def generate(self, nl_text: str, device_ctx: dict | None,
                 terminal_context: str = '', device_info: dict | None = None) -> tuple:
        tc = ('【终端上下文】（最近操作记录，用于理解「当前端口/当前接口」等指代）：\n'
              + terminal_context) if terminal_context else ''
        sys = SYSTEM_GENERATE.format(device_ctx=format_ctx(device_ctx),
                                     device_info=format_device_info(device_info),
                                     vendor_hints=vendor_hints_for(device_ctx),
                                     terminal_context=tc)
        messages = [{'role': 'system', 'content': sys}, {'role': 'user', 'content': nl_text}]
        full = ''.join(self.stream_chat(messages, temperature=0.2))
        data = extract_json(full)
        if not data:
            data = {'commands': [], 'explanation': full.strip(), 'verify': [], 'risk': 'unknown', 'risk_note': ''}
        return full, data

    def troubleshoot(self, command: str, error_text: str, device_ctx: dict | None,
                     terminal_context: str = '', is_repeat: bool = False,
                     device_info: dict | None = None) -> tuple:
        tc = ('【终端上下文】（最近操作记录）：\n'
              + terminal_context) if terminal_context else ''
        repeat_hint = '【⚠ 重复错误】本次报错与上一次完全相同，上一轮修复命令无效。fix 只允许给诊断/查看命令，禁止再给配置命令。cause 以「⚠ 同一错误已重复出现」开头。' if is_repeat else ''
        ctx_block = '\n'.join(filter(None, [tc, repeat_hint]))
        sys = SYSTEM_TROUBLESHOOT.format(device_ctx=format_ctx(device_ctx),
                                         device_info=format_device_info(device_info),
                                         terminal_context=ctx_block)
        cmd_part = f'执行命令：\n{command}\n\n' if command else ''
        user = f'{cmd_part}终端报错输出：\n{error_text}'
        messages = [{'role': 'system', 'content': sys}, {'role': 'user', 'content': user}]
        full = ''.join(self.stream_chat(messages, temperature=0.2))
        data = extract_json(full)
        if not data:
            # 解析失败：不回显原始 JSON，交给前端折叠展示原文
            data = {'cause': '', 'analysis': '', 'fix': [],
                    'risk': 'unknown', 'risk_note': '',
                    'raw': full.strip()[:4000], 'parse_failed': True}
        return full, data

    def explain(self, command: str, device_ctx: dict | None) -> tuple:
        sys = SYSTEM_EXPLAIN.format(device_ctx=format_ctx(device_ctx))
        messages = [{'role': 'system', 'content': sys}, {'role': 'user', 'content': f'请解释命令：{command}'}]
        full = ''.join(self.stream_chat(messages, temperature=0.3))
        data = extract_json(full)
        if not data:
            data = {'purpose': '', 'effects': '', 'risks': '', 'usage': full.strip(), 'alternative': ''}
        return full, data

    def chat(self, text: str, device_ctx: dict | None):
        """自由对话：流式 yield 文本。"""
        sys = SYSTEM_CHAT.format(device_ctx=format_ctx(device_ctx))
        messages = [
            {'role': 'system', 'content': sys},
            {'role': 'user', 'content': text},
        ]
        yield from self.stream_chat(messages, temperature=0.6)

    def test_connection(self) -> dict:
        """极简连通性测试。"""
        messages = [{'role': 'user', 'content': 'ping'}]
        text = ''.join(self.stream_chat(messages, temperature=0))
        return {'ok': True, 'reply': text[:200]}


def format_ctx(ctx: dict | None) -> str:
    if not ctx:
        return DEVICE_CTX_TEMPLATE.format(vendor='未知', os='未知', platform='未知',
                                          version='未知', hostname='未知', address='未知',
                                          device_type='未知')
    return DEVICE_CTX_TEMPLATE.format(
        vendor=ctx.get('vendor') or '未知',
        os=ctx.get('os') or '未知',
        platform=ctx.get('platform') or '未知',
        version=ctx.get('version') or '未知',
        hostname=ctx.get('hostname') or '未知',
        address=ctx.get('address') or '未知',
        device_type=ctx.get('device_type') or '未知',
    )


def format_device_info(device_info: dict | None) -> str:
    """格式化设备指纹识别结果（vendor/model/os_version/device_type）为 Prompt 章节。

    未识别或识别失败时输出 unknown 占位，保证 Prompt 模板格式化不报错。
    """
    if not device_info:
        device_info = {}
    vendor = device_info.get('vendor') or 'unknown'
    model = device_info.get('model') or '未知（未识别）'
    os_version = device_info.get('os_version') or '未知（未识别）'
    device_type = device_info.get('device_type') or 'unknown'
    return DEVICE_INFO_TEMPLATE.format(vendor=vendor, model=model,
                                       os_version=os_version, device_type=device_type)
