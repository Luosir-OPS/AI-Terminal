
import inspect, re
from paramiko import transport
src = inspect.getsource(transport)
for name in ['_DISABLED_ALGORITHMS', 'DISABLED_ALGORITHMS', '_preferred_keys', '_preferred_pubkeys']:
    idx = src.find(name + ' =')
    if idx != -1:
        print('===', name, '===')
        print(src[idx:idx+900])
        print()
