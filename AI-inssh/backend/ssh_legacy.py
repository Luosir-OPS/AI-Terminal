# -*- coding: utf-8 -*-
"""
SSH 老旧设备算法兼容模块
========================
Paramiko 5.x 全面移除了 ssh-rsa（SHA-1 RSA）主机密钥与旧 KEX（SHA-1 DH）：
  1. _preferred_keys / _preferred_pubkeys 列表移除 ssh-rsa
  2. _key_info 注册表移除 ssh-rsa（_verify_key 直接 KeyError）
  3. RSAKey.HASHES 移除 ssh-rsa（签名/验证 KeyError）
  4. _kex_info 移除 diffie-hellman-group14-sha1 / group-exchange-sha1 实现类

本模块恢复上述能力，作为「老旧设备兼容模式」的兜底：
  - 安全算法优先级不变：旧算法只追加在偏好列表尾部，
    仅当设备只支持旧算法（H3C Comware / 华为 VRP 等）时才被选中
  - 全局注册幂等，不影响默认安全等级
"""

from hashlib import sha1

import paramiko
from cryptography.hazmat.primitives import hashes
from paramiko.kex_gex import KexGexSHA256
from paramiko.kex_group14 import KexGroup14SHA256
from paramiko.rsakey import RSAKey

# ---------------------------------------------------------------------------
# SHA-1 版旧 KEX 引擎（paramiko 5.x 已删除实现类，按旧版行为恢复）
# ---------------------------------------------------------------------------
class KexGroup14SHA1(KexGroup14SHA256):
    """diffie-hellman-group14-sha1（RFC 3526 2048-bit MODP group，SHA-1 摘要）。"""

    name = "diffie-hellman-group14-sha1"
    hash_algo = sha1


class KexGexSHA1(KexGexSHA256):
    """diffie-hellman-group-exchange-sha1（可变组 DH，SHA-1 摘要）。"""

    name = "diffie-hellman-group-exchange-sha1"
    hash_algo = sha1
    min_bits = 1024      # 老设备 gex 常用 1024 位组，放宽下限（仅兜底协商时使用）
    preferred_bits = 2048
    max_bits = 8192


# ---------------------------------------------------------------------------
# 兜底算法集（追加到偏好列表尾部，安全算法保持优先）
# ---------------------------------------------------------------------------
LEGACY_KEYS = ('ssh-rsa',)                              # 主机密钥 / 公钥签名
LEGACY_KEX = ('diffie-hellman-group14-sha1',
              'diffie-hellman-group-exchange-sha1')

_registered = False


def register_legacy_algorithms():
    """全局幂等注册 ssh-rsa 与旧 KEX 的实现能力（不改变默认偏好顺序）。"""
    global _registered
    if _registered:
        return
    # 1) 主机密钥类型注册表：_verify_key 依赖它构造 host key
    paramiko.Transport._key_info['ssh-rsa'] = RSAKey
    # 2) RSAKey 签名/验证算法映射：恢复 ssh-rsa -> SHA-1
    #    （仅恢复能力；默认偏好列表不含 ssh-rsa，安全设备不受影响）
    if 'ssh-rsa' not in RSAKey.HASHES:
        RSAKey.HASHES['ssh-rsa'] = hashes.SHA1
    # 3) 旧 KEX 实现注册
    paramiko.Transport._kex_info['diffie-hellman-group14-sha1'] = KexGroup14SHA1
    paramiko.Transport._kex_info['diffie-hellman-group-exchange-sha1'] = KexGexSHA1
    _registered = True


class LegacyCompatTransport(paramiko.Transport):
    """兼容老旧网络设备算法协商的 Transport。

    通过 SSHClient.connect(transport_factory=LegacyCompatTransport) 注入，
    安全算法（rsa-sha2-512/256、ecdsa、ed25519、ecdh、group16/14-sha256）保持优先，
    ssh-rsa 与旧 KEX 仅作为兜底，不影响其他逻辑。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        register_legacy_algorithms()
        self._preferred_keys += LEGACY_KEYS
        self._preferred_pubkeys += LEGACY_KEYS
        self._preferred_kex += LEGACY_KEX
