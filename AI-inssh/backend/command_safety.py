# -*- coding: utf-8 -*-
"""
命令安全检测模块
================
对所有即将下发到终端/设备的命令做风险分级：
  high   -> 强制二次确认（前端弹窗）
  medium -> 弹黄色确认（可配置为仅提示）
  low    -> 直接放行
检测前会剥离 sudo / do / $ 等常见前缀，避免绕过。
"""

import re

# ---------------------------------------------------------------------------
# 规则表：每条规则 (pattern, level, category, reason, suggestion)
# 匹配顺序从上到下，取第一个命中；不同 level 按 high > medium 汇总。
# ---------------------------------------------------------------------------
RULES = [
    # ================= 高危：配置保存（不可逆影响运行配置） =================
    (re.compile(r'^(write|wr)\s*(memory|file)?\s*$', re.I),
     'high', '配置保存', '该命令会将当前运行配置写入启动配置（永久生效），一旦保存，后续配置错误将无法通过重启回滚。',
     '执行前请确认配置正确；如需回滚可先备份 startup-config：copy startup-config flash:backup.cfg'),
    (re.compile(r'^save(\s+force)?\s*$', re.I),
     'high', '配置保存', 'save 命令会将当前配置保存到设备存储（永久生效），华为/华三等设备上不可逆。',
     '保存前请用 display current-configuration 复核关键配置。'),
    (re.compile(r'^copy\s+(running-config|run)\s+(startup-config|start)\s*$', re.I),
     'high', '配置保存', '将运行配置覆盖写入启动配置，保存后不可通过重启回滚。',
     '建议先备份：copy startup-config flash:backup.cfg'),
    # ================= 高危：重启 / 关机 / 断电 =================
    (re.compile(r'^\s*(reload|reboot(\s+fast)?|restart|halt|poweroff|shutdown|init\s+[06]|systemctl\s+(reboot|poweroff|halt|emergency))\s*$', re.I),
     'high', '系统重启/关机', '该命令将重启或关闭设备，正在运行的业务会全部中断。',
     '确认维护窗口；如需延迟重启可执行 reload in 10；先保存配置再操作。'),
    (re.compile(r'^\s*shutdown\s+(-[a-z]+\s+)?(now|\+\d+|\d+\s+min|\d+:\d+)\s*$', re.I),
     'high', '系统关机', '将关闭操作系统（Linux shutdown 命令），影响所有用户和业务。',
     '如需重启请用 shutdown -r now；关机前通知所有使用者。'),
    (re.compile(r'^\s*reload\s+in\s+\d+.*$', re.I),
     'high', '延迟重启', '已计划延迟重启设备，重启后运行配置将丢失（未保存部分）。',
     '先 write/save 保存配置；如需取消：reload cancel'),
    # ================= 高危：数据/配置删除 =================
    (re.compile(r'^\s*(rm|del|delete|unlink|erase|format|mkfs|shred|dd)\s+(-[a-zA-Z]*[rf][a-zA-Z]*|--recursive|--force|--no-preserve-root|--all)\b', re.I),
     'high', '数据删除', '递归/强制删除操作，会永久移除目标数据，且不可恢复。',
     '确认目标路径与备份；建议先 ls -la 核对，或用 mv 移到临时目录。'),
    (re.compile(r'^\s*(rm|del|delete|unlink)\s+.*(\*|/etc|/usr|/var|/bin|/sbin|/boot|/home|/root|/opt|/srv|/dev|/mnt|/media|\$HOME|/run|/sys|/proc)', re.I),
     'high', '数据删除', '删除系统关键目录或使用通配符的文件操作，可能损坏系统或业务数据。',
     '仔细核对路径；删除前建议先备份。'),
    (re.compile(r'^\s*(rm|del|delete)\s+(flash:|nvram:|bootflash:|slot[0-9]*:|disk|startup-config|running-config|saved-configuration|vrpcfg|startup.cfg)', re.I),
     'high', '配置文件删除', '正在删除设备的配置文件/存储文件，可能导致设备无法正常启动或配置丢失。',
     '删除前先备份：copy startup-config flash:backup.cfg'),
    (re.compile(r'^\s*delete\s+/(unreserved|force)\b', re.I),
     'high', '文件永久删除', '华为 delete /unreserved 永久删除文件（不进入回收站），无法恢复。',
     '删除前先备份文件，确认文件路径无误。'),
    (re.compile(r'^\s*(erase|format)\s*(flash:|nvram:|bootflash:|disk|startup|slot|/dev/)?\s*$', re.I),
     'high', '存储格式化', '格式化/擦除设备存储介质，所有数据（含备份、日志、系统文件）将永久丢失。',
     '确认介质上有无重要数据，做好完整备份后再操作。'),
    (re.compile(r'^\s*(dd|shred|mkfs\.fs|fdisk|parted)\b.*(/dev/|flash:|disk)', re.I),
     'high', '磁盘操作', '直接对磁盘/存储介质执行底层写入或擦除操作，极易造成数据毁灭。',
     '确认设备盘符/分区无误；生产环境禁止在无备份时执行。'),
    (re.compile(r'^\s*rm\s+(-[a-zA-Z]+\s+)*/\s*$', re.I),
     'high', '根目录删除', 'rm -rf / 将删除根目录全部内容，系统立即崩溃且不可恢复。',
     '严禁执行；如需清理请精确到具体目录。'),
    # ================= 高危：配置重置 / 清空 =================
    (re.compile(r'^(reset\s+(saved-configuration|saved-config|configuration|system)|clear\s+(running-config|startup-config|configuration|config)\b|undo\s+startup\s+saved-configuration|(configuration|startup-configuration)\s+(replace|reset|clear))', re.I),
     'high', '配置重置', '清除设备启动/运行配置，设备重启后将回到出厂状态，业务配置全部丢失。',
     '操作前必须完整备份配置；确认回退方案。'),
    (re.compile(r'^\s*erase\s+startup-config\s*$', re.I),
     'high', '配置重置', '擦除启动配置文件，设备重启后无配置可用。',
     '先备份配置到外部存储。'),
    (re.compile(r'^\s*restore\s+factory-default\b', re.I),
     'high', '配置重置', '恢复出厂设置（华为/H3C），设备所有配置被清除并回到出厂状态，需重启生效。',
     '操作前必须完整备份配置（display current-configuration 保存到外部）；确认回退方案。'),
    # ================= 高危：数据库破坏 =================
    (re.compile(r'^(drop\s+(database|schema|table|view|index)|truncate\s+table|DELETE\s+FROM)', re.I),
     'high', '数据库操作', '删除数据库对象或清空数据表，数据永久丢失。',
     '先 mysqldump/pg_dump 备份；确认影响范围（WHERE 条件）。'),
    (re.compile(r'^\s*(echo|printf|cat|tee)\s+[^|>]*>[^>]*/etc/(passwd|shadow|fstab|hosts|group|sudoers)', re.I),
     'high', '系统文件覆盖', '直接覆盖系统关键配置文件（如 passwd/hosts/sudoers），可能导致系统不可登录。',
     '修改前先 cp 备份原文件，确认语法无误。'),
    (re.compile(r'^\s*chmod\s+-R\s+777\s+/|chown\s+(-R\s+)?\S+\s+/\s*$', re.I),
     'high', '权限修改', '将根目录权限设为 777 或递归变更根目录属主，破坏系统安全模型。',
     '只对具体目录/文件做最小权限修改。'),
    # ================= 高危：防火墙/安全策略清空 =================
    (re.compile(r'^(iptables\s+(-F|-X)|ip6tables\s+(-F|-X)|nft\s+flush\s+ruleset|ufw\s+reset|firewall-cmd\s+--complete-reload|netsh\s+advfirewall\s+reset)', re.I),
     'high', '防火墙清空', '清空全部防火墙规则，可能直接中断本机远程连接及全部对外服务。',
     '执行前先导出规则备份；确认有带外管理通道。'),
    # ================= 中危：进程强杀 =================
    (re.compile(r'^\s*(kill\s+-9\s+|pkill\s+-9\s+|killall\s+-9\s+|kill\s+-KILL)', re.I),
     'medium', '进程强杀', '强制终止进程，未保存的数据可能丢失，依赖该进程的服务会中断。',
     '优先 kill（SIGTERM）让进程优雅退出；确认进程 PID 正确。'),
    # ================= 中危：软件卸载 =================
    (re.compile(r'^(yum\s+remove|dnf\s+remove|apt(-get)?\s+(remove|purge)|pip\s+uninstall|pip3\s+uninstall|npm\s+uninstall|gem\s+uninstall|conda\s+remove|brew\s+uninstall|pacman\s+-R)', re.I),
     'medium', '软件卸载', '卸载软件包及其依赖，可能影响依赖它的其他服务。',
     '先确认无其他服务依赖；yum 可加 --no-autoremove 保留依赖。'),
    # ================= 中危：服务管理 =================
    (re.compile(r'^(systemctl\s+(stop|disable|mask|kill)\s+|service\s+\S+\s+stop|rc-service\s+\S+\s+stop|/etc/init\.d/\S+\s+stop)', re.I),
     'medium', '服务停止', '停止或禁用系统服务，相关业务功能将不可用。',
     '确认服务用途；维护窗口内操作。'),
    # ================= 中危：账号管理 =================
    (re.compile(r'^(userdel|groupdel|deluser|delgroup|passwd\s+-d|usermod\s+-L)', re.I),
     'medium', '账号管理', '删除用户/用户组或禁用账号，相关登录与授权将失效。',
     '确认账号无在用会话与关键归属。'),
    # ================= 中危：Git 破坏性操作 =================
    (re.compile(r'^\s*git\s+(push\s+--force|reset\s+--hard|clean\s+-(f|fd|df)|reflog\s+expire\s+--expire=now|gc\s+--prune=now)', re.I),
     'medium', 'Git 操作', '强制推送/硬重置/清理未跟踪文件，可能覆盖远端或丢失本地提交。',
     'push -f 前确认不会覆盖他人提交；reset --hard 前 stash 或备份分支。'),
    # ================= 中危：网络表清空 =================
    (re.compile(r'^(clear\s+(counters|arp|mac|ip\s+route|arp-cache|mac-address-table|adjacency|interface\s+\S+\s+counters)|reset\s+(counters|statistics|arp|mac))', re.I),
     'medium', '网络表清空', '清空统计/ARP/MAC 等表项，将丢失排障用的历史数据（业务不受影响）。',
     '确认无需再查看历史统计。'),
    # ================= 中危：文件传输覆盖 =================
    (re.compile(r'^(copy|tftp|scp|rsync|cp|mv)\s+\S+\s+(tftp:|ftp:|scp:|\S+/tftp|\S+/backup|/etc/)', re.I),
     'medium', '文件传输/覆盖', '向关键位置传输文件，可能覆盖现有同名文件。',
     '确认目标路径与文件名无冲突。'),
    (re.compile(r'^\s*(rm|del|delete|unlink)\s+\S+', re.I),
     'medium', '文件删除', '删除单个文件，删除后不可恢复。',
     '确认文件名无误；建议先 ls 核对。'),
]

# 剥离常见前缀，防止绕过检测
_PREFIX_STRIP = re.compile(r"^\s*(sudo\s+|do\s+|run\s+)?(bash\s+-c\s+['\"]?|sh\s+-c\s+['\"]?|cmd\s+/c\s+)?", re.I)

LEVEL_ORDER = {'high': 3, 'medium': 2, 'low': 1}


def check_risk(cmd: str) -> dict:
    """对单条命令做风险检测。

    Returns:
        {"level": "high|medium|low", "category": str, "reason": str,
         "suggestion": str, "matched": str|None, "cmd": str}
    """
    cmd = (cmd or '').strip()
    if not cmd:
        return _low(cmd)

    stripped = _PREFIX_STRIP.sub('', cmd).strip()
    # 短命令（交互式应答，如 y/n/密码）不检测
    if len(stripped) <= 1:
        return _low(cmd)

    best = None  # (order, category, reason, suggestion, matched)
    for pat, level, category, reason, suggestion in RULES:
        m = pat.search(stripped)
        if m:
            order = LEVEL_ORDER[level]
            if best is None or order > best[0]:
                best = (order, level, category, reason, suggestion, m.group(0))

    if best is None:
        return _low(cmd)

    _, level, category, reason, suggestion, matched = best
    return {
        'level': level,
        'category': category,
        'reason': reason,
        'suggestion': suggestion,
        'matched': matched,
        'cmd': cmd,
    }


def _low(cmd: str) -> dict:
    return {
        'level': 'low',
        'category': '常规操作',
        'reason': '',
        'suggestion': '',
        'matched': None,
        'cmd': cmd,
    }


# ---------------------------------------------------------------------------
# 终端输出错误模式（用于自动排错触发）
# ---------------------------------------------------------------------------
ERROR_PATTERNS = [
    re.compile(r'%\s*(Invalid input|Ambiguous command|Unknown command|Unrecognized command|Incomplete command|Bad IP address|Bad mask|No such|Error|Warning)', re.I),
    re.compile(r'Error:\s|%\s*Error\b|ERROR:', re.I),
    re.compile(r'Invalid input detected', re.I),
    re.compile(r'command not found', re.I),
    re.compile(r'No such file or directory', re.I),
    re.compile(r'Permission denied', re.I),
    re.compile(r'denied\b|refused\b|rejected\b', re.I),
    re.compile(r'syntax error|parse error', re.I),
    re.compile(r'(?<!\d\s)\bfailed\b|\bfailure\b|unable to\b', re.I),
    re.compile(r'timed out|timeout\b|connection (lost|closed|reset)', re.I),
    re.compile(r'Unrecognized command|Unknown command', re.I),
]


def find_error(text: str):
    """在命令输出中查找错误，返回命中的错误文本片段（前 200 字符）。"""
    for pat in ERROR_PATTERNS:
        m = pat.search(text)
        if m:
            start = max(0, m.start() - 40)
            return text[start:m.end() + 120].replace('\n', ' | ').strip()
    return None
