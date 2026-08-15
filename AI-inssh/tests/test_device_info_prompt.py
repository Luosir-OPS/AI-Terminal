# -*- coding: utf-8 -*-
"""设备上下文注入测试：验证 device_info 注入后 Prompt 正常格式化"""
import sys
sys.path.insert(0, 'D:\\XM\\AI-inssh')
from backend.ai_engine import (SYSTEM_GENERATE, SYSTEM_TROUBLESHOOT,
                               format_ctx, format_device_info, vendor_hints_for)

# 1. 有指纹信息
di = {'vendor': 'h3c', 'model': 'S6850-48X6C', 'os_version': '7.1.070', 'device_type': 'switch/router'}
ctx = {'vendor': 'H3C', 'os': 'Comware', 'platform': 'S6850', 'version': '7.1.070',
       'hostname': 'SW1', 'address': '10.0.0.1', 'device_type': 'switch'}

gen = SYSTEM_GENERATE.format(device_ctx=format_ctx(ctx), device_info=format_device_info(di),
                             vendor_hints=vendor_hints_for(ctx), terminal_context='')
trb = SYSTEM_TROUBLESHOOT.format(device_ctx=format_ctx(ctx), device_info=format_device_info(di),
                                 terminal_context='')

assert 'S6850-48X6C' in gen and 'h3c' in gen, 'generate 应包含设备指纹'
assert 'S6850-48X6C' in trb and 'h3c' in trb, 'troubleshoot 应包含设备指纹'
assert '禁止跨厂商混用命令' in gen, 'generate 应包含强约束'
assert 'Bridge-Aggregation' in vendor_hints_for(ctx), 'H3C 提示应包含聚合口约束'
print('[PASS] 设备指纹注入 Prompt 正常')

# 2. 无指纹信息（降级）
gen2 = SYSTEM_GENERATE.format(device_ctx=format_ctx(None), device_info=format_device_info(None),
                              vendor_hints=vendor_hints_for(None), terminal_context='')
assert 'unknown' in gen2, '无指纹时应输出 unknown 降级'
assert '设备指纹未识别' in gen2, '应提示指纹未识别'
print('[PASS] 无指纹降级正常')

# 3. 华为设备不应出现 H3C 聚合口提示
hw_ctx = {'vendor': 'Huawei', 'os': 'VRP', 'platform': 'S5735', 'version': 'V200R019',
          'hostname': 'SW2', 'address': '10.0.0.2', 'device_type': 'switch'}
assert 'Bridge-Aggregation' not in vendor_hints_for(hw_ctx), '华为不应出现 H3C 聚合口约束'
print('[PASS] 厂商提示词隔离正确')

print('\nALL PROMPT TESTS PASSED')
