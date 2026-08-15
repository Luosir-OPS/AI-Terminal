
import httpx, json

BASE = 'http://127.0.0.1:8080'

# 1) 保存 AI 配置指向 mock LLM
r = httpx.post(BASE + '/api/config', json={'ai': {
    'base_url': 'http://127.0.0.1:18080/v1', 'api_key': 'sk-mock', 'model': 'mock-model'}}, timeout=5)
print('save config:', r.status_code, r.json())

# 2) 读取配置（应掩码 key）
r = httpx.get(BASE + '/api/config', timeout=5)
cfg = r.json()
print('get config: key=', repr(cfg['ai']['api_key']), 'model=', cfg['ai']['model'])

# 3) AI 测试
r = httpx.post(BASE + '/api/ai/test', timeout=20)
print('ai test:', r.status_code, r.json())

# 4) generate 模式 SSE
with httpx.stream('POST', BASE + '/api/ai/chat',
                  json={'mode': 'generate', 'text': '把 G0/0/1 口配置为 access，加入 vlan 10'},
                  timeout=30) as resp:
    events = []
    full = ''
    parsed = None
    for line in resp.iter_lines():
        if line.startswith('data:'):
            msg = json.loads(line[5:])
            events.append(msg.get('event'))
            if msg.get('event') == 'delta':
                full += msg.get('data', '')
            elif msg.get('event') == 'done':
                parsed = msg.get('parsed')
    print('generate events:', events)
    print('parsed commands:', parsed.get('commands') if parsed else None)
    print('risk:', parsed.get('risk') if parsed else None)
    print('verify:', parsed.get('verify') if parsed else None)
    assert parsed and len(parsed.get('commands', [])) >= 5, 'FAIL: generate parse'
    print('GENERATE OK')

# 5) troubleshoot 模式
with httpx.stream('POST', BASE + '/api/ai/chat',
                  json={'mode': 'troubleshoot', 'text': "% Invalid input detected at '^' marker.",
                        'command': 'show badcmd'}, timeout=30) as resp:
    parsed = None
    for line in resp.iter_lines():
        if line.startswith('data:'):
            msg = json.loads(line[5:])
            if msg.get('event') == 'done':
                parsed = msg.get('parsed')
    print('troubleshoot cause:', parsed.get('cause') if parsed else None)
    print('fix:', parsed.get('fix') if parsed else None)
    assert parsed and parsed.get('fix'), 'FAIL: troubleshoot'
    print('TROUBLESHOOT OK')

# 6) explain 模式
with httpx.stream('POST', BASE + '/api/ai/chat',
                  json={'mode': 'explain', 'command': 'show ip route bgp'}, timeout=30) as resp:
    parsed = None
    for line in resp.iter_lines():
        if line.startswith('data:'):
            msg = json.loads(line[5:])
            if msg.get('event') == 'done':
                parsed = msg.get('parsed')
    print('explain purpose:', parsed.get('purpose') if parsed else None)
    assert parsed and parsed.get('purpose'), 'FAIL: explain'
    print('EXPLAIN OK')

# 7) chat 模式
with httpx.stream('POST', BASE + '/api/ai/chat',
                  json={'mode': 'chat', 'text': '你好'}, timeout=30) as resp:
    text = ''.join(json.loads(line[5:]).get('data', '')
                   for line in resp.iter_lines() if line.startswith('data:')
                   and json.loads(line[5:]).get('event') == 'delta')
    print('chat reply:', text[:80])
    assert '自由对话' in text, 'FAIL: chat'
    print('CHAT OK')

print('ALL AI TESTS PASSED')
