# -*- coding: utf-8 -*-
"""
H3C 老算法模拟器（验证老旧设备兼容模式）
==========================================
模拟只支持旧算法（ssh-rsa 主机密钥 / diffie-hellman-group14-sha1 KEX /
aes128-cbc 加密 / hmac-sha1 MAC）的 H3C Comware 交换机。
新版本 Paramiko 默认移除了这些算法，直接连接会报：
  Incompatible ssh peer (no acceptable host key)
用法: python tests/h3c_legacy_mock.py   端口 2225，账号 admin/admin123
"""

import socket
import threading

import paramiko

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.ssh_legacy import LegacyCompatTransport  # noqa: E402

PORT = 2225
USERNAME, PASSWORD = 'admin', 'admin123'


class LegacyServerTransport(LegacyCompatTransport):
    """模拟老设备的 Transport：完整注册旧算法能力后，只提供旧算法。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 只提供 ssh-rsa 主机密钥（老设备行为）
        self._preferred_keys = ('ssh-rsa',)
        self._preferred_pubkeys = ('ssh-rsa',)
        # 旧 KEX（实现由 ssh_legacy 注册）
        self._preferred_kex = (
            'diffie-hellman-group14-sha1',
            'diffie-hellman-group-exchange-sha1',
        )
        # 旧加密 / MAC
        self._preferred_ciphers = ('aes128-cbc', '3des-cbc')
        self._preferred_macs = ('hmac-sha1',)


class H3CComware(paramiko.ServerInterface):
    """模拟 H3C Comware 交换机 CLI。"""

    def __init__(self):
        self.event = threading.Event()
        self.config = False

    def check_auth_password(self, username, password):
        if username == USERNAME and password == PASSWORD:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return 'password'

    def check_channel_request(self, kind, chanid):
        if kind == 'session':
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_shell_request(self, channel):
        self.event.set()
        return True

    def check_channel_pty_request(self, channel, term, w, h, pw, ph, modes):
        return True

    def check_channel_window_change_request(self, channel, w, h, pw, ph):
        return True

    def prompt(self):
        return '[H3C]' if self.config else '<H3C>'

    def handle_line(self, chan, line):
        line = line.strip()
        out = []
        if not line:
            out += ['', self.prompt()]
            self._write(chan, out)
            return
        if line == 'system-view':
            self.config = True
            out += ['Enter system view, return user view with Ctrl+Z.', '[H3C]']
            self._write(chan, out)
            return
        if line in ('quit', 'return'):
            self.config = False
            out += ['<H3C>']
            self._write(chan, out)
            return
        if line.startswith('display version'):
            out += [
                'H3C Comware Software, Version 7.1.070, Release 1118P06',
                'Copyright (c) 2004-2021 New H3C Technologies Co., Ltd. All rights reserved.',
                '',
                'H3C S5130S-28P-EI uptime is 200 days, 3 hours, 22 minutes',
                '',
                self.prompt(),
            ]
            self._write(chan, out)
            return
        if line.startswith('display vlan'):
            out += [
                'VLAN ID  Name       Type     Status',
                '1        VLAN 0001  Common   STATIC',
                '10       SALES      Common   STATIC',
                '20       IT         Common   STATIC',
                '',
                self.prompt(),
            ]
            self._write(chan, out)
            return
        if line.startswith('display current-configuration') or line.startswith('display cur'):
            out += [
                'sysname H3C',
                '#',
                'interface GigabitEthernet1/0/1',
                ' port link-type access',
                ' port access vlan 10',
                '#',
                'return',
                '',
                self.prompt(),
            ]
            self._write(chan, out)
            return
        if line.startswith('screen-length'):
            out += ['', self.prompt()]
            self._write(chan, out)
            return
        if self.config and line.startswith('interface '):
            out += [f'[H3C-{line.split()[1]}]']
            self._write(chan, out)
            return
        if self.config and line.startswith('port '):
            out += ['Info: Set port configuration successfully.', '[H3C]']
            self._write(chan, out)
            return
        # 未知命令
        out += ["% Unrecognized command found at '^' position.", '', self.prompt()]
        self._write(chan, out)

    def _write(self, chan, lines):
        for ln in lines:
            try:
                chan.send((ln + '\r\n').encode('utf-8'))
            except Exception:
                pass


def serve():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('127.0.0.1', PORT))
    sock.listen(16)
    print(f'[h3c-mock] H3C S5130S(仅旧算法) 已启动: ssh {USERNAME}@127.0.0.1 -p {PORT} (密码: {PASSWORD})')

    def handle(client):
        try:
            transport = LegacyServerTransport(client)
            transport.add_server_key(paramiko.RSAKey.generate(2048))
            server = H3CComware()
            transport.start_server(server=server)
            server.event.wait(15)
            chan = transport.accept(15)
            if chan is None:
                transport.close()
                return
            chan.settimeout(0.5)
            buf = ''
            try:
                chan.send(('\r\n*** H3C S5130S 模拟设备（仅旧算法）***\r\n').encode())
                chan.send(b'<H3C> ')
            except Exception:
                pass
            while True:
                try:
                    data = chan.recv(1024).decode('utf-8', 'replace')
                except socket.timeout:
                    continue
                except Exception:
                    break
                if not data:
                    break
                buf += data
                while '\r' in buf:
                    idx = buf.index('\r')
                    line = buf[:idx]
                    buf = buf[idx + 1:]
                    if line.startswith('\x1b'):
                        continue
                    server.handle_line(chan, line)
        except Exception as e:
            print('[h3c-mock] handler error:', repr(e))
        finally:
            try:
                client.close()
            except Exception:
                pass

    while True:
        try:
            client, addr = sock.accept()
        except OSError:
            break
        threading.Thread(target=handle, args=(client,), daemon=True).start()


if __name__ == '__main__':
    serve()
