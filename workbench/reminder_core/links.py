"""One-glance health of the links the workbench depends on.

Read-only and quick: nothing here starts WSL, the gateway or the relay.
Each check returns {'id', 'name', 'status': ok|warn|error, 'detail', 'hint'}.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import socket
import subprocess
import urllib.request

from core import wsl
from .model_adapter import claude_executable

GATEWAY = 'http://127.0.0.1:17864/api/healthz'
RELAY = ('127.0.0.1', 17897)


def _result(id, name, status, detail, hint=''):
    return {'id': id, 'name': name, 'status': status, 'detail': detail, 'hint': hint}


def check_claude():
    name = 'Claude Code 程序'
    try:
        return _result('claude', name, 'ok', claude_executable())
    except RuntimeError as exc:
        return _result('claude', name, 'error', str(exc),
                       '打开一次 Claude 桌面版，或设置环境变量 CLAUDE_CODE_PATH 后重启工作台。')


def check_gateway():
    name = '模型网关（WorkBuddy Manager，17864）'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(GATEWAY, timeout=3) as response:
            body = json.loads(response.read(4096) or b'{}')
    except Exception as exc:
        return _result('gateway', name, 'error', '连不上：' + str(getattr(exc, 'reason', exc)),
                       '在 WorkBuddy Manager 里启动后台项目。')
    if body.get('service') != 'workbuddy-manager':
        return _result('gateway', name, 'error', '17864 上不是 WorkBuddy Manager',
                       '检查是否有别的程序占用了 17864。')
    return _result('gateway', name, 'ok', '正常响应')


def check_relay():
    name = 'WSL 出网中转（relay7897，17897）'
    try:
        with socket.create_connection(RELAY, timeout=2):
            pass
    except OSError as exc:
        return _result('relay', name, 'warn', '未监听：' + str(exc),
                       '只影响 WSL 里需要走 Clash 的工具（如小红书）。运行开机启动项 xhs-wsl-proxy-relay。')
    return _result('relay', name, 'ok', '正在监听')


def check_wsl(run=subprocess.run):
    name = 'WSL（' + wsl.distro() + '）'
    if not wsl.on_windows():
        return _result('wsl', name, 'ok', '工作台不在 Windows 上，无需跨系统调用')
    try:
        proc = run(['wsl.exe', '--list', '--running', '--quiet'], capture_output=True, timeout=8,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _result('wsl', name, 'error', 'wsl.exe 无法调用：' + str(exc), '确认 WSL 已安装并能在终端里打开。')
    # wsl.exe prints UTF-16LE.
    names = proc.stdout.decode('utf-16le', errors='replace').replace('\x00', '').split()
    if wsl.distro() in names:
        return _result('wsl', name, 'ok', '正在运行')
    return _result('wsl', name, 'warn', '当前未运行',
                   '飞书消息等调用会自动唤醒它，首次调用会慢几秒；若一直失败，在终端运行 wsl -d ' + wsl.distro() + ' 看报错。')


CHECKS = (check_claude, check_gateway, check_relay, check_wsl)


def report():
    with ThreadPoolExecutor(max_workers=len(CHECKS)) as pool:
        results = list(pool.map(lambda check: check(), CHECKS))
    worst = 'error' if any(r['status'] == 'error' for r in results) else \
            'warn' if any(r['status'] == 'warn' for r in results) else 'ok'
    return {'status': worst, 'checks': results}
