"""Optional five-minute companion for the pinned Mnemon Gitee handoff client."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path.home() / ".mnemon-sync"
HERE = ROOT / "auto-sync"
SCRIPT = HERE / "watch.py"
STAMP = "b22ad0ef684f19218eeb4d3fb8009118ef7fd495943dae03e0d1a3d320f0f016"


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def client():
    app = ROOT / "handoff.py"
    require(os.name == "nt", "仅用于 Windows。")
    require(
        app.is_file() and hashlib.sha256(app.read_bytes()).hexdigest() == STAMP,
        "请先完成 Gitee 自动合并版接入。客户端版本不匹配时不要覆盖。",
    )
    sys.path.insert(0, str(ROOT))
    import handoff as h

    h.validate_cfg()
    require(
        all(
            not p.is_symlink() and not getattr(p, "is_junction", lambda: False)()
            for p in (
                ROOT,
                HERE,
                app,
                h.DATA,
                h.DB.parent,
                h.DATA / "data",
                h.DB,
                h.GIT,
                h.KEY,
                h.CFG,
                h.STATE,
            )
        ),
        "目录或文件为链接，暂停。",
    )
    require(
        h.DB.exists() and h.KEY.exists() and h.STATE.exists(), "请先完成首次手动拉取。"
    )
    require(
        (h.DATA / "active").read_text().strip() == "shared"
        and os.getenv("MNEMON_STORE", "shared") == "shared"
        and Path(os.environ.get("MNEMON_DATA_DIR", h.DATA)).resolve()
        == h.DATA.resolve(),
        "请先确认默认库为 shared。",
    )
    original = h._client

    def detect(name, args):
        return classify(name, args, original)

    h._client = detect
    return h


def classify(name, args, base):
    item = base(name, args)
    if item:
        return item
    tag = re.sub("[^a-z0-9]", "", Path(name).stem.lower())
    for key in ("minimax", "mcode", "dsh", "deepseekharness", "hermes", "mnemon"):
        if (
            tag == key
            or tag.startswith(key + ("code" if key == "minimax" else "agent"))
            or tag
            in {
                key + "desktop",
                key + "app",
                key + "gateway",
                key + "cli",
                key + "helper",
            }
        ):
            return key
    if re.match("^(python|node|bun|deno)", tag):
        line = args.lower().replace(chr(92), "/")
        if any(
            s in line
            for s in (
                "/hermes_cli/",
                " -m hermes_cli",
                "/hermes-agent/",
                "/hermes_agent/",
                "/@minimax-ai/code/",
                "/@deepseek-ai/dsh/",
                "/.minimax-code/",
                "/@mnemon-dev/mnemon/",
            )
        ):
            return "AI"
    return None


def log(msg):
    if not HERE.is_dir():
        return
    p = HERE / "status.log"
    if p.exists() and p.stat().st_size > 160000:
        os.replace(p, HERE / "status.previous.log")
    with p.open("a", encoding="utf8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")


def no_prompts():
    old = subprocess.run

    def background(*a, **kw):
        kw.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        env = dict(kw.get("env") or os.environ)
        env.update(GCM_INTERACTIVE="never", GIT_TERMINAL_PROMPT="0")
        kw["env"] = env
        return old(*a, **kw)

    subprocess.run = background


def tick(h, tmp, pause=time.sleep):
    h.quiet()
    if h.DB.exists() and time.time() - h.DB.stat().st_mtime < 60:
        return "刚有写入，稍后合并。"
    return h.sync("sync", tmp)


def launch(h, tmp, target, opener):
    try:
        h.quiet()
    except h.ClientBusy:
        if (
            input("已有客户端在运行。输入 Y 使用现有本地记忆启动，全部退出后再合并：")
            .strip()
            .lower()
            != "y"
        ):
            return "已取消。"
    else:
        try:
            h.sync("sync", tmp)
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            if not h.DB.exists():
                raise
            print(
                "未完成同步。", str(e) if isinstance(e, RuntimeError) else "网络超时。"
            )
            if input("如需离线启动，输入 Y，之后再同步：").strip().lower() != "y":
                return "已取消。"
    require(h.DB.is_file(), "请先完成首次同步。")
    opener(str(target))
    return "已发送启动请求。"


def task(action):
    py = Path(sys.executable).with_name("pythonw.exe")
    require(py.is_file(), "找不到虚拟环境中的 pythonw.exe。")
    env = dict(os.environ, MN_SCRIPT=str(SCRIPT), MN_PY=str(py), MN_ACT=action)
    script = r"""
$ErrorActionPreference='Stop'
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
$name='Mnemon-Sync-5min-'+$id.User.Value
$svc=New-Object -ComObject Schedule.Service
$svc.Connect()
$folder=$svc.GetFolder('\')
$existing=$folder.GetTasks(1) | Where-Object {$_.Name -eq $name}
$argsLine='-I -B -X utf8 "'+$env:MN_SCRIPT+'" tick'
if ($existing) {
  $act=$existing.Definition.Actions.Item(1)
  if ($act.Path -ne $env:MN_PY -or $act.Arguments -ne $argsLine -or $existing.Definition.Actions.Count -ne 1) {throw 'Task name already in use'}
}
if ($env:MN_ACT -eq 'remove') {
  if ($existing) {
    if ($existing.State -eq 4) {throw 'Task running'}
    $folder.DeleteTask($name,0)
  }
  exit 0
}
$def=$svc.NewTask(0)
$def.RegistrationInfo.Description='Mnemon Gitee idle check every five minutes'
$def.Principal.UserId=$id.Name
$def.Principal.LogonType=3
$def.Principal.RunLevel=0
$def.Settings.MultipleInstances=2
$def.Settings.DisallowStartIfOnBatteries=$false
$def.Settings.StopIfGoingOnBatteries=$false
$def.Settings.StartWhenAvailable=$true
$def.Settings.WakeToRun=$false
$def.Settings.ExecutionTimeLimit='PT0S'
$trigger=$def.Triggers.Create(1)
$trigger.StartBoundary=(Get-Date).AddMinutes(1).ToString('yyyy-MM-ddTHH:mm:ss')
$trigger.Repetition.Interval='PT5M'
$trigger.Enabled=$true
$a=$def.Actions.Create(0)
$a.Path=$env:MN_PY
$a.Arguments=$argsLine
$a.WorkingDirectory=Split-Path -Path $env:MN_SCRIPT
$null=$folder.RegisterTaskDefinition($name,$def,6,$id.Name,$null,3)
$check=$folder.GetTask($name).Definition
if ($check.Triggers.Item(1).Repetition.Interval -ne 'PT5M' -or $check.Actions.Item(1).Arguments -ne $argsLine) {throw 'Task verification failed'}
"""
    p = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        capture_output=True,
    )
    require(
        p.returncode == 0,
        "无法注册或移除任务。请检查任务计划程序、公司策略或任务是否正在执行。",
    )


def folder(h):
    return h.desktop() / "Mnemon Sync"


def button(h, name, action):
    out = folder(h) / name
    cmd = (
        '@echo off\r\nchcp 65001 >nul\r\n"%USERPROFILE%\\.mnemon-sync\\venv\\Scripts\\python.exe" -I -B -X utf8 "%USERPROFILE%\\.mnemon-sync\\auto-sync\\watch.py" '
        + action
        + "\r\nif errorlevel 1 pause\r\n"
    )
    require(
        not out.exists() or out.read_bytes() == cmd.encode(), "有同名文件，已停止。"
    )
    h.put(out, cmd.encode())


def bind(h):
    require(SCRIPT.is_file(), "请先安装。")
    print(
        "选择要绑定的本地客户端快捷方式或应用。仅选择可信的 Hermes、MiniMax、DSH 启动项。"
    )
    picker = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$dialog=New-Object System.Windows.Forms.OpenFileDialog
$dialog.DereferenceLinks=$false
$dialog.Filter='Apps (*.lnk, *.exe)|*.lnk;*.exe'
$dialog.InitialDirectory=[Environment]::GetFolderPath('Desktop')
if ($dialog.ShowDialog() -eq 'OK') { [Console]::Write($dialog.FileName) }
$dialog.Dispose()
"""
    s = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-STA", "-Command", picker]
    ).decode("utf-8-sig")
    if not s:
        return
    path = Path(s)
    require(
        path.is_file()
        and path.suffix.lower() in (".lnk", ".exe")
        and path.drive.endswith(":"),
        "请选本机程序。",
    )
    slot = input("输入 1 = Hermes，2 = MiniMax，3 = DSH，再按回车：").strip()
    require(slot in ("1", "2", "3"), "编号不正确。")
    name = {"1": "Hermes", "2": "MiniMax", "3": "DSH"}[slot]
    button(h, name + ".cmd", "launch " + slot)
    h.save(HERE / ("launch" + slot + ".json"), dict(path=str(path)))
    print("已添加到桌面的 Mnemon Sync 文件夹。")


def main():
    if hasattr(os, "umask"):
        os.umask(0o077)
    action = sys.argv[1]
    if action == "tick":
        no_prompts()
    if action == "remove":
        require(SCRIPT.is_file(), "没有安装记录。")
        task("remove")
        log("定时任务已停用。")
        print("已停用并删除定时任务。原手动按钮和记忆不变，启动图标可继续使用。")
        return
    h = client()
    if action == "bind":
        return bind(h)
    if action == "launch":
        print("正在合并最新记忆，请稍候…", flush=True)
    with h.lock(), tempfile.TemporaryDirectory(dir=ROOT) as d:
        tmp = Path(d)
        if action == "install":
            h.quiet()
            require(not (h.JOURNAL).exists(), "请先完成未确认的交接。")
            h.sync("status", tmp)
            HERE.mkdir(exist_ok=True)
            folder(h).mkdir(exist_ok=True)
            require(not folder(h).is_symlink(), "桌面目录为链接。")
            src = Path(__file__).read_bytes()
            require(
                not SCRIPT.exists() or SCRIPT.read_bytes() == src,
                "已安装其他版本，暂停。",
            )
            h.put(SCRIPT, src)
            button(h, "添加启动图标.cmd", "bind")
            button(h, "停用自动同步.cmd", "remove")
            button(h, "查看状态.cmd", "status")
            task("install")
            msg = "已启用每五分钟检查。请在桌面“Mnemon Sync”中添加客户端图标。"
        elif action == "status":
            p = HERE / "status.log"
            if p.is_file():
                print("\n".join(p.read_text(encoding="utf8").splitlines()[-8:]))
            h.sync("status", tmp)
            input("按回车退出")
            return
        elif action == "tick":
            try:
                msg = tick(h, tmp)
            except h.ClientBusy:
                msg = "有客户端或后台服务运行，跳过。"
        elif action == "launch":
            slot = sys.argv[2]
            require(slot in ("1", "2", "3"), "编号错误。")
            p = Path(h.load(HERE / ("launch" + slot + ".json"))["path"])
            require(
                p.is_file()
                and p.drive.endswith(":")
                and p.suffix.lower() in (".exe", ".lnk"),
                "请重新绑定可信的本机应用。",
            )
            msg = launch(h, tmp, p, os.startfile)
        else:
            raise RuntimeError("参数错误。")
        log(msg)
        print(msg)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if sys.argv[1:2] == ["tick"]:
            log(
                "暂停，下一轮重试。检查登录、网络、版本或交接状态。类型 "
                + type(exc).__name__
            )
        else:
            print(
                "未完成。",
                str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__,
            )
        sys.exit(1)
