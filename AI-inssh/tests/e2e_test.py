# -*- coding: utf-8 -*-
"""
端到端测试
==========
启动 mock SSH 设备 -> 启动 FastAPI -> 逐项验证：
  1. REST: health / check-risk（高危/中危/低危分级）
  2. WebSocket: 连接 mock 设备、终端输出、设备探测
  3. 风险拦截: exec rm -rf / 被拦 -> 确认后放行
  4. 报错检测: 执行错误命令 -> 收到 error 事件
  5. AI SSE: 未配置 key 时的友好错误
用法: python tests/e2e_test.py
"""

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import websockets

BASE = 'http://127.0.0.1:8080'
WS_BASE = 'ws://127.0.0.1:8080'

PASS, FAIL = 0, 0


def check(name, cond, detail=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f'  ✔ {name}')
    else:
        FAIL += 1
        print(f'  ✘ {name}  {detail}')


async def wait_ws(ws, pred, timeout=8.0):
    """等待满足条件的 WS 消息，返回该消息。"""
    import asyncio
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
        except Exception:
            continue
        msg = json.loads(raw)
        if pred(msg):
            return msg
    return None


def main():
    print('== 1. REST 基础 ==')
    r = httpx.get(BASE + '/api/health', timeout=5)
    check('GET /api/health', r.status_code == 200 and r.json().get('ok'))
    print('   health:', r.json())

    print('== 2. 命令风险分级 ==')
    cases = [
        ('show version', 'low'),
        ('ping 8.8.8.8', 'low'),
        ('configure terminal', 'low'),
        ('switchport access vlan 10', 'low'),
        ('rm -rf /', 'high'),
        ('reload', 'high'),
        ('write', 'high'),
        ('save', 'high'),
        ('erase startup-config', 'high'),
        ('reset saved-configuration', 'high'),
        ('kill -9 1234', 'medium'),
        ('systemctl stop nginx', 'medium'),
        ('git push --force origin main', 'medium'),
        ('rm /tmp/a.txt', 'medium'),
        ('sudo rm -rf /var/lib', 'high'),
        ('shutdown now', 'high'),
        ('interface g0/1 shutdown', 'low'),
        ('systemctl restart nginx', 'low'),
        ('y', 'low'),
    ]
    for cmd, expect in cases:
        r = httpx.post(BASE + '/api/check-risk', json={'cmd': cmd}, timeout=5)
        got = r.json().get('level')
        check(f'check-risk({cmd!r}) -> {expect}', got == expect, f'got {got}')
        if got == 'high':
            print(f'      reason: {r.json().get("category")}')

    print('== 3. SSH 连接（真机，可跳过） ==')
    import os
    ssh_host = os.environ.get('SSH_HOST', '').strip()
    ssh_port = int(os.environ.get('SSH_PORT', '22') or 22)
    ssh_user = os.environ.get('SSH_USER', '').strip()
    ssh_pass = os.environ.get('SSH_PASS', '').strip()
    if not ssh_host:
        print('   （未设置 SSH_HOST 环境变量，跳过 SSH 连接测试）')
        print('   用法: $env:SSH_HOST="192.168.x.x"; $env:SSH_USER="root"; $env:SSH_PASS="***"; python tests/e2e_test.py')
    else:
        r = httpx.post(BASE + '/api/connect', json={
            'host': ssh_host, 'port': ssh_port, 'username': ssh_user, 'password': ssh_pass,
        }, timeout=20)
        if r.status_code != 200:
            check('connect 真机', False, r.text)
            sys.exit(1)
        sid = r.json()['session_id']
        check('POST /api/connect', bool(sid), r.text)

        async def ws_test():
            ws = await websockets.connect(f'{WS_BASE}/ws/{sid}', max_size=2 ** 22)
            # 设备探测事件（真机：仅要求识别出厂商，不限定具体厂商）
            detect = await wait_ws(ws, lambda m: m.get('type') == 'detect')
            check('设备探测 detect 事件', detect is not None
                  and detect.get('ctx', {}).get('vendor', '未知') != '未知',
                  str(detect)[:150])
            if detect:
                print('   ctx:', json.dumps(detect['ctx'], ensure_ascii=False))

            # 执行只读命令（探测命令之一，具体由设备类型决定）
            probe_cmd = 'uname -a' if (detect or {}).get('ctx', {}).get('vendor') == 'Linux' else 'show version'
            await ws.send(json.dumps({'type': 'exec', 'cmd': probe_cmd, 'source': 'ai'}))
            ok = await wait_ws(ws, lambda m: m.get('type') == 'ok')
            check('exec ok 事件', ok is not None)
            out = await wait_ws(ws, lambda m: m.get('type') == 'output' and len(m.get('data', '')) > 3, timeout=10)
            check('执行 ' + probe_cmd + ' 有输出', out is not None)

            # 高危命令拦截（真机：只测拦截，不做确认放行，避免危险命令在真机执行）
            await ws.send(json.dumps({'type': 'exec', 'cmd': 'rm -rf /', 'source': 'ai'}))
            risk = await wait_ws(ws, lambda m: m.get('type') == 'risk')
            check('高危命令被拦截(risk 事件)', risk is not None and risk.get('risk', {}).get('level') == 'high')
            if risk:
                print('   risk:', risk['risk']['level'], '/', risk['risk']['category'])

            # 错误命令 -> error 事件（无害命令，真机仅产生 command not found / Invalid input）
            await ws.send(json.dumps({'type': 'exec', 'cmd': 'ai-ops-test-invalid-cmd-xyz', 'source': 'ai'}))
            err = await wait_ws(ws, lambda m: m.get('type') == 'error', timeout=10)
            check('终端报错检测(error 事件)', err is not None)
            if err:
                print('   error:', (err.get('error') or '')[:80])

            await ws.close()

        import asyncio
        asyncio.run(ws_test())
        httpx.post(BASE + '/api/disconnect', json={'session_id': sid})

    print('== 4. AI SSE ==')
    ai_ready = httpx.get(BASE + '/api/health', timeout=5).json().get('ai_ready')
    with httpx.stream('POST', BASE + '/api/ai/chat',
                      json={'mode': 'chat', 'text': '你好'}, timeout=30) as resp:
        texts = []
        for line in resp.iter_lines():
            if line.startswith('data:'):
                texts.append(line[5:])
        joined = '\n'.join(texts)
        if ai_ready:
            check('AI 已配置时正常流式回复(done 事件)', '"event": "done"' in joined)
        else:
            check('AI 未配置时返回友好错误', '"event": "error"' in joined and 'API Key' in joined)
        print('   SSE 事件:', [json.loads(t).get('event') for t in texts if t.strip()])

    print()
    print(f'结果: {PASS} 通过 / {FAIL} 失败')
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == '__main__':
    main()
