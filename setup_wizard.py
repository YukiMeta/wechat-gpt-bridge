#!/usr/bin/env python3
"""Guided fresh install. Never starts a service, reads a secret, or binds WeChat."""
import argparse
import json
import platform
import re
from pathlib import Path
import subprocess
import sys

from prepare_runtime import host_preflight

PROJECT = Path(__file__).resolve().parent
NAME = "wechat-gpt-bridge"
HELP = {
    "supported_os": "当前仅支持 macOS 或 Linux；Windows/WSL 尚未验收。不要在临时 AI 容器安装生产服务。",
    "python_supported": "安装 Python 3.11 或更新版本，然后重新运行。",
    "git_available": "从官方渠道安装 Git，然后重新运行。",
    "uv_available": "从官方渠道安装 uv，然后重新运行。",
    "unix_socket_available": "当前宿主不支持必要的本地 Unix socket。检查权限或换持久宿主。",
    "user_service_available": "请在本人的登录会话中操作，确认 launchd 或 systemd --user 可用。",
}


def doctor(report=None, say=print):
    report = host_preflight() if report is None else report
    checks = report["checks"]
    say("本机条件检查（不检查账号、在线服务或手机收件）：")
    for name in HELP:
        passed = checks.get(name) is True
        say(("通过 " if passed else "需处理 ") + name +
            ("" if passed else "： " + HELP[name]))
    return all(checks.get(name) is True for name in HELP)


def ask_yes(prompt, ask):
    return ask(prompt + " [y/N] ").strip().lower() in {"y", "yes"}


def ask_path(prompt, default, ask):
    answer = ask(f"{prompt} [{default}] ").strip()
    return str(Path(answer or default).expanduser().absolute())


def invoke(argv, capture=False):
    # Fixed executable and filenames, no shell interpolation. No key value is passed.
    return subprocess.run([sys.executable, "-B", *argv], cwd=PROJECT,
                          check=False, capture_output=capture, text=True)


def proxy_value(value):
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", value) or not 1 <= int(value.rsplit(":", 1)[1]) <= 65535:
        raise argparse.ArgumentTypeError("loopback HTTP proxy required: http://127.0.0.1:PORT")
    return value


def wizard(ask=input, say=print, run=invoke, preflight=host_preflight,
           proxy=None, callback_proxy=None, callback_dns=None, run_at_login=False,
           host=None, enable_scheduler=False, enable_idle_warning=False):
    host = platform.system() if host is None else host
    try:
        for value in (proxy, callback_proxy):
            if value is not None:
                proxy_value(value)
        if callback_dns not in (None, "system", "google"):
            raise ValueError("invalid callback DNS")
    except (ValueError, argparse.ArgumentTypeError):
        say("代理或 DNS 设置无效；未创建配置。")
        return 2
    if enable_idle_warning and not enable_scheduler:
        say("续期提醒需要先启用定时通知。")
        return 2
    if run_at_login and host != "Darwin":
        say("登录后运行选项仅用于 macOS，Linux 请先阅读 BUNDLE_INSTALL.md 的用户服务常驻要求。")
        return 2
    say("微信直连自己的 Dot • 新装向导。已有桥接不要用此向导升级。")
    say("先打开 ACCEPTANCE.md：确认自己有 Dot、自定义 MCP、专用 Tunnel 和 Events 权限。")
    if not ask_yes("这些已经在自己的工作区确认，并批准使用一台常驻宿主？", ask):
        say("停止：先确认账号权限，不下载、不创建配置。")
        return 2
    if not doctor(preflight(), say):
        return 2
    if not ask_yes("同意从固定上游下载源码、安装锁定依赖并运行合成测试？", ask):
        return 2
    prepared = run(["prepare_runtime.py", "--fetch", "--test"])
    if prepared.returncode != 0:
        say("运行时准备失败；新桥未启动。保留原目录，如已有干净固定版本可再次执行同一向导复用；如版本不符或有修改，不要删除/重置，请从新的独立项目目录重新准备，或先查 RUNTIME.md。")
        return 2
    say("在官方界面创建本人专用 Tunnel，并核验官方 tunnel-client 的 SHA256。")
    say("通过上游 save_runtime_key.py 安全录入运行密钥文件，切勿输入密钥正文。")
    if not ask_yes("已完成官方 Tunnel、二进制核验与本机密钥录入？", ask):
        return 2
    home = Path.home()
    binary = ask_path("官方 tunnel-client 文件路径", home / ".local/opt/openai-tunnel-client/tunnel-client", ask)
    tunnel = ask("本人 Tunnel ID（以 tunnel_ 开头，不是 API Key）: ").strip()
    if not re.fullmatch(r"tunnel_[0-9a-f]{32}", tunnel):
        say("Tunnel ID 格式错误；未创建配置。")
        return 2
    key = ask_path("运行密钥文件路径（不要输密钥值）", home / ".config" / NAME / "tunnel-runtime-key", ask)
    archive = ask_path("新的独立私有归档目录", home / ".local/share/wechat-gpt-vault", ask)
    # Reject a missing or unsafe key before creating anything. The installer
    # performs its own full path/owner/link checks on the supplied paths.
    import stat
    import os
    try:
        info = Path(key).lstat()
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError("unsafe key")
    except (OSError, ValueError):
        say("密钥文件不存在或权限不安全；未创建配置。")
        return 2
    if host == "Darwin":
        say("macOS LaunchAgent 只在本人登录之后运行；不是无人登录的开机自启服务。")
        if run_at_login and not ask_yes("确认生成登录后自动启动的新 LaunchAgent（不加载、不立即启动）？", ask):
            return 2
    elif host == "Linux":
        say("Linux 用户服务在注销后是否常驻须另行实测；本向导不启用 linger 或修改系统设置。")
    if enable_scheduler and not ask_yes("确认允许同一绑定本人接收主动通知和一次性定时提醒？", ask):
        return 2
    if enable_idle_warning and not ask_yes("确认在微信会话可能过期之前可发送本人一次续期提醒？", ask):
        return 2
    say("将生成新实例的配置、唯一 MCP 通道和用户服务；保留已有文件，不自动启动。")
    if not ask_yes("确认创建独立私有归档和配置？", ask):
        return 2
    args = ["install_bundle.py", "--tunnel-bin", binary, "--tunnel-id", tunnel,
            "--key-file", key, "--vault-dir", archive, "--enable-vault"]
    for flag, value in (("--proxy", proxy), ("--callback-proxy", callback_proxy), ("--callback-dns", callback_dns)):
        if value is not None:
            args.extend([flag, value])
    if run_at_login:
        args.append("--run-at-login")
    if enable_scheduler:
        args.append("--enable-scheduler")
    if enable_idle_warning:
        args.append("--enable-idle-warning")
    result = run(args, capture=True)
    if result.returncode != 0:
        say("新装失败（未启动服务）。检查 BUNDLE_INSTALL.md 中路径、权限、旧状态。不要删除或覆盖生产数据。")
        return 2
    result = run([*args, "--check-only"], capture=True)
    try:
        report = json.loads(result.stdout)
    except (ValueError, TypeError):
        report = {}
    if result.returncode != 0 or not isinstance(report, dict) or report.get("ready_for_start") is not True or type(report.get("mcp_channels")) is not int or report["mcp_channels"] != 1 or type(report.get("expected_tools")) is not int or report["expected_tools"] <= 0:
        say("启动前校验未通过；保留文件待排查，不启动、不重复安装。")
        return 2
    say("通过：生成一个 MCP 通道、启动前检查通过。工具数：" + str(report["expected_tools"]))
    say("还没有接通微信。下一步打开 BUNDLE_INSTALL.md 第3节，由本人授权启动新服务，添加一个私有 MCP。")
    say("必须在目标 Dot 实际调用 get_weixin_status，确认新实例 bound:false，再停新服务并仅本人扫码。")
    say("按照 ACCEPTANCE.md C/D 完成手机可见回复、重启与断网测试，才算成功。")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doctor", action="store_true", help="read-only host check and remediation")
    parser.add_argument("--proxy", type=proxy_value, help="optional local HTTP proxy for Tunnel only")
    parser.add_argument("--callback-proxy", type=proxy_value, help="optional local HTTP proxy for MCP callback")
    parser.add_argument("--callback-dns", choices=["system", "google"], help="optional callback DNS policy")
    parser.add_argument("--run-at-login", action="store_true", help="macOS only, explicit additional consent")
    parser.add_argument("--enable-scheduler", action="store_true", help="owner-only notifications and one-shot reminder opt-in")
    parser.add_argument("--enable-idle-warning", action="store_true", help="optional single owner renewal reminder; needs scheduler")
    opts = parser.parse_args()
    if opts.doctor:
        return 0 if doctor() else 2
    if not sys.stdin.isatty():
        print("Interactive terminal required; see BUNDLE_INSTALL.md for agent-driven setup.", file=sys.stderr)
        return 2
    try:
        return wizard(proxy=opts.proxy, callback_proxy=opts.callback_proxy,
                      callback_dns=opts.callback_dns, run_at_login=opts.run_at_login,
                      enable_scheduler=opts.enable_scheduler, enable_idle_warning=opts.enable_idle_warning)
    except (EOFError, KeyboardInterrupt):
        print("已停止；未自动启动服务。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
