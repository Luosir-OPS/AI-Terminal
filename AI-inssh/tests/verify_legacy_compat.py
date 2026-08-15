# -*- coding: utf-8 -*-
"""H3C 老算法兼容验证：legacy_compat 关 -> 复现 no acceptable host key；开 -> 连接成功"""
import sys
sys.path.insert(0, r"D:\XM\AI-inssh")

from backend.ssh_manager import SSHConnection
from backend.ssh_legacy import LegacyCompatTransport, register_legacy_algorithms

HOST, PORT, USER, PWD = '127.0.0.1', 2225, 'admin', 'admin123'

print('=== 场景1: legacy_compat=False（默认 Paramiko 算法）应失败 ===')
try:
    conn = SSHConnection('t1', {'host': HOST, 'port': PORT, 'username': USER,
                                'password': PWD, 'legacy_compat': False})
    conn.connect(timeout=10)
    print('  意外成功！本机 Paramiko 可能保留了 ssh-rsa')
    conn.close()
    compat_needed = False
except Exception as e:
    msg = str(e)
    print('  失败(预期):', msg[:120])
    compat_needed = 'Incompatible' in msg or 'host key' in msg or 'No acceptable' in msg or 'negotiation' in msg
    print('  是否为算法协商错误:', compat_needed)

print()
print('=== 场景2: legacy_compat=True（兼容 Transport）应成功 ===')
try:
    conn = SSHConnection('t2', {'host': HOST, 'port': PORT, 'username': USER,
                                'password': PWD, 'legacy_compat': True})
    conn.connect(timeout=10)
    print('  连接成功!')
    # 执行 display version 验证交互
    conn.send('display version\r')
    import time
    time.sleep(1.2)
    data = ''
    try:
        data = conn.channel.recv(8192).decode('utf-8', 'replace')
    except Exception:
        pass
    ok = 'H3C Comware Software' in data
    print('  display version 输出 H3C Comware:', ok)
    print('  输出片段:', repr(data[:120]))
    conn.close()
    if ok:
        print()
        print('H3C LEGACY COMPAT: ALL PASS')
        sys.exit(0)
    else:
        print()
        print('H3C LEGACY COMPAT: 连接成功但命令执行异常')
        sys.exit(1)
except Exception as e:
    print('  连接失败:', str(e)[:200])
    print()
    print('H3C LEGACY COMPAT: FAILED')
    sys.exit(1)
