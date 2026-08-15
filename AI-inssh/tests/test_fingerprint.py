# -*- coding: utf-8 -*-
"""设备指纹识别单元测试（临时验证脚本）"""
import sys
sys.path.insert(0, 'D:\\XM\\AI-inssh')
from backend.ssh_manager import SSHConnection

# 模拟 H3C S6850 输出
h3c_out = """
H3C Comware Software, Version 7.1.070, Release 6555P02
Copyright (c) 2004-2023 New H3C Technologies Co., Ltd. All rights reserved.
H3C S6850-48X6C uptime is 2 weeks, 3 days, 4 hours, 12 minutes
"""

# 华为 S5735 输出
hw_out = """
Huawei Versatile Routing Platform Software
VRP (R) software, Version 8.180 (S5735-L24T4X-A1 V200R019C10SPC500)
Copyright (c) 2012-2023 Huawei Technologies Co., Ltd.
S5735-L24T4X uptime is 1 week
"""

# Cisco 输出
cisco_out = """
Cisco IOS Software, C2960X Software (C2960X-UNIVERSALK9-M), Version 15.2(2)E7, RELEASE SOFTWARE
cisco WS-C2960X-24TS-L (APM86XXX) processor
"""

# 锐捷输出
ruijie_out = """
Ruijie RG-S2910-24GT4SFP switch
System description : Ruijie Network Switch RG-S2910-24GT4SFP
"""

# 未知输出（应降级不抛异常）
unknown_out = """
Welcome to the system
Last login: Tue Aug 15 10:00:00 2025
"""

cases = [
    ('H3C', h3c_out, 'h3c', 'S6850'),
    ('Huawei', hw_out, 'huawei', 'S5735'),
    ('Cisco', cisco_out, 'cisco', 'C2960X'),
    ('Ruijie', ruijie_out, 'ruijie', 'RG-S2910'),
    ('Unknown', unknown_out, 'unknown', ''),
]

ok = True
for name, out, exp_vendor, exp_model in cases:
    c = SSHConnection('test', {'host': '1.2.3.4'})
    c._probe_buf = out
    info = c._fingerprint_device()
    status = 'PASS' if (info['vendor'] == exp_vendor and (exp_model in info['model'] or exp_model == '')) else 'FAIL'
    if status == 'FAIL':
        ok = False
    print(f"[{status}] {name}: vendor={info['vendor']}, model={info['model']!r}, "
          f"os={info['os_version']!r}, type={info['device_type']}")

print('\nALL TESTS PASSED' if ok else '\nSOME TESTS FAILED')
sys.exit(0 if ok else 1)
