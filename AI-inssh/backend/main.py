# -*- coding: utf-8 -*-
"""
AI 运维终端助手 - 后端主程序
============================
FastAPI 应用：
  - REST: 连接管理 / 风险检测 / AI 设置
  - SSE : /api/ai/chat 流式 AI 对话
  - WebSocket: /ws/{session_id} 终端双向通道
  - 静态托管前端（frontend/）
启动：python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
"""

import asyncio
import json
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config as app_config
from .ai_engine import AIEngine, AIError
from .command_safety import check_risk
from .ssh_manager import SSHConnection

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / 'frontend'

app = FastAPI(title='AI Ops Terminal Assistant', version='1.0.0')
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])


@app.middleware('http')
async def no_cache(request, call_next):
    """所有响应禁用缓存：避免浏览器加载旧版前端代码（本地工具，性能无影响）。"""
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    return response

# ---------------------------------------------------------------------------
# 会话注册表
# ---------------------------------------------------------------------------
SESSIONS: dict[str, SSHConnection] = {}
SESSIONS_LOCK = threading.Lock()
LAST_TROUBLE = {}   # sid -> {'ts': float, 'key': str, 'count': int}  自动排错冷却/去重/计数


def get_cfg() -> dict:
    return app_config.load()


def get_engine() -> AIEngine:
    return AIEngine(get_cfg()['ai'])


# ---------------------------------------------------------------------------
# REST API
# ---------------------------------------------------------------------------
class ConnectReq(BaseModel):
    host: str
    port: int = 22
    username: str
    password: str = ''
    key_file: str = ''
    key_data: str = ''
    passphrase: str = ''


@app.get('/api/health')
def health():
    cfg = get_cfg()
    return {'ok': True, 'app': 'AI Ops Terminal Assistant', 'version': '1.0.0',
            'ai_ready': bool(cfg['ai']['api_key']), 'ai_model': cfg['ai']['model']}


@app.post('/api/connect')
def connect(req: ConnectReq):
    sid = uuid.uuid4().hex[:12]
    params = req.model_dump()
    # 老旧设备兼容模式开关（config.json app.legacy_compat，默认开启）
    params['legacy_compat'] = get_cfg()['app'].get('legacy_compat', True)
    conn = SSHConnection(sid, params)
    try:
        conn.connect()
    except Exception as e:
        return JSONResponse(status_code=400, content={'error': str(e)})
    with SESSIONS_LOCK:
        SESSIONS[sid] = conn

    # 设备指纹识别：连接建立后立即异步触发（探测需要 SSH 通道收发，
    # 由 WebSocket 会话内的 start_probe 流程完成指纹提取，这里预启动线程兜底）
    try:
        threading.Thread(target=conn._fingerprint_device, daemon=True,
                         name=f'fingerprint-{sid}').start()
    except Exception:
        pass  # 指纹识别失败不阻塞连接

    return {'session_id': sid, 'banner': conn.banner,
            'info': {'host': conn.host, 'port': conn.port, 'username': conn.username},
            'device_info': conn.get_device_info()}


@app.post('/api/disconnect')
def disconnect(body: dict):
    sid = body.get('session_id', '')
    conn = SESSIONS.pop(sid, None)
    if conn:
        conn.close()
    return {'ok': True}


@app.get('/api/sessions')
def sessions():
    with SESSIONS_LOCK:
        return [{'session_id': s, 'host': c.host, 'username': c.username,
                 'connected': not c.closed} for s, c in SESSIONS.items()]


@app.post('/api/check-risk')
def check(body: dict):
    cmd = (body.get('cmd') or '').strip()
    return check_risk(cmd)


@app.get('/api/config')
def get_config():
    return app_config.mask(get_cfg())


@app.post('/api/config')
def set_config(body: dict):
    cfg = get_cfg()
    if isinstance(body.get('ai'), dict):
        ai = body['ai']
        for k in ('base_url', 'model', 'timeout'):
            if k in ai and ai[k]:
                cfg['ai'][k] = ai[k]
        if ai.get('api_key') and '****' not in str(ai['api_key']):
            cfg['ai']['api_key'] = ai['api_key'].strip()
    if isinstance(body.get('app'), dict):
        cfg['app'].update({k: v for k, v in body['app'].items() if k in cfg['app']})
    app_config.save(cfg)
    return {'ok': True}


@app.post('/api/ai/test')
def ai_test():
    try:
        res = get_engine().test_connection()
        return res
    except AIError as e:
        return JSONResponse(status_code=400, content={'error': str(e)})
    except Exception as e:
        return JSONResponse(status_code=500, content={'error': f'AI 测试失败: {e}'})


# ---------------------------------------------------------------------------
# AI 对话（SSE 流式）
# ---------------------------------------------------------------------------
class ChatReq(BaseModel):
    mode: str = 'chat'
    text: str = ''
    command: str = ''
    session_id: str = ''
    last_output: str = ''   # 最近一次终端命令执行结果（AI 上下文）


def _device_ctx(session_id: str):
    conn = SESSIONS.get(session_id)
    return conn.ctx if conn else None


def _sse(payload: dict) -> str:
    return f'data: {json.dumps(payload, ensure_ascii=False)}\n\n'


@app.post('/api/ai/chat')
def ai_chat(req: ChatReq):
    mode = req.mode or 'chat'
    engine = get_engine()
    ctx = _device_ctx(req.session_id)

    def gen():
        try:
            yield _sse({'event': 'start', 'mode': mode})
            # 终端执行结果作为上下文附加
            ctx_suffix = ''
            if req.last_output:
                ctx_suffix = '\n\n（参考：最近一次终端命令执行结果）\n' + req.last_output[:1500]
            # 获取终端上下文（最近30行 + 当前视图/接口）
            terminal_ctx = ''
            device_info = None
            conn = SESSIONS.get(req.session_id)
            if conn and hasattr(conn, 'get_terminal_context'):
                terminal_ctx = conn.get_terminal_context()
            if conn and hasattr(conn, 'get_device_info'):
                device_info = conn.get_device_info()   # 指纹识别结果注入 AI 全链路
            if mode == 'generate':
                full, data = engine.generate(req.text + ctx_suffix, ctx,
                                             terminal_context=terminal_ctx,
                                             device_info=device_info)
                yield _sse({'event': 'delta', 'data': full})
                yield _sse({'event': 'done', 'mode': mode, 'parsed': data})
            elif mode == 'troubleshoot':
                full, data = engine.troubleshoot(req.command or req.text,
                                                 req.text + ctx_suffix, ctx,
                                                 terminal_context=terminal_ctx,
                                                 device_info=device_info)
                yield _sse({'event': 'delta', 'data': full})
                yield _sse({'event': 'done', 'mode': mode, 'parsed': data})
            elif mode == 'explain':
                full, data = engine.explain(req.command or req.text, ctx)
                yield _sse({'event': 'delta', 'data': full})
                yield _sse({'event': 'done', 'mode': mode, 'parsed': data})
            else:
                for chunk in engine.chat(req.text + ctx_suffix, ctx):
                    yield _sse({'event': 'delta', 'data': chunk})
                yield _sse({'event': 'done', 'mode': 'chat'})
        except AIError as e:
            yield _sse({'event': 'error', 'message': str(e)})
        except Exception as e:
            yield _sse({'event': 'error', 'message': f'AI 处理失败: {e}'})
        finally:
            yield _sse({'event': 'end'})

    return StreamingResponse(gen(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


# ---------------------------------------------------------------------------
# WebSocket 终端通道
# ---------------------------------------------------------------------------
@app.websocket('/ws/{session_id}')
async def ws_terminal(ws: WebSocket, session_id: str):
    conn = SESSIONS.get(session_id)
    if not conn or conn.closed:
        await ws.accept()
        await ws.send_json({'type': 'closed', 'reason': '会话不存在或已断开'})
        await ws.close()
        return

    await ws.accept()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def emit(ev: dict):
        try:
            loop.call_soon_threadsafe(queue.put_nowait, ev)
        except Exception:
            pass

    conn.emit = emit
    if conn.banner:
        await queue.put({'type': 'output', 'data': conn.banner})
    conn.start_reader()
    conn.start_probe()

    async def sender():
        while True:
            ev = await queue.get()
            if ev.get('type') == 'error':
                # 先转发给前端（错误角标），再异步触发 AI 自动排错
                try:
                    await ws.send_json(ev)
                except Exception:
                    return
                _maybe_troubleshoot(conn, ev)
                continue
            try:
                await ws.send_json(ev)
            except Exception:
                return

    async def receiver():
        while True:
            msg = await ws.receive_json()
            mtype = msg.get('type')
            if mtype == 'input':
                conn.send(msg.get('data', ''))
            elif mtype == 'exec':
                await _handle_exec(ws, conn, msg)
            elif mtype == 'resize':
                conn.resize(int(msg.get('cols', 120)), int(msg.get('rows', 32)))
            elif mtype == 'ping':
                await ws.send_json({'type': 'pong'})

    try:
        await asyncio.gather(sender(), receiver())
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        conn.emit = None


async def _handle_exec(ws: WebSocket, conn: SSHConnection, msg: dict):
    cmd = (msg.get('cmd') or '').strip('\r\n')
    source = msg.get('source', 'term')
    if not cmd:
        conn.send('\r')
        await ws.send_json({'type': 'ok', 'cmd': ''})
        return
    risk = check_risk(cmd)
    if risk['level'] in ('high', 'medium') and not msg.get('confirm'):
        await ws.send_json({'type': 'risk', 'cmd': cmd, 'risk': risk, 'source': source})
        return
    if source == 'ai':
        conn.send(cmd + '\r')
    else:
        conn.send('\r')
    conn.record_command(cmd)
    await ws.send_json({'type': 'ok', 'cmd': cmd, 'risk': risk})


# ---------------------------------------------------------------------------
# 自动排错
# ---------------------------------------------------------------------------
# ═══════════════════════════════════════════════════════════════
# 动态命令预校验体系（按设备指纹 vendor 自动切换对应厂商白名单）
# ═══════════════════════════════════════════════════════════════
# 各厂商命令白名单（前缀匹配；vendor 键对应指纹识别的英文标识）
_VALID_PREFIXES = {
    # ---- H3C Comware（h3c / h3c_v5）----
    'h3c': (
        # 基础命令
        'display ', 'system-view', 'quit', 'return', 'save ', 'reboot',
        # 接口配置
        'interface ', 'port link-mode ', 'port link-type ', 'port access vlan ',
        'port trunk permit ', 'undo shutdown', 'shutdown', 'undo ',
        'vlan ', 'ip address ', 'description ',
        # 聚合口（聚合口视图命令在 Bridge-Aggregation 下执行；
        # 物理口加入聚合组用 port link-aggregation group N）
        'link-aggregation ', 'bridge-aggregation ', 'port link-aggregation ',
        # IKE/IPSec（交换机仅数字编号）
        'ike proposal ', 'ike peer ', 'ipsec proposal ', 'ipsec policy ',
        # 路由
        'ip route-static ', 'ospf ', 'bgp ', 'area ', 'network ', 'peer ',
        # ACL
        'acl basic ', 'acl advanced ', 'acl link-layer ', 'rule ',
        'packet-filter ', 'traffic-filter ',
        # 其他三层特性
        'stp ', 'lldp ', 'dhcp ', 'ntp ', 'snmp ', 'qos ',
    ),
    # ---- 华为 VRP（huawei）----
    'huawei': (
        'display ', 'system-view', 'quit', 'return', 'save ', 'reboot',
        'interface ', 'port link-type ', 'port default vlan ',
        'port trunk allow-pass ', 'undo shutdown', 'shutdown', 'undo ',
        'vlan ', 'ip address ', 'description ',
        'eth-trunk ', 'trunkport ', 'ip route-static ', 'ospf ', 'bgp ',
        'acl ', 'rule ', 'traffic-filter ', 'stp ', 'lldp ', 'dhcp ',
        'ntp ', 'snmp ', 'qos ',
    ),
    # ---- Cisco IOS（cisco）----
    'cisco': (
        'show ', 'configure terminal', 'interface ', 'switchport ',
        'no shutdown', 'shutdown', 'vlan ', 'ip address ',
        'ip route ', 'router ospf ', 'router bgp ', 'access-list ',
        'ip access-list ', 'permit ', 'deny ', 'write ', 'copy running-config',
        'port-channel ', 'channel-group ', 'spanning-tree ', 'lldp ', 'ntp ',
        'snmp ', 'qos ',
    ),
    # ---- 锐捷（ruijie）----
    'ruijie': (
        'show ', 'configure terminal', 'interface ', 'switchport ',
        'no shutdown', 'shutdown', 'vlan ', 'ip address ', 'ip route ',
        'router ospf ', 'router bgp ', 'access-list ', 'ip access-list ',
        'aggregateport ', 'port-group ', 'spanning-tree ', 'lldp ',
    ),
    # ---- Linux（linux）----
    'linux': (
        'systemctl ', 'service ', 'ip ', 'ifconfig ', 'cat ', 'grep ',
        'df ', 'free ', 'ps ', 'top ', 'tail ', 'head ', 'journalctl ',
        'dnf ', 'yum ', 'apt ', 'sudo ', 'ls ', 'cd ', 'pwd ', 'ping ',
        'ss ', 'netstat ', 'curl ', 'wget ', 'tar ', 'chmod ', 'chown ',
        'mkdir ', 'rm ', 'cp ', 'mv ', 'touch ', 'vi ', 'nano ',
    ),
    # ---- 未知厂商（unknown）：宽泛放行，仅过滤明显危险前缀 ----
    'unknown': (
        'display ', 'show ', 'system-view', 'configure terminal',
        'interface ', 'quit', 'return', 'exit', 'ping ', 'traceroute ',
        'ip ', 'vlan ', 'acl ', 'route ', 'save ', 'write ',
    ),
}

# 交换机机型不支持的特性关键字（按厂商分类，动态生效）
_UNSUPPORTED_FEATURES = {
    # H3C 交换机：不支持隧道/MPLS/VXLAN 等路由器特性
    'h3c': (
        'interface tunnel', 'interface gre', 'interface vt',
        'ipsec vpn', 'mpls', 'vxlan', 'evpn',
    ),
    # 华为交换机：同样不支持隧道/MPLS/VXLAN
    'huawei': (
        'interface tunnel', 'mpls', 'vxlan', 'evpn',
    ),
    # Cisco 交换机：IOS 平台交换机不支持部分路由器特性
    'cisco': (
        'mpls', 'vxlan', 'evpn',
    ),
}

# 交换机机型关键字（vendor -> 型号关键字列表；命中即启用不支持特性拦截）
_SWITCH_MODEL_KEYWORDS = {
    'h3c': ('S6850', 'S6820', 'S5820', 'S5560', 'S5130', 'S5120', 'S3100V2',
            'S6800', 'S5800', 'S5500', 'S5100', 'S3100', 'S6300', 'S6520'),
    'huawei': ('S5735', 'S5720', 'S5700', 'S5710', 'S5730', 'S6720', 'S6730',
               'S12700', 'CE6800', 'CE6850'),
    'cisco': ('WS-C', 'C2960', 'C2960X', 'C3560', 'C3750', 'C3850', 'C9200',
              'C9300', 'C9500', 'Nexus'),
    'ruijie': ('RG-S29', 'RG-S57', 'RG-S62', 'RG-S65'),
}


def _is_switch_model(vendor: str, model: str) -> bool:
    """根据设备指纹判断是否为交换机机型（型号命中交换机关键字则视为交换机）。"""
    if not model or model == '未知':
        return False
    keywords = _SWITCH_MODEL_KEYWORDS.get(vendor, ())
    model_upper = model.upper()
    return any(k.upper() in model_upper for k in keywords)


def _check_unsupported_features(cmd: str, vendor: str, model: str) -> str | None:
    """检查命令是否包含该厂商交换机不支持的特性。返回提示或 None。"""
    if not _is_switch_model(vendor, model):
        return None
    cmd_lower = cmd.lower()
    for feature in _UNSUPPORTED_FEATURES.get(vendor, ()):
        if feature in cmd_lower:
            feat_name = feature.replace('interface ', '').split()[0].upper()
            return (f'识别到 {model} 为接入交换机，不支持 {feat_name} 特性，'
                    f'建议使用路由器机型（如 MSR/AR 系列），已拦截该命令')
    return None


def _validate_commands(commands: list, vendor: str, model: str = '') -> list:
    """动态命令预校验：根据设备指纹 vendor 自动切换对应厂商的白名单规则。

    Args:
        commands: 待校验的命令列表（来自 AI 生成的修复/配置命令）
        vendor: 设备厂商（指纹识别结果：h3c/huawei/cisco/ruijie/linux/unknown）
        model: 设备型号（如 S6850-48X6C，用于不支持特性拦截）

    Returns:
        校验通过的命令列表；识别失败(unknown)时按宽泛规则放行，不破坏现有功能
    """
    vendor = (vendor or 'unknown').lower()
    prefixes = _VALID_PREFIXES.get(vendor, _VALID_PREFIXES['unknown'])
    valid = []
    for cmd in commands:
        cmd_stripped = cmd.strip()
        if not cmd_stripped:
            continue
        # 1. 设备不支持特性拦截（仅交换机机型命中时生效，动态按型号判断）
        unsupported_msg = _check_unsupported_features(cmd_stripped, vendor, model)
        if unsupported_msg:
            import logging
            logging.getLogger('ai_ops').warning(
                '设备不支持特性，已拦截: %s → %s', cmd_stripped, unsupported_msg)
            continue
        # 2. 厂商白名单前缀校验
        if any(cmd_stripped.lower().startswith(p.lower()) for p in prefixes):
            valid.append(cmd)
        else:
            # 不在白名单内的命令不直接下发，记录日志
            import logging
            logging.getLogger('ai_ops').warning(
                '%s 命令预校验未通过，已过滤: %s', vendor, cmd_stripped)
    return valid


def _maybe_troubleshoot(conn: SSHConnection, ev: dict):
    cfg = get_cfg()
    if not cfg['app'].get('auto_troubleshoot', True):
        return
    engine = get_engine()
    if not engine.ready:
        return
    now = time.time()
    key = f"{ev.get('cmd')}|{ev.get('error')}"
    prev = LAST_TROUBLE.get(conn.sid)

    # 重复错误计数：同一 key 连续出现则 count+1
    is_repeat = False
    repeat_count = 1
    if prev and prev.get('key') == key:
        repeat_count = prev.get('count', 1) + 1
        is_repeat = True
    # 冷却期 20 秒内相同错误不重复触发（但重复计数仍累加）
    if prev and (now - prev.get('ts', 0) < 20) and not is_repeat:
        return
    # 重复超过 2 次：停止自动排错，仅提示用户
    if repeat_count > 2:
        if conn.emit:
            conn.emit({'type': 'ai_error', 'cmd': ev.get('cmd'), 'error': ev.get('error'),
                       'full': '', 'parsed': {
                           'cause': f'⚠ 同一错误已重复出现 {repeat_count} 次，自动修复已停止。请手动排查后再操作。',
                           'analysis': '多次自动修复均未解决该问题，继续自动下发命令可能导致死循环。建议人工登录设备确认当前视图和配置状态。',
                           'fix': [], 'risk': 'high',
                           'risk_note': '自动排错已暂停，请人工介入'}})
        LAST_TROUBLE[conn.sid] = {'ts': now, 'key': key, 'count': repeat_count}
        return

    LAST_TROUBLE[conn.sid] = {'ts': now, 'key': key, 'count': repeat_count}

    # 提取终端上下文（最近 30 行 + 当前视图/接口）
    terminal_ctx = ''
    if hasattr(conn, 'get_terminal_context'):
        terminal_ctx = conn.get_terminal_context()

    # 提取设备指纹（vendor/model），驱动动态命令校验与不支持特性拦截
    device_info = conn.get_device_info() if hasattr(conn, 'get_device_info') else {}
    vendor_key = (device_info.get('vendor') or 'unknown').lower()
    model = device_info.get('model') or ''

    def work():
        try:
            full, data = engine.troubleshoot(
                ev.get('cmd', ''), ev.get('error', ''), conn.ctx,
                terminal_context=terminal_ctx, is_repeat=is_repeat,
                device_info=device_info)
            # 动态命令预校验：按设备指纹 vendor 切换对应厂商白名单
            if data and isinstance(data.get('fix'), list):
                data['fix'] = _validate_commands(data['fix'], vendor_key, model)
            if conn.emit:
                conn.emit({'type': 'ai_error', 'cmd': ev.get('cmd'), 'error': ev.get('error'),
                           'full': full, 'parsed': data})
        except Exception:
            pass

    threading.Thread(target=work, daemon=True, name='troubleshoot-ai').start()


# ---------------------------------------------------------------------------
# 静态前端
# ---------------------------------------------------------------------------
if FRONTEND_DIR.exists():
    app.mount('/', StaticFiles(directory=str(FRONTEND_DIR), html=True), name='frontend')


def main():
    import uvicorn
    cfg = get_cfg()
    uvicorn.run('backend.main:app', host=cfg['app']['host'], port=cfg['app']['port'],
                log_level='info')


if __name__ == '__main__':
    main()
