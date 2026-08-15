# -*- coding: utf-8 -*-
"""应用配置管理：AI 设置与应用设置持久化到 backend/config.json。"""

import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / 'config.json'

DEFAULTS = {
    'ai': {
        'base_url': 'https://api.deepseek.com/v1',
        'api_key': '',
        'model': 'deepseek-chat',
        'timeout': 90,
    },
    'app': {
        'host': '127.0.0.1',
        'port': 8080,
        'auto_troubleshoot': True,   # 终端报错自动 AI 排错
        'confirm_medium': True,      # 中危命令也弹确认
        'use_netmiko_detect': False, # 关键字识别失败时用 Netmiko autodetect 二次探测（较慢）
        'legacy_compat': True,       # 老旧设备兼容模式：扩展 ssh-rsa/旧 KEX 算法兜底（H3C/华为等）
    },
}


def load() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))  # deep copy
    try:
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text('utf-8'))
            for section in ('ai', 'app'):
                if isinstance(data.get(section), dict):
                    cfg[section].update({k: v for k, v in data[section].items()
                                         if k in cfg[section]})
    except Exception:
        pass
    # 环境变量兜底
    if not cfg['ai']['api_key']:
        cfg['ai']['api_key'] = os.environ.get('AI_API_KEY', '')
    return cfg


def save(cfg: dict) -> None:
    # 不落盘 api_key 为空时的环境变量值；仅存用户显式配置
    out = json.loads(json.dumps(cfg))
    CONFIG_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=2), 'utf-8')


def mask(cfg: dict) -> dict:
    """返回给前端时掩码 api_key。"""
    c = json.loads(json.dumps(cfg))
    key = c['ai'].get('api_key') or ''
    if key:
        c['ai']['api_key'] = key[:3] + '****' + key[-4:] if len(key) > 8 else '****'
    return c
