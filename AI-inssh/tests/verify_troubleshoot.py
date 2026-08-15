# -*- coding: utf-8 -*-
"""真实 qwen-max 排错链路验证：模拟用户 journalctl 语法错误场景"""
import json, sys, httpx
sys.path.insert(0, r"D:\XM\AI-inssh")

BASE = 'http://127.0.0.1:8080'

# 场景：用户执行了 journalctl -p err -S "-1 hour ago" 报 Failed to parse timestamp
with httpx.stream('POST', BASE + '/api/ai/chat',
                  json={
                      'mode': 'troubleshoot',
                      'text': "journalctl: invalid option -- 'S'\nFailed to parse timestamp: -1 hour ago",
                      'command': 'journalctl -p err -S "-1 hour ago"',
                      'last_output': 'journalctl: invalid option -- S',
                  }, timeout=60) as resp:
    full = ''
    parsed = None
    parse_failed = False
    for line in resp.iter_lines():
        if line.startswith('data:'):
            msg = json.loads(line[5:])
            if msg.get('event') == 'delta':
                full += msg.get('data', '')
            elif msg.get('event') == 'done':
                parsed = msg.get('parsed')
                parse_failed = bool(parsed and parsed.get('parse_failed'))
            elif msg.get('event') == 'error':
                print('AI ERROR:', msg.get('message'))
                sys.exit(1)
    print('=== 解析结果 ===')
    print('cause   :', (parsed or {}).get('cause'))
    print('analysis:', ((parsed or {}).get('analysis') or '')[:120])
    print('fix     :', (parsed or {}).get('fix'))
    print('risk    :', (parsed or {}).get('risk'))
    print('risk_note:', (parsed or {}).get('risk_note'))
    print('parse_failed:', parse_failed)

    assert parsed is not None, 'parsed is None'
    assert not parse_failed, '解析失败！'
    assert (parsed.get('cause') or '').strip(), 'cause 为空'
    fix = parsed.get('fix') or []
    assert len(fix) >= 1, '没有修复命令'
    assert 1 <= len(fix) <= 3, f'fix 数量 {len(fix)} 超出 1-3 范围'
    # 检查修复命令语法：不得再出现 -S 选项
    for cmd in fix:
        assert '-S ' not in cmd and cmd.strip().startswith('journalctl'), f'修复命令语法可疑: {cmd}'
        assert '--since' in cmd or '--until' in cmd or '-n ' in cmd or 'systemctl' in cmd, f'修复命令不合理: {cmd}'
    print()
    print('REAL AI TROUBLESHOOT ALL PASS')
