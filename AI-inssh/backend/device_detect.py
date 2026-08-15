# -*- coding: utf-8 -*-
"""
设备类型探测模块
================
通过探测命令输出（show version / display version / uname -a / ver）的关键字识别：
厂商、操作系统、平台型号、版本、设备类型，供 AI 生成命令时使用。
"""

import re

# 探测命令（按顺序尝试，识别成功即停止）
PROBE_COMMANDS = ['show version', 'display version', 'uname -a', 'ver', 'show system']

# 识别规则：(正则, vendor, os, device_type)
DETECT_RULES = [
    # ---- Cisco ----
    (re.compile(r'Cisco IOS XE Software', re.I), 'Cisco', 'IOS XE', 'switch/router'),
    (re.compile(r'Cisco IOS Software', re.I), 'Cisco', 'IOS', 'switch/router'),
    (re.compile(r'Cisco IOS-XR Software', re.I), 'Cisco', 'IOS XR', 'router'),
    (re.compile(r'Cisco Nexus Operating System|NX-OS', re.I), 'Cisco', 'NX-OS', 'switch'),
    (re.compile(r'Cisco Catalyst|cisco WS-|cisco C\d+|Cisco ASA|Cisco Adaptive Security', re.I),
     'Cisco', 'IOS/ASA', 'firewall/switch'),
    (re.compile(r'\bCisco\b', re.I), 'Cisco', 'IOS', 'network device'),
    # ---- Huawei ----
    (re.compile(r'VRP \(R\) software|VRP Software|Huawei Versatile Routing Platform', re.I),
     'Huawei', 'VRP', 'switch/router'),
    (re.compile(r'\bHuawei\b', re.I), 'Huawei', 'VRP', 'network device'),
    # ---- H3C ----
    (re.compile(r'Comware Software|H3C Comware', re.I), 'H3C', 'Comware', 'switch/router'),
    (re.compile(r'\bH3C\b', re.I), 'H3C', 'Comware', 'network device'),
    # ---- Juniper ----
    (re.compile(r'JUNOS|Junos OS|\bJuniper\b', re.I), 'Juniper', 'Junos', 'router/switch'),
    # ---- Arista ----
    (re.compile(r'\bArista\b|EOS Software', re.I), 'Arista', 'EOS', 'switch'),
    # ---- MikroTik ----
    (re.compile(r'MikroTik|RouterOS', re.I), 'MikroTik', 'RouterOS', 'router'),
    # ---- Fortinet ----
    (re.compile(r'FortiGate|FortiOS', re.I), 'Fortinet', 'FortiOS', 'firewall'),
    # ---- Palo Alto ----
    (re.compile(r'PAN-OS|Palo Alto Networks', re.I), 'PaloAlto', 'PAN-OS', 'firewall'),
    # ---- Linux 发行版 ----
    (re.compile(r'\bUbuntu\b', re.I), 'Linux', 'Ubuntu', 'server'),
    (re.compile(r'\bDebian\b', re.I), 'Linux', 'Debian', 'server'),
    (re.compile(r'\bCentOS\b', re.I), 'Linux', 'CentOS', 'server'),
    (re.compile(r'\bRed Hat Enterprise Linux\b|\bRHEL\b', re.I), 'Linux', 'RHEL', 'server'),
    (re.compile(r'\bFedora\b', re.I), 'Linux', 'Fedora', 'server'),
    (re.compile(r'\bAlpine Linux\b|Alpine', re.I), 'Linux', 'Alpine', 'server'),
    (re.compile(r'OpenWrt|LEDE', re.I), 'Linux', 'OpenWrt', 'router'),
    (re.compile(r'BusyBox', re.I), 'Linux', 'BusyBox', 'embedded'),
    (re.compile(r'GNU/Linux|Linux version|linux.*kernel', re.I), 'Linux', 'Linux', 'server'),
    # ---- Windows ----
    (re.compile(r'Microsoft Windows|Windows Server|Windows 1[01]|Windows 8|Windows 7', re.I),
     'Windows', 'Windows', 'server/pc'),
    # ---- VMware ESXi ----
    (re.compile(r'VMware ESXi|VMkernel', re.I), 'VMware', 'ESXi', 'hypervisor'),
    # ---- 交换机/路由器通用特征 ----
    (re.compile(r'switchport|VLAN\s+\d+|Spanning Tree|STP\s+enabled', re.I), '未知', '未知', 'switch'),
    (re.compile(r'BGP|OSPF|Routing Information|route-map', re.I), '未知', '未知', 'router'),
]

VERSION_PATTERNS = [
    (re.compile(r'Version\s+([\w.()]+)', re.I), 1),
    (re.compile(r'VRP \(R\) software, Version\s+([\w.()]+)', re.I), 1),
    (re.compile(r'Linux\s+\S+\s+([\d.]+[-\w.]*)', re.I), 1),
    (re.compile(r'Software, Version\s+([\w.()]+)', re.I), 1),
    (re.compile(r'version\s+([\d.]+)', re.I), 1),
]

MODEL_PATTERNS = [
    (re.compile(r'(?:Cisco\s+)?(?:Catalyst\s+)?(WS-C\d+[\w-]*|C\d+[\w-]*|Nexus\s+\d+[\w-]*|ASA\s+\d+[\w-]*)', re.I), 1),
    (re.compile(r'Huawei\s+(\S+?)\s+(?:uptime|\d)', re.I), 1),
    (re.compile(r'(S\d{3,4}[\w-]*|CE\d{4}[\w-]*|AR\d{3}[\w-]*|NE\d+[\w-]*)\s+(?:uptime|uptime|\()', re.I), 1),
    (re.compile(r'(?:Model|型号)[:：]?\s*(\S+)', re.I), 1),
]


def detect_from_output(text: str, address: str = '', hostname: str = '') -> dict:
    """从探测输出识别设备上下文。"""
    ctx = {
        'vendor': '未知', 'os': '未知', 'platform': '未知', 'version': '未知',
        'hostname': hostname or '未知', 'address': address or '未知', 'device_type': '未知',
    }
    if not text:
        return ctx

    for pat, vendor, os_, dev_type in DETECT_RULES:
        if pat.search(text):
            ctx['vendor'] = vendor
            ctx['os'] = os_
            ctx['device_type'] = dev_type
            break

    for pat, g in VERSION_PATTERNS:
        m = pat.search(text)
        if m:
            ctx['version'] = m.group(g)
            break

    for pat, g in MODEL_PATTERNS:
        m = pat.search(text)
        if m:
            ctx['platform'] = m.group(g)
            break

    # 主机名：从提示符提取（如 SW1> / [SW1] / root@host）
    if hostname:
        ctx['hostname'] = hostname
    else:
        m = re.search(r'(?:^|\n)([\w.-]+)[>#]$', text)
        if m:
            ctx['hostname'] = m.group(1)

    return ctx


def paging_disable_command(ctx: dict):
    """根据厂商返回关闭分页的命令；不需要则返回 None。"""
    vendor, os_ = ctx.get('vendor'), ctx.get('os')
    if vendor == 'Cisco':
        return 'terminal length 0'
    if vendor == 'Huawei':
        return 'screen-length 0 temporary'
    if vendor == 'H3C':
        return 'screen-length disable'
    if vendor == 'Juniper':
        return 'set cli screen-length 0'
    if vendor == 'Arista':
        return 'terminal length 0'
    if vendor == 'Fortinet':
        return 'config system console\nset output standard\nend'
    return None
