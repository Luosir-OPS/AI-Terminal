# -*- coding: utf-8 -*-
"""
Mock LLM 服务：模拟 OpenAI 兼容的流式 chat/completions 接口（端口 18080）。
用于无真实 API Key 时验证 AI 链路（SSE 解析、JSON 提取、命令卡片）。
响应内容固定为符合 generate 模式的 JSON。
"""
import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length) or b'{}')
        messages = body.get('messages', [])
        # 提取系统提示词判断模式
        sys_msg = next((m['content'] for m in messages if m['role'] == 'system'), '')
        user_msg = next((m['content'] for m in messages if m['role'] == 'user'), '')

        if '"commands"' in sys_msg and '输出要求' in sys_msg:
            payload = {
                "commands": ["enable", "configure terminal", "interface GigabitEthernet0/1",
                             "switchport mode access", "switchport access vlan 10", "end"],
                "explanation": "已生成配置命令：进入特权模式 -> 全局配置 -> 进入 G0/1 接口 -> 设为 access 模式 -> 划入 vlan 10，最后退出配置模式。",
                "verify": ["show running-config interface GigabitEthernet0/1", "show vlan brief"],
                "risk": "low",
                "risk_note": "无",
            }
        elif '"fix"' in sys_msg and '输出要求' in sys_msg:
            payload = {
                "cause": "该命令在 Cisco IOS 上不存在或拼写错误。",
                "analysis": "从报错看，设备未识别该命令。请检查命令拼写，或先执行 show ? 查看支持的命令。",
                "fix": ["show ?", "show running-config interface GigabitEthernet0/1"],
                "risk": "low",
                "risk_note": "无",
            }
        elif '"purpose"' in sys_msg and '输出要求' in sys_msg:
            payload = {
                "purpose": "查看 BGP 路由表。",
                "effects": "只读操作，不影响设备状态。",
                "risks": "无明显风险。",
                "usage": "用于排查 BGP 邻居与路由学习情况。",
                "alternative": "show ip bgp summary",
            }
        else:
            payload = None

        text = json.dumps(payload, ensure_ascii=False) if payload else '这是一个来自 Mock LLM 的回复：可以自由对话。'
        # 模拟流式输出：每次发几个字符
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for i in range(0, len(text), 8):
            chunk = text[i:i + 8]
            msg = json.dumps({"choices": [{"delta": {"content": chunk}}]}, ensure_ascii=False)
            self.wfile.write(f'data: {msg}\n\n'.encode('utf-8'))
            self.wfile.flush()
            time.sleep(0.02)
        self.wfile.write(b'data: [DONE]\n\n')
        self.wfile.flush()


if __name__ == '__main__':
    print('[mock-llm] 模拟 OpenAI 接口已启动: http://127.0.0.1:18080/v1')
    HTTPServer(('127.0.0.1', 18080), Handler).serve_forever()
