# -*- coding: utf-8 -*-
"""全链路导入测试：验证三个后端模块可正常加载，无引用错误"""
import sys
sys.path.insert(0, 'D:\\XM\\AI-inssh')

# 1. ssh_manager：指纹方法存在
from backend.ssh_manager import SSHConnection
c = SSHConnection('t1', {'host': '1.2.3.4'})
assert hasattr(c, '_fingerprint_device'), '缺少 _fingerprint_device'
assert hasattr(c, 'get_device_info'), '缺少 get_device_info'
assert 'vendor' in c.device_info and 'model' in c.device_info
assert c.get_device_info()['vendor'] == 'unknown', '初始指纹应为 unknown'
print('[PASS] ssh_manager 指纹方法完整，初始降级 unknown')

# 2. ai_engine：Prompt 模板与注入函数
from backend.ai_engine import (AIEngine, SYSTEM_GENERATE, SYSTEM_TROUBLESHOOT,
                               format_device_info, format_ctx, vendor_hints_for)
di = format_device_info({'vendor': 'h3c', 'model': 'S6850', 'os_version': '7.1.070',
                         'device_type': 'switch'})
assert 'S6850' in di and 'h3c' in di and '禁止跨厂商混用' in di
ctx = {'vendor': 'H3C', 'os': 'Comware', 'platform': 'S6850', 'version': '7.1.070',
       'hostname': 'SW1', 'address': '1.2.3.4', 'device_type': 'switch'}
h3c_hint = vendor_hints_for(ctx)
assert 'Bridge-Aggregation' in h3c_hint, 'H3C 提示缺少聚合口约束'
assert 'port link-aggregation group' in h3c_hint, 'H3C 提示缺少聚合加入命令'
gen = SYSTEM_GENERATE.format(device_ctx=format_ctx(ctx), device_info=di,
                             vendor_hints=h3c_hint, terminal_context='')
assert '{device_info}' not in gen, 'generate 模板有未替换占位符'
print('[PASS] ai_engine Prompt 注入完整，无未替换占位符')

# 3. main：动态校验 + 连接联动（用 TestClient 冒烟）
from backend.main import app, _validate_commands
from fastapi.testclient import TestClient
client = TestClient(app)
r = client.get('/api/health')
assert r.status_code == 200 and r.json().get('ok')
print('[PASS] FastAPI 应用加载成功，/api/health 正常')

# 4. 指纹 -> 校验联动：识别 H3C S6850 后 Tunnel 被拦截
c._probe_buf = 'H3C Comware Software, Version 7.1.070\nH3C S6850-48X6C uptime'
info = c._fingerprint_device()
assert info['vendor'] == 'h3c' and 'S6850' in info['model']
ok = _validate_commands(['interface Tunnel 0', 'display version'], info['vendor'], info['model'])
assert 'interface Tunnel 0' not in ok and 'display version' in ok
print(f'[PASS] 指纹→校验联动: vendor={info["vendor"]}, model={info["model"]}, Tunnel 已拦截')

print('\nALL FULL IMPORT TESTS PASSED')
