# -*- coding: utf-8 -*-
"""动态命令校验测试：验证按 vendor 切换白名单 + 交换机不支持特性拦截"""
import sys
sys.path.insert(0, 'D:\\XM\\AI-inssh')
from backend.main import _validate_commands

# 1. H3C S6850 交换机：合法命令放行
ok = _validate_commands(
    ['system-view', 'interface GigabitEthernet 1/0/3',
     'port link-aggregation group 1', 'display link-aggregation verbose'],
    'h3c', 'S6850-48X6C')
assert len(ok) == 4, f'H3C 合法命令应全部放行: {ok}'
print('[PASS] H3C 合法命令全部放行')

# 2. H3C S6850 交换机：Tunnel 命令应被拦截（不支持特性）
ok2 = _validate_commands(['interface Tunnel 0', 'display version'], 'h3c', 'S6850-48X6C')
assert 'interface Tunnel 0' not in ok2, 'S6850 不应放行 Tunnel 命令'
assert 'display version' in ok2, 'display version 应放行'
print('[PASS] S6850 Tunnel 命令被拦截，常规命令放行')

# 3. H3C 路由器型号（无交换机关键字）：Tunnel 放行
ok3 = _validate_commands(['interface Tunnel 0'], 'h3c', 'MSR3610')
assert 'interface Tunnel 0' in ok3, 'MSR 路由器应放行 Tunnel'
print('[PASS] MSR 路由器 Tunnel 命令放行')

# 4. 华为 S5735：华为语法放行，Cisco 语法（switchport）过滤
ok4 = _validate_commands(['system-view', 'interface GigabitEthernet0/0/1',
                          'port link-type access', 'switchport mode access'],
                         'huawei', 'S5735-L24T4X')
assert 'port link-type access' in ok4, '华为 port link-type 应放行'
assert 'switchport mode access' not in ok4, 'Cisco switchport 不应出现在华为白名单'
print('[PASS] 华为白名单正确过滤 Cisco 语法')

# 5. Cisco：show/configure terminal 放行
ok5 = _validate_commands(['show version', 'configure terminal',
                          'interface GigabitEthernet0/1', 'switchport mode access'],
                         'cisco', 'WS-C2960X-24TS')
assert len(ok5) == 4, f'Cisco 命令应全部放行: {ok5}'
print('[PASS] Cisco 白名单正常')

# 6. unknown 降级：宽泛放行，不破坏连接
ok6 = _validate_commands(['display version', 'show ip route'], 'unknown', '')
assert len(ok6) == 2, f'unknown 降级应放行: {ok6}'
print('[PASS] unknown 识别失败降级正常')

print('\nALL DYNAMIC VALIDATE TESTS PASSED')
