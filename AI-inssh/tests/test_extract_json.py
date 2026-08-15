# extract_json 单元测试
import sys
sys.path.insert(0, r"D:\XM\AI-inssh")
from backend.ai_engine import extract_json

cases = [
    ('{"cause": "A", "fix": ["cmd"]}', 'A'),
    ('好的，分析如下：\n{"cause": "B", "fix": ["cmd1", "cmd2"]}\n希望对你有帮助', 'B'),
    ('\x60\x60\x60json\n{"cause": "C", "fix": ["x"]}\n\x60\x60\x60', 'C'),
    ('"{\\"cause\\": \\"D\\", \\"fix\\": [\\"y\\"]}"', 'D'),
    ('{"cause": "E", "fix": ["z"],}', 'E'),
    ('抱歉我无法分析', None),
]
ok = True
for inp, expect in cases:
    got = extract_json(inp)
    if expect is None:
        passed = got is None
        print('OK  ' if passed else 'FAIL', 'no-json ->', got)
    else:
        passed = bool(got) and got.get('cause') == expect
        print('OK  ' if passed else 'FAIL', repr(inp[:45]), '-> cause =', (got or {}).get('cause'))
    ok = ok and passed
print('EXTRACT_JSON ALL PASS' if ok else 'EXTRACT_JSON FAILED')
sys.exit(0 if ok else 1)
