"""Provision the standalone public client. One private Gitee repository per store."""

import argparse
import importlib.util
import os
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("sync_client", SRC / "client.py")
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)
need = h.check
R = h.ROOT
APP = R / "handoff.py"


def assets():
    paths = {APP: (SRC / "client.py").read_bytes()}
    for action, name in [
        ("pull", "01-Mnemon-Sync-拉取"),
        ("push", "02-Mnemon-Sync-推送"),
        ("resolve", "03-Mnemon-Sync-处理冲突"),
    ]:
        p = h.desktop() / (name + (".cmd" if os.name == "nt" else ".command"))
        if os.name == "nt":
            body = (
                '@echo off\r\nsetlocal DisableDelayedExpansion\r\nchcp 65001 >nul\r\n"%USERPROFILE%\\.mnemon-sync\\venv\\Scripts\\python.exe" -I -B -X utf8 "%USERPROFILE%\\.mnemon-sync\\handoff.py" '
                + action
                + "\r\npause\r\n"
            )
        else:
            body = (
                '#!/bin/zsh\numask 077\necho "Mnemon · Gitee · '
                + ("处理冲突" if action == "resolve" else "双向合并")
                + '"\n'
                + shlex.join(
                    [
                        str(R / "venv/bin/python"),
                        "-I",
                        "-B",
                        "-X",
                        "utf8",
                        str(APP),
                        action,
                    ]
                )
                + '\nresult=$?\necho "按回车关闭"\nread -r answer\nexit "$result"\n'
            )
        paths[p] = body.encode()
    for p, data in paths.items():
        need(
            not p.is_symlink() and (not p.exists() or p.read_bytes() == data),
            "发现同名的其他文件，请核对后再安装。",
        )
    return paths


def keygen():
    need(
        not any(p.exists() for p in (h.CFG, h.STATE, h.KEY, h.GIT)),
        "已有配置或密钥，拒绝覆盖。",
    )
    with h.KEY.open("xb") as f:
        f.write(h.Fernet.generate_key())
        f.flush()
        os.fsync(f.fileno())
    print("已生成 transfer.key。请先离线备份，再初始化。切勿提交到 Git。")


def provision(mode, url, user, tmp):
    h.configure(url, user)
    first = mode == "init"
    saved = R / "initial.json"
    need(not h.CFG.exists() and not h.STATE.exists(), "本机已接入，请使用 sync。")
    need(
        first == h.DB.is_file(),
        "init 要求已有 shared 库，join 要求本机没有 shared 库。",
    )
    need(
        not (h.DATA / "mnemon.db").exists()
        and os.getenv("MNEMON_STORE", "shared") == "shared"
        and Path(os.getenv("MNEMON_DATA_DIR", h.DATA)).expanduser().resolve()
        == h.DATA.resolve(),
        "请先核对本机库路径。",
    )
    need(h.version() == "1.0.0", "需要 Mnemon 1.0.0。")
    h.quiet()
    box = h.Fernet(h.KEY.read_bytes().strip())
    pending = h.load(saved)
    if pending:
        need(
            first and pending["url"] == url and pending["username"] == user,
            "上次初始化未确认，请用原参数重试。",
        )
    h.ensure_private(url)
    if not h.GIT.exists():
        h.git_call(R, "init", "--bare", str(h.GIT))
    refs = h.git_call(h.GIT, "ls-remote", url, login=True)
    if first:
        if pending:
            rev = pending["rev"]
            _, raw = h.decode(rev, box, "1.0.0")
            h.unpack(raw, tmp)
        else:
            need(not refs.strip(), "init 仅支持无分支、无标签的空私有库。")
            raw = h.snapshot(h.DB, tmp)
            h.unpack(raw, tmp)
            meta = dict(store="shared", version="1.0.0", aliases={}, conflicts={})
            rev = h.make_commit(None, meta, raw, box)
            h.save(saved, dict(url=url, username=user, rev=rev))
        if not refs.strip():
            h.quiet()
            need(
                h.snapshot(h.DB, tmp) == raw,
                "准备期间数据库有变化，未上传。请保留现场核对。",
            )
            h.ensure_private(url)
            h.git("push", url, rev + ":" + h.REF)
        need(
            h.git("ls-remote", url, h.REF).split() == [rev.encode(), h.REF.encode()],
            "初始版本未确认，保留本地数据。",
        )
        tip = rev
    else:
        tip, meta, raw = h.read_remote(url, box, None)
        need(meta["format"] == 2, "新设备仅支持已初始化的 v2 仓库。")
        h.unpack(raw, tmp)
    cfg = dict(
        url=url,
        username=user,
        id=h.uuid.uuid4().hex,
        version="1.0.0",
        binpaths=list(
            dict.fromkeys(
                str(Path(shutil.which(s)).parent)
                for s in ("git", "mnemon", "node")
                if shutil.which(s)
            )
        ),
    )
    h.save(h.CFG, cfg)
    h.mark(tip, h.sha(raw) if first else None)
    saved.unlink(missing_ok=True)
    h.sync("sync", tmp)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for name in ("init", "join"):
        sub = commands.add_parser(name)
        sub.add_argument("url")
        sub.add_argument("username")
    for name in ("keygen", "login", "buttons"):
        commands.add_parser(name)
    args = parser.parse_args()
    need(
        Path(sys.prefix).resolve() == (R / "venv").resolve(),
        "请使用 .mnemon-sync 下的虚拟环境。",
    )
    need(
        not any(
            p.is_symlink() or p.is_junction()
            for p in (
                R,
                h.GIT,
                h.KEY,
                h.CFG,
                h.STATE,
                h.DATA,
                h.DATA / "data",
                h.DB.parent,
                h.DB,
                R / "initial.json",
            )
        ),
        "目录或文件为链接，暂停。",
    )
    with h.lock(), tempfile.TemporaryDirectory(dir=R) as d:
        if args.mode == "keygen":
            return keygen()
        need(h.KEY.is_file(), "缺少 transfer.key。仅首台电脑可运行 keygen。")
        if args.mode == "login":
            h.validate_cfg()
            h.ensure_private(h.GITEE)
            h.git_call(h.GIT, "ls-remote", h.GITEE, login=True)
            print("登录检查通过。")
            return
        need(h.desktop().is_dir() and os.access(h.desktop(), os.W_OK), "桌面不可写。")
        paths = assets()
        if args.mode == "buttons":
            h.validate_cfg()
        else:
            provision(args.mode, args.url, args.username, Path(d))
        for path, data in paths.items():
            h.put(path, data)
            if os.name != "nt":
                path.chmod(0o700 if path != APP else 0o600)
        print("桌面按钮已安装。请核对各客户端都使用 shared 库。")


if __name__ == "__main__":
    try:
        main()
    except h.InvalidToken:
        sys.exit("解密未通过，请核对原密钥。")
    except RuntimeError as e:
        sys.exit("暂停：" + str(e))
    except (Exception, KeyboardInterrupt) as e:
        sys.exit("安装未确认，请保留本机数据。" + type(e).__name__)
