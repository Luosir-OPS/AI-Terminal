# -*- coding: utf-8 -*-
"""
SSH 会话管理模块
================
基于 Paramiko 封装交互式 SSH 终端会话：
  - 密码 / 私钥认证
  - 交互式 shell（pty，xterm-256color）
  - 后台读线程：实时推送输出、检测命令周期结束、识别终端报错
  - 设备探测线程：show version/display version/uname -a 识别厂商与版本
  - 可选 Netmiko 二次探测（关键字识别失败时）
"""

import re
import threading
import time

import paramiko

from .device_detect import PROBE_COMMANDS, detect_from_output, paging_disable_command
from .command_safety import find_error
from .ssh_legacy import LegacyCompatTransport

# 提示符正则：行尾出现 > # $ % 或 ]（覆盖华为/H3C 的 [Huawei] 方括号提示符、
# Linux 的 root@host:~# / user@host:~$ 形态）
PROMPT_RE = re.compile(r'(?:^|\n)[\w@.\[\]:~<>-]+[>#$%\]]\s*$')

# ANSI 转义清理
ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b\(B|\x1b[=>]|\r')


def _strip_ansi(text: str) -> str:
    return ANSI_RE.sub('', text).replace('\x00', '')


class SSHConnection:
    """单个 SSH 会话：连接、读写、探测、事件回调。"""

    def __init__(self, sid: str, params: dict):
        self.sid = sid
        self.params = params
        self.host = params.get('host', '')
        self.port = int(params.get('port') or 22)
        self.username = params.get('username', '')
        self.client: paramiko.SSHClient | None = None
        self.channel = None
        self.banner = ''
        self.closed = False
        self.emit = None          # 事件回调：emit(event_dict)
        self.ctx = {'vendor': '未知', 'os': '未知', 'platform': '未知', 'version': '未知',
                    'hostname': '未知', 'address': self.host, 'device_type': '未知'}
        # 设备指纹识别结果（英文键，供 AI 全链路注入）：
        #   vendor: h3c/huawei/cisco/ruijie/h3c_v5/linux/unknown（小写）
        #   model: 设备型号（如 S6850 / S5735 / WS-C2960X）
        #   os_version: OS 版本字符串（如 Comware Software, Version 7.1.070）
        #   device_type: switch / router / firewall / server / unknown
        self.device_info = {'vendor': 'unknown', 'model': '',
                            'os_version': '', 'device_type': 'unknown'}
        self._device_info_ready = False    # 指纹是否已识别完成（会话内缓存）
        self._reader_thread = None
        self._probe_thread = None
        self._lock = threading.Lock()
        # 命令周期跟踪
        self._cycle_buf = ''
        self._last_cmd = ''
        self._last_cmd_ts = 0.0
        self._probing = False
        self._probe_buf = ''          # 探测期间由 reader 累积的输出
        self._probe_done = threading.Event()
        # 终端历史缓冲区（最近 30 行，供 AI 上下文指代识别）
        self._history_lines: list[str] = []
        self._current_view = 'user'       # user / system / interface
        self._current_interface = ''      # 如 GigabitEthernet 1/0/3

    # ------------------------------------------------------------------
    # 连接
    # ------------------------------------------------------------------
    def connect(self, timeout: float = 12.0) -> None:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs = dict(
            hostname=self.host, port=self.port, username=self.username,
            password=self.params.get('password') or None,
            key_filename=self.params.get('key_file') or None,
            pkey=self._load_pkey(),
            timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
            look_for_keys=False, allow_agent=False,
            compress=True,
        )
        # 老旧设备兼容模式（config.json app.legacy_compat，默认开启）：
        # 使用扩展旧算法的 Transport，解决 H3C/华为等设备
        # "Incompatible ssh peer (no acceptable host key)" 协商失败
        if self.params.get('legacy_compat', True):
            kwargs['transport_factory'] = LegacyCompatTransport
        client.connect(**kwargs)
        channel = client.invoke_shell(term='xterm-256color', width=120, height=32)
        channel.settimeout(0.2)
        self.client = client
        self.channel = channel
        # 读 banner
        time.sleep(0.8)
        try:
            self.banner = channel.recv(8192).decode('utf-8', 'replace')
        except Exception:
            self.banner = ''

    def _load_pkey(self):
        key_data = self.params.get('key_data')
        if not key_data:
            return None
        for cls in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey, paramiko.DSSKey):
            try:
                return cls.from_private_key(__import__('io').StringIO(key_data),
                                            password=self.params.get('passphrase') or None)
            except Exception:
                continue
        raise paramiko.AuthenticationException('无法解析私钥（支持 RSA/Ed25519/ECDSA/DSA）')

    # ------------------------------------------------------------------
    # 读写
    # ------------------------------------------------------------------
    def send(self, data: str) -> None:
        if self.channel and not self.closed:
            try:
                self.channel.send(data.encode('utf-8'))
            except Exception:
                pass

    def resize(self, cols: int, rows: int) -> None:
        if self.channel and not self.closed:
            try:
                self.channel.resize_pty(width=max(cols, 20), height=max(rows, 5))
            except Exception:
                pass

    def record_command(self, cmd: str) -> None:
        """记录刚下发的命令，用于周期结束后的错误归因。"""
        self._last_cmd = cmd
        self._last_cmd_ts = time.time()
        self._cycle_buf = ''
        self._probing = False

    def close(self) -> None:
        self.closed = True
        try:
            if self.channel:
                self.channel.close()
        except Exception:
            pass
        try:
            if self.client:
                self.client.close()
        except Exception:
            pass
        if self.emit:
            try:
                self.emit({'type': 'closed', 'reason': '连接已关闭'})
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 读线程
    # ------------------------------------------------------------------
    def start_reader(self) -> None:
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True,
                                               name=f'ssh-reader-{self.sid}')
        self._reader_thread.start()

    def _reader_loop(self) -> None:
        while not self.closed:
            try:
                data = self.channel.recv(4096)
            except Exception:
                if self.closed:
                    break
                time.sleep(0.05)
                continue
            if not data:
                break
            text = data.decode('utf-8', 'replace')
            if self.emit:
                try:
                    self.emit({'type': 'output', 'data': text})
                except Exception:
                    pass
            self._update_history(text)
            self._feed_cycle(text)
        # 连接断开
        self.closed = True
        if self.emit:
            try:
                self.emit({'type': 'closed', 'reason': '远端连接已断开'})
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 终端历史缓冲区 & 上下文提取
    # ------------------------------------------------------------------
    # H3C Comware V7 提示符正则：[hostname-GigabitEthernet1/0/1] / [hostname] / <hostname>
    _VIEW_RE = re.compile(
        r'(?:^|\n)'
        r'(?:'
        r'\[(?P<sys_host>[\w.-]+)-(?P<iface>[\w./-]+)\]'   # 接口视图
        r'|\[(?P<sys_only>[\w.-]+)\]'                        # 系统视图
        r'|<(?P<user>[\w.-]+)>'                                # 用户视图
        r')'
        r'\s*$'
    )

    def _update_history(self, text: str) -> None:
        """将终端输出按行追加到历史缓冲区（保留最近 30 行），并解析当前视图/接口。"""
        clean = _strip_ansi(text)
        for line in clean.split('\n'):
            stripped = line.strip()
            if not stripped:
                continue
            self._history_lines.append(stripped)
        # 保持最近 30 行
        if len(self._history_lines) > 30:
            self._history_lines = self._history_lines[-30:]
        # 从最新行反向查找提示符，更新当前视图和接口
        for line in reversed(self._history_lines):
            m = self._VIEW_RE.search(line)
            if m:
                if m.group('iface'):
                    self._current_view = 'interface'
                    self._current_interface = m.group('iface')
                elif m.group('sys_only'):
                    self._current_view = 'system'
                    self._current_interface = ''
                elif m.group('user'):
                    self._current_view = 'user'
                    self._current_interface = ''
                break

    def get_terminal_context(self) -> str:
        """返回格式化的终端上下文摘要，供 AI Prompt 注入。"""
        lines = self._history_lines[-30:]
        if not lines:
            return ''
        parts = [f'- 当前视图: {self._current_view}']
        if self._current_interface:
            parts.append(f'- 当前接口: {self._current_interface}')
        parts.append('- 最近终端输出（最后 30 行）:')
        parts.extend(lines)
        return '\n'.join(parts)

    def _feed_cycle(self, text: str) -> None:
        """累积当前命令周期输出；检测到提示符则周期结束，触发错误检查。"""
        if self._probing:
            # 探测阶段：reader 统一读数并共享给 probe 线程，避免竞争
            self._probe_buf += text
            if len(self._probe_buf) > 12000:
                self._probe_buf = self._probe_buf[-12000:]
            return
        if not self._last_cmd:
            return
        self._cycle_buf += text
        if len(self._cycle_buf) > 8000:
            self._cycle_buf = self._cycle_buf[-8000:]
        clean = _strip_ansi(self._cycle_buf).rstrip()
        if not clean:
            return
        if PROMPT_RE.search(clean):
            self._finish_cycle()

    def _finish_cycle(self) -> None:
        buf, cmd = self._cycle_buf, self._last_cmd
        self._cycle_buf = ''
        self._last_cmd = ''
        clean = _strip_ansi(buf)
        if not cmd or not clean:
            return
        # 记录最近一次命令执行结果，供 AI 上下文回传
        self.last_output = {'cmd': cmd, 'output': clean[-3000:]}
        if self.emit:
            try:
                self.emit({'type': 'cmd_output', 'cmd': cmd, 'output': clean[-3000:]})
            except Exception:
                pass
        err = find_error(clean)
        if err and self.emit:
            try:
                self.emit({
                    'type': 'error',
                    'cmd': cmd,
                    'error': err,
                    'output': clean[-4000:],
                })
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 设备探测
    # ------------------------------------------------------------------
    def start_probe(self) -> None:
        self._probe_thread = threading.Thread(target=self._probe_loop, daemon=True,
                                              name=f'ssh-probe-{self.sid}')
        self._probe_thread.start()

    def _probe_loop(self) -> None:
        time.sleep(0.5)
        self._probing = True
        self._probe_buf = ''
        try:
            for cmd in PROBE_COMMANDS:
                if self.closed:
                    return
                self.send(cmd + '\r')
                # 等待输出（reader 线程负责读并写入 _probe_buf）
                for _ in range(7):
                    if self.closed:
                        return
                    time.sleep(0.4)
                    ctx = detect_from_output(_strip_ansi(self._probe_buf), address=self.host)
                    if ctx['vendor'] != '未知':
                        break
                if ctx['vendor'] != '未知':
                    break
        finally:
            self._probing = False

        if self.closed:
            return

        if ctx['vendor'] == '未知':
            ctx = self._netmiko_detect(ctx)

        self.ctx = ctx
        if self.emit:
            try:
                self.emit({'type': 'detect', 'ctx': ctx})
            except Exception:
                pass

        # 关闭分页，提升体验
        disable = paging_disable_command(ctx)
        if disable:
            time.sleep(0.3)
            for line in disable.split('\n'):
                self.send(line + '\r')
                time.sleep(0.4)

        # 设备指纹识别：基于已收集的探测输出做精细化解析，缓存到 device_info
        self._fingerprint_device()

    def _netmiko_detect(self, ctx: dict) -> dict:
        """关键字识别失败时，用 Netmiko autodetect 二次探测（整体 20s 上限）。
        默认关闭（config.json app.use_netmiko_detect=true 可开启），因为
        autodetect 会逐个尝试大量平台，耗时较长。"""
        try:
            from .config import load as _load
            if not _load().get('app', {}).get('use_netmiko_detect'):
                return ctx
            from netmiko import ConnectHandler
        except Exception:
            return ctx
        result = {'ctx': ctx}

        def work():
            try:
                dev = {
                    'device_type': 'autodetect',
                    'host': self.host, 'port': self.port, 'username': self.username,
                    'password': self.params.get('password') or None,
                    'key_file': self.params.get('key_file') or None,
                    'conn_timeout': 4, 'timeout': 5, 'fast_cli': True, 'banner_timeout': 8,
                }
                nc = ConnectHandler(**dev)
                try:
                    device_type = nc.device_type
                    if device_type and device_type != 'autodetect':
                        vendor = device_type.split('_')[0]
                        if vendor in ('cisco', 'huawei', 'h3c', 'juniper', 'arista', 'linux'):
                            result['ctx'] = {
                                **ctx,
                                'vendor': vendor.capitalize(),
                                'os': device_type,
                                'device_type': 'network device',
                            }
                finally:
                    try:
                        nc.disconnect()
                    except Exception:
                        pass
            except Exception:
                pass

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(timeout=20)
        return result['ctx']

    # ------------------------------------------------------------------
    # 设备指纹识别（厂商 / 型号 / OS版本 / 设备类型）
    # ------------------------------------------------------------------
    # 厂商指纹正则：(输出文本, vendor标识, 设备类型)
    _FINGERPRINT_RULES = [
        # ---- H3C Comware V7 ----
        (re.compile(r'H3C Comware Software|Comware Software, Version\s+7\.', re.I),
         'h3c', 'switch/router'),
        # ---- H3C Comware V5（旧版）----
        (re.compile(r'H3C Comware Platform Software|Comware Software, Version\s+5\.', re.I),
         'h3c_v5', 'switch/router'),
        # ---- 华为 VRP ----
        (re.compile(r'Huawei Versatile Routing Platform|VRP \(R\) software|VRP Software', re.I),
         'huawei', 'switch/router'),
        # ---- 锐捷 ----
        (re.compile(r'Ruijie|RG-S\d+|锐捷', re.I), 'ruijie', 'switch/router'),
        # ---- Cisco IOS / NX-OS ----
        (re.compile(r'Cisco IOS Software|Cisco IOS-XE|Cisco IOS XE', re.I), 'cisco', 'switch/router'),
        (re.compile(r'Cisco Nexus Operating System|NX-OS', re.I), 'cisco', 'switch'),
        (re.compile(r'Cisco Adaptive Security|Cisco ASA', re.I), 'cisco', 'firewall'),
        # ---- Juniper ----
        (re.compile(r'JUNOS|Junos OS', re.I), 'juniper', 'router/switch'),
        # ---- 防火墙 ----
        (re.compile(r'FortiGate|FortiOS', re.I), 'fortinet', 'firewall'),
        (re.compile(r'PAN-OS|Palo Alto', re.I), 'paloalto', 'firewall'),
        # ---- Linux ----
        (re.compile(r'GNU/Linux|Linux version|Ubuntu|Debian|CentOS|RHEL', re.I), 'linux', 'server'),
    ]

    # 型号提取正则（按厂商细化）
    _MODEL_RULES = [
        # H3C：S6850-48X6C / S5130S-28P-EI 等
        (re.compile(r'\b(S\d{3,4}[A-Z0-9-]*[A-Z0-9])\b', re.I), 'h3c'),
        # 华为：S5735-L24T4X / CE6850 等
        (re.compile(r'\b(S\d{3,4}[A-Z0-9-]*[A-Z0-9])\b', re.I), 'huawei'),
        # Cisco：WS-C2960X-24TS / C9300-24P 等
        (re.compile(r'\b(WS-C\d+[A-Z0-9-]*|C\d{4}[A-Z0-9-]*)\b', re.I), 'cisco'),
        # 锐捷：RG-S2910-24GT4SFP 等
        (re.compile(r'\b(RG-S\d+[A-Z0-9-]*)\b', re.I), 'ruijie'),
        # 通用兜底：Model / 型号 / Hardware 关键字后的单词
        (re.compile(r'(?:Model|型号|Hardware)[:：]?\s*([A-Za-z0-9][A-Za-z0-9-]{2,})', re.I), 'any'),
    ]

    # OS 版本提取正则
    _OS_VERSION_RULES = [
        (re.compile(r'Comware Software, Version\s+([\d.]+[^\r\n,]*)', re.I), 'h3c'),
        (re.compile(r'VRP \(R\) software, Version\s+([\d.]+[^\r\n,]*)', re.I), 'huawei'),
        (re.compile(r'Cisco IOS Software.*?Version\s+([\d.()a-zA-Z]+)', re.I), 'cisco'),
        (re.compile(r'Software, Version\s+([\d.]+[^\r\n,]*)', re.I), 'any'),
        (re.compile(r'Linux\s+\S+\s+([\d.]+[^\r\n]*)', re.I), 'linux'),
    ]

    def _fingerprint_device(self) -> dict:
        """设备指纹识别：基于探测输出解析厂商/型号/OS版本/设备类型。

        探测策略（已有探测输出优先，缺失则主动执行）：
          ① 优先解析 display version 输出（H3C/华为/锐捷）
          ② 无结果时 fallback 解析 show version 输出（Cisco/华三V5）
        结果缓存到 self.device_info，识别失败 vendor='unknown'，不抛异常。
        返回 device_info 字典。
        """
        if self._device_info_ready:
            return self.device_info

        info = {'vendor': 'unknown', 'model': '',
                'os_version': '', 'device_type': 'unknown'}

        # ① 从已有探测缓冲中收集输出（probe_buf + banner）
        raw = ''
        try:
            raw += _strip_ansi(self._probe_buf or '')
        except Exception:
            pass
        if self.banner:
            raw += '\n' + _strip_ansi(self.banner)
        # 如果输出为空且会话仍存活，主动补发探测命令等待响应
        if not raw.strip() and not self.closed and self.channel:
            try:
                self._probing = True
                for cmd in ('display version', 'show version'):
                    if self.closed:
                        break
                    self._probe_buf = ''
                    self.send(cmd + '\r')
                    for _ in range(6):
                        if self.closed:
                            break
                        time.sleep(0.4)
                        if _strip_ansi(self._probe_buf).strip():
                            break
                    raw += _strip_ansi(self._probe_buf or '')
                    if self._match_fingerprint(raw):
                        break
                self._probing = False
            except Exception:
                self._probing = False

        # ② 正则匹配厂商与设备类型
        for pat, vendor, dev_type in self._FINGERPRINT_RULES:
            if pat.search(raw):
                info['vendor'] = vendor
                info['device_type'] = dev_type
                break

        # ③ 提取设备型号
        for pat, vendor_tag in self._MODEL_RULES:
            m = pat.search(raw)
            if m and (vendor_tag == 'any' or info['vendor'] == vendor_tag or info['vendor'] == 'unknown'):
                info['model'] = m.group(1)
                break

        # ④ 提取 OS 版本
        for pat, vendor_tag in self._OS_VERSION_RULES:
            m = pat.search(raw)
            if m and (vendor_tag == 'any' or info['vendor'] == vendor_tag or info['vendor'] == 'unknown'):
                info['os_version'] = m.group(1).strip()
                break

        # ⑤ 已知型号的 OS 版本兜底补全（无版本字符串时）
        if not info['os_version']:
            if info['vendor'] == 'h3c' and info['model']:
                info['os_version'] = 'Comware V7'
            elif info['vendor'] == 'huawei' and info['model']:
                info['os_version'] = 'VRP'
            elif info['vendor'] == 'h3c_v5' and info['model']:
                info['os_version'] = 'Comware V5'

        self.device_info = info
        self._device_info_ready = True

        # 同步回 ctx（兼容旧链路：AI 提示词 / 前端状态栏）
        if info['vendor'] != 'unknown':
            vendor_map = {'h3c': 'H3C', 'h3c_v5': 'H3C', 'huawei': 'Huawei',
                          'cisco': 'Cisco', 'ruijie': 'Ruijie', 'juniper': 'Juniper',
                          'fortinet': 'Fortinet', 'paloalto': 'PaloAlto', 'linux': 'Linux'}
            self.ctx['vendor'] = vendor_map.get(info['vendor'], self.ctx['vendor'])
            if info['model'] and (self.ctx['platform'] == '未知' or not self.ctx.get('platform')):
                self.ctx['platform'] = info['model']
            if info['os_version']:
                self.ctx['version'] = info['os_version']
            if info['device_type'] != 'unknown':
                self.ctx['device_type'] = info['device_type']

        return info

    def _match_fingerprint(self, raw: str) -> bool:
        """判断文本是否已能识别出厂商指纹（供探测循环提前结束）。"""
        return any(pat.search(raw) for pat, _, _ in self._FINGERPRINT_RULES)

    def get_device_info(self) -> dict:
        """公共方法：返回设备指纹识别结果（vendor/model/os_version/device_type）。

        识别尚未完成时返回当前缓存（可能为 unknown），不阻塞、不抛异常。
        """
        return dict(self.device_info)
