"""Small-store, three-way Mnemon handoff. Run with Python 3.10+ and cryptography."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

HOME = Path.home()
ROOT = HOME / ".mnemon-sync"
DATA = HOME / ".mnemon"
DB = DATA / "data" / "shared" / "mnemon.db"
GIT = ROOT / "mirror.git"
KEY = ROOT / "transfer.key"
CFG = ROOT / "config.json"
STATE = ROOT / "state.json"
REF = "refs/heads/main"
LIMIT = 24 * 1024 * 1024
SECRET = re.compile(
    rb"(?i)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|(?:github_pat_|gh[pousr]_|sk-[a-z0-9_-]*|glpat-|xox[baprs]-)[a-z0-9_-]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16}|(?:api[_-]?key|password|secret|access[_-]?token|authorization|passwd|private[_-]?key|token)[\x22\x27\s]*[:=][\x22\x27\s]*[^\s,\x22\x27]{4,}|bearer\s+[\w.~-]{8,}|[a-z]+://[^\s/:]+:[^\s/@]+@"
)


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def put(path, b):
    tmp = path.with_name(".tmp-" + uuid.uuid4().hex)
    with tmp.open("xb") as f:
        f.write(b)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save(p, d):
    put(p, json.dumps(d, ensure_ascii=False).encode())


def load(p):
    return json.loads(p.read_bytes()) if p.exists() else {}


def run(args, data=b"", cwd=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            (
                "GIT_DIR",
                "GIT_WORK_TREE",
                "GIT_INDEX",
                "GIT_OBJECT",
                "GIT_AUTHOR",
                "GIT_COMMITTER",
                "GIT_CONFIG",
            )
        )
    }
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_AUTHOR_NAME="Mnemon",
        GIT_AUTHOR_EMAIL="memory@localhost",
        GIT_COMMITTER_NAME="Mnemon",
        GIT_COMMITTER_EMAIL="memory@localhost",
    )
    r = subprocess.run(
        args, input=data, cwd=cwd, env=env, capture_output=True, timeout=100
    )
    check(
        r.returncode == 0,
        "命令失败。请检查网络、Git 凭据、版本、分支权限及远端变动。未确认交接，请保留本机数据并重试。",
    )
    return r.stdout


GITEE = None
USERNAME = None


def configure(url, username):
    global GITEE, USERNAME
    part = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}"
    check(
        isinstance(url, str)
        and re.fullmatch(r"https://gitee\.com/" + part + "/" + part + r"\.git", url)
        and ".." not in url,
        "请使用 https://gitee.com/OWNER/REPO.git，不要在地址中填写凭据。",
    )
    check(
        isinstance(username, str) and re.fullmatch(part, username),
        "请填写有效的 Gitee 用户名。",
    )
    GITEE, USERNAME = url, username


def ensure_private(url):
    check(url and url == GITEE, "仓库地址不符，停止。")
    # Check visibility without any credentials. Do not interpret network failures as privacy.
    curl = "curl.exe" if os.name == "nt" else "/usr/bin/curl"
    for addr, expected in [
        (url + "/info/refs?service=git-upload-pack", "401"),
        (
            "https://gitee.com/api/v5/repos/"
            + url.removeprefix("https://gitee.com/")[:-4],
            "404",
        ),
    ]:
        r = subprocess.run(
            [
                curl,
                "-q",
                "-sS",
                "--connect-timeout",
                "8",
                "--max-time",
                "20",
                "--retry",
                "1",
                "-o",
                os.devnull,
                "-w",
                "%{http_code}",
                addr,
            ],
            capture_output=True,
            timeout=52,
        )
        code = r.stdout.decode(errors="ignore").strip()
        check(
            r.returncode == 0 and code == expected,
            "Gitee 匿名访问检查未通过（HTTP "
            + code
            + "）。请检查网络及仓库私有状态，未继续传输。",
        )


def git_call(repo, *a, data=b"", login=False):
    helper = "manager" if os.name == "nt" else "osxkeychain"
    exe = "git" if sys.platform != "darwin" else "/usr/bin/git"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("GIT_", "GCM_", "SSH_ASKPASS", "CURL_TRACE"))
    }
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_TERMINAL_PROMPT="1" if login else "0",
        GIT_AUTHOR_NAME="Mnemon",
        GIT_AUTHOR_EMAIL="memory@localhost",
        GIT_COMMITTER_NAME="Mnemon",
        GIT_COMMITTER_EMAIL="memory@localhost",
    )
    cmd = [
        exe,
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=" + helper,
        "-c",
        "credential.useHttpPath=true",
        "-c",
        "credential.username=" + USERNAME,
        "-c",
        "http.followRedirects=false",
        "-c",
        "http.sslVerify=true",
        "-c",
        "core.hooksPath=" + str(ROOT / "no-hooks"),
        "-c",
        "push.followTags=false",
        "-c",
        "push.recurseSubmodules=no",
        *a,
    ]
    for arg in a:
        if "://" in arg:
            check(arg == GITEE, "拒绝访问非指定远端。")
    if login:
        check(a == ("ls-remote", GITEE), "只允许在读取指定仓库时交互登录。")
        r = subprocess.run(cmd, cwd=repo, env=env, stdout=subprocess.PIPE, timeout=600)
        check(
            r.returncode == 0,
            "Gitee 登录未成功，请核对当前账号的 Git 密码或令牌并重试。",
        )
        return r.stdout
    r = subprocess.run(
        cmd, input=data, cwd=repo, env=env, capture_output=True, timeout=120
    )
    if r.returncode != 0:
        msg = r.stderr.lower()
        if any(
            s in msg
            for s in (
                b"authentication",
                b"username",
                b"password",
                b"credentials",
                b"401",
            )
        ):
            raise RuntimeError("Gitee 登录未生效。请运行 setup.py login 重新登录。")
        if a[0] == "merge-base":
            raise RuntimeError("远端与本机历史不连续，停止。")
        if a[0] == "push":
            raise RuntimeError(
                "Gitee 推送未确认，可能是网络、写入权限或分支变化。请从本机重试，不要换机。"
            )
        raise RuntimeError("Gitee 操作 " + a[0] + " 失败，请核对网络和仓库权限。")
    return r.stdout


def git(*a, data=b""):
    return git_call(GIT, *a, data=data)


def deadline():
    end = time.monotonic() + 15

    def progress(*_):
        check(time.monotonic() < end, "数据库忙或备份超时。请退出全部 Agent 后再试。")

    return progress


def validate(con):
    con.execute("PRAGMA trusted_schema=OFF")
    check(
        con.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
        "SQLite 完整性检查失败。",
    )
    check(
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE name='insights' AND type='table'"
        ).fetchone(),
        "未识别为 Mnemon 库。",
    )


def snapshot(path, tmp):
    if not path.exists():
        return None
    check(path.stat().st_size <= LIMIT, "超过工具的 24 MiB 小库限制，请先评估容量。")
    p = tmp / (uuid.uuid4().hex + ".db")
    with (
        contextlib.closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as src,
        contextlib.closing(sqlite3.connect(p)) as dst,
    ):
        src.backup(dst, pages=256, progress=deadline())
        validate(dst)
    b = p.read_bytes()
    check(len(b) <= LIMIT, "超过工具的 24 MiB 小库限制。")
    return b


def inspect(b, tmp):
    check(
        b and len(b) <= LIMIT and b.startswith(b"SQLite format 3\0"), "快照格式无效。"
    )
    p = tmp / (uuid.uuid4().hex + ".db")
    put(p, b)
    with contextlib.closing(sqlite3.connect(p)) as con:
        validate(con)
        check(
            not SECRET.search(b), "快照疑似含密钥，已暂停。请在本机排查，勿发送原文。"
        )
        for (name,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ):
            table = '"' + name.replace('"', '""') + '"'
            for row in con.execute("SELECT * FROM " + table):
                for v in row:
                    if isinstance(v, str):
                        check(
                            not SECRET.search(v.encode()),
                            "疑似含凭据，停止同步。请仅在本机排查。",
                        )
    return p


def fingerprint(b):
    return sha(b) if b else None


def version():
    cli = shutil.which("mnemon")
    check(cli, "找不到 mnemon，请先安装并检查 PATH。")
    s = run([cli, "--version"]).decode().strip()
    match = re.search(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", s)
    return match.group() if match else s


def desktop():
    if os.name == "nt":
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, "Desktop")[0]))
    return HOME / "Desktop"


@contextlib.contextmanager
def lock():
    with (ROOT / "busy").open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                if not f.tell():
                    f.write(b"0")
                    f.flush()
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("已有同步操作，请稍候。")
        yield


class ClientBusy(RuntimeError):
    pass


def _gateway():
    # The Hermes desktop client may exit while its Python gateway stays alive.
    from datetime import datetime

    try:
        directory = Path(os.environ.get("HERMES_HOME") or HOME / ".hermes").expanduser()
        g = load(directory / "gateway_state.json")
        pidinfo = load(directory / "gateway.pid")
        pid = int(pidinfo["pid"])
        if pid <= 0 or pidinfo.get("kind") != "hermes-gateway":
            return None, False
        try:
            stamp = datetime.fromisoformat(
                g["updated_at"].replace("Z", "+00:00")
            ).timestamp()
            idle = (
                g.get("pid") == pid
                and g.get("kind") == "hermes-gateway"
                and g.get("start_time") == pidinfo.get("start_time")
                and g.get("gateway_state") == "running"
                and g.get("active_agents") == 0
                and not g.get("active_work")
                and not g.get("restart_requested")
                and -10 <= time.time() - stamp <= 180
            )
        except (KeyError, ValueError, TypeError, AttributeError):
            idle = False
        return pid, idle
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return None, False


def _client(name, args):
    # Check the executable and actual interpreter entry point, not arbitrary arguments.
    name = name.strip().replace(chr(92), "/").rsplit("/", 1)[-1].lower()
    name = re.sub(r"\.(exe|cmd|app|js|mjs)$", "", name)
    names = {
        "hermes": "Hermes",
        "hermes agent": "Hermes Agent",
        "hermes-agent": "Hermes Agent",
        "hermes-acp": "Hermes ACP",
        "dsh": "DSH",
        "deepseek harness": "DeepSeek Harness",
        "minimax code": "MiniMax Code",
        "mcode": "MiniMax Code",
        "mnemon": "Mnemon",
    }
    if name in names:
        return names[name]
    if not re.fullmatch(r"(?:pythonw?[\d.]*|node|bun|deno|bash|zsh|sh)", name):
        return None
    a = args.lower().replace(chr(92), "/")
    if name.startswith("python") and re.search(
        r"\s-c\s+.{0,400}(?:from hermes_cli\.main import main|runpy\.run_module\(.gateway\.)",
        a,
    ):
        return "Hermes CLI"
    try:
        words = shlex.split(a)
    except ValueError:
        return None
    if not words:
        return None
    i = 1
    while i < len(words) and words[i] in ("-p", "-u", "-b", "-i", "-s", "-eager", "--"):
        i += 1
    if i == len(words):
        return None
    if words[i] == "-m" and i + 1 < len(words):
        return (
            "Hermes CLI"
            if words[i + 1].split(".")[0] in ("hermes_cli", "hermes_agent")
            else None
        )
    if words[i].startswith("-"):
        return None
    script = words[i]
    base = re.sub(r"\.(?:cmd|c?js|mjs|py|exe)$", "", script.rsplit("/", 1)[-1])
    if base in names:
        return names[base]
    if "/@deepseek-ai/dsh/" in script:
        return "DSH"
    if "/@minimax-ai/code/" in script or "/.minimax-code/" in script:
        return "MiniMax Code"
    if "/@mnemon-dev/mnemon/" in script:
        return "Mnemon"
    if "/hermes_cli/" in script and base in ("main", "__main__"):
        return "Hermes CLI"
    return None


def _mac_rows():
    # Use untruncated executable paths, without dumping command lines to logs.
    def field(fmt):
        buf = run(["/bin/ps", "-axww", "-o", "uid=,pid=," + fmt + "="]).decode(
            errors="replace"
        )
        result = {}
        for line in buf.splitlines():
            cols = line.split(None, 2)
            if len(cols) == 3 and cols[0] == str(os.getuid()) and cols[1].isdigit():
                result[int(cols[1])] = cols[2]
        return result

    processes = field("comm")
    check(os.getpid() in processes, "无法核对本机进程，请从登录用户的终端重试。")
    args = field("args")
    return [(pid, name, args.get(pid, "")) for pid, name in processes.items()]


def _win_rows():
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "Get-CimInstance Win32_Process | ForEach-Object { "
        "$a=''; if ($_.Name -match '^(python|node|bun|deno|bash|zsh|sh)') { $a=$_.CommandLine }; "
        "ConvertTo-Json -Compress -InputObject @($_.ProcessId,$_.Name,$a) }",
    ]
    rows = [
        json.loads(line)
        for line in run(cmd).decode("utf-8-sig").splitlines()
        if line.strip()
    ]
    check(
        any(pid == os.getpid() for pid, _, _ in rows),
        "无法核对 Windows 进程，请从当前用户终端重试。",
    )
    return rows


def _db_users():
    if sys.platform != "darwin":
        return set()
    paths = [
        str(f)
        for f in (
            DB,
            Path(str(DB) + "-wal"),
            Path(str(DB) + "-shm"),
            Path(str(DB) + "-journal"),
        )
        if f.exists()
    ]
    if not paths:
        return set()
    result = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-Fp", *paths], capture_output=True, timeout=12
    )
    ids = {
        int(line[1:])
        for line in result.stdout.splitlines()
        if line[:1] == b"p" and line[1:].isdigit()
    }
    if not ids:
        check(
            result.returncode == 1
            and not result.stderr.strip()
            and not result.stdout.strip(),
            "未能核实共享库是否被占用，请检查本机 lsof 权限后重试。",
        )
    return ids


def quiet():
    check(sys.platform in ("darwin", "win32"), "真实同步只支持 macOS 和 Windows。")
    try:
        rows = _win_rows() if os.name == "nt" else _mac_rows()
        gateway, idle = _gateway() if sys.platform == "darwin" else (None, False)
        busy = {}
        for pid, name, args in rows:
            if pid == os.getpid():
                continue
            exe = name.rsplit("/", 1)[-1].lower()
            if pid == gateway and re.fullmatch(
                r"pythonw?[\d.]*|hermes(?:-agent)?", exe
            ):
                if not idle:
                    busy[pid] = "Hermes Gateway（任务运行中或状态待核实）"
                continue
            label = _client(name, args or "")
            if label:
                busy[pid] = label
        for pid in _db_users():
            busy[pid] = busy.get(pid, "进程") + "（正在打开 shared 库）"
        if busy:
            detail = "、".join(
                f"{label} [PID {pid}]" for pid, label in sorted(busy.items())
            )
            raise ClientBusy(
                "请先保存工作并正常退出下列程序，或等待任务结束：" + detail
            )
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        raise RuntimeError(
            "无法核实本地占用情况，请检查进程查询权限。" + type(e).__name__
        ) from None


import collections
import copy
import datetime
import unicodedata

FIELDS = {
    "insights": "id content category importance tags entities source access_count stored_at created_at updated_at deleted_at last_accessed_at embedding effective_importance".split(),
    "edges": "source_id target_id edge_type weight metadata created_at".split(),
    "oplog": "id operation insight_id detail created_at".split(),
}
CORE = ("content", "category", "importance", "tags", "entities", "source")


def now():
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def schema(c):
    c.execute("PRAGMA trusted_schema=OFF")
    names = {
        n
        for (n,) in c.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
        )
    }
    check(names == set(FIELDS), "数据库结构与 Mnemon 1.0.0 不符，未写入。")
    for table, fields in FIELDS.items():
        check(
            [x[1] for x in c.execute("pragma table_info(" + table + ")")] == fields,
            "字段版本不同，未写入。",
        )
    check(
        not c.execute(
            "select 1 from sqlite_master where type='trigger' and name!='set_insight_stored_at'"
        ).fetchone(),
        "发现未知触发器。",
    )


def read_rows(c):
    schema(c)
    items = {
        r[0]: dict(zip(FIELDS["insights"], r))
        for r in c.execute("select * from insights")
    }
    edges = {r[:3]: r[3:] for r in c.execute("select * from edges")}
    log = [tuple(r) for r in c.execute("select * from oplog order by id")]
    check(not c.execute("pragma foreign_key_check").fetchone(), "存在失效关联，暂停。")
    return items, edges, log


def unpack(raw, tmp):
    p = inspect(raw, tmp)
    with contextlib.closing(sqlite3.connect(p)) as c:
        return read_rows(c)


def replace_rows(c, old, new):
    a, e, l = new
    # Retain the Mnemon schema. Only the three known tables may change.
    c.execute("delete from edges")
    c.execute("delete from insights")
    c.execute("delete from oplog")
    c.executemany(
        "insert into insights values("
        + ",".join("?" for _ in FIELDS["insights"])
        + ")",
        [tuple(a[k][f] for f in FIELDS["insights"]) for k in sorted(a)],
    )
    c.executemany(
        "insert into edges values(?,?,?,?,?,?)", [k + e[k] for k in sorted(e)]
    )
    c.executemany("insert into oplog values(?,?,?,?,?)", l)
    check(read_rows(c) == new, "写入后逐条核对失败，回滚。")
    validate(c)


def render(raw, old, new, tmp):
    if old == new:
        return raw
    p = inspect(raw, tmp)
    with contextlib.closing(sqlite3.connect(p)) as c:
        with c:
            c.execute("begin immediate")
            replace_rows(c, old, new)
    out = snapshot(p, tmp)
    check(unpack(out, tmp) == new, "临时库校验失败。")
    return out


def apply_live(old, new, raw, tmp):
    if old == new:
        return
    quiet()
    if old is None:
        check(not DB.exists(), "首次下载时发现新库，未覆盖。")
        DB.parent.mkdir(exist_ok=True, parents=True)
        stage = DB.parent / ("first-" + uuid.uuid4().hex + ".tmp")
        try:
            put(stage, raw)
            os.link(stage, DB)
        finally:
            stage.unlink(missing_ok=True)
        return
    with contextlib.closing(
        sqlite3.connect(DB.resolve().as_uri() + "?mode=rw", uri=True, timeout=3)
    ) as c:
        c.execute("pragma foreign_keys=on")
        with c:
            c.execute("begin immediate")
            check(read_rows(c) == old, "客户端刚刚写入，未覆盖。请退出客户端后再同步。")
            replace_rows(c, old, new)


def core(r):
    return tuple(r[k] for k in CORE)


def deleted(r):
    return r.get("deleted_at") is not None


def public_row(r):
    return {k: v for k, v in r.items() if k != "embedding"}


def stable(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def arrays(x, y):
    a, b = json.loads(x or "[]"), json.loads(y or "[]")
    check(type(a) == type(b) == list, "标签格式异常。")
    return json.dumps(list(dict.fromkeys(a + b)), ensure_ascii=False)


def canonical(k, aliases):
    seen = set()
    while k in aliases:
        check(k not in seen, "别名循环，停止。")
        seen.add(k)
        k = aliases[k]
    return k


def remap(db, aliases):
    if not aliases:
        return db
    items, edges, log = db
    out = {}
    links = {}
    for k, v in items.items():
        key = canonical(k, aliases)
        check(key not in out, "检测到重复别名，保留原库。")
        out[key] = dict(v, id=key)
    for (s, t, k), v in edges.items():
        a = canonical(s, aliases)
        b = canonical(t, aliases)
        if a != b or s == t:
            links[(a, b, k)] = v
    return out, links, [(i, op, canonical(k, aliases), d, t) for i, op, k, d, t in log]


def merge_item(key, b, l, r, issues, duplicate=False):
    if b is None and (l is None or r is None):
        return (l or r).copy()
    if l is None:
        l = dict(b, deleted_at=b["deleted_at"] or now())
    if r is None:
        r = dict(b, deleted_at=b["deleted_at"] or now())
    x = r.copy()
    clash = False
    if b and deleted(b) and not deleted(r) and deleted(l):
        # An explicit resolution on the server may restore a tombstone. A stale
        # replica that still holds that tombstone must not erase the resolution.
        x = r.copy()
        clash = core(l) != core(b)
    elif deleted(l) or deleted(r):
        x = (r if deleted(r) else l).copy()
        if deleted(l) != deleted(r):
            active = l if not deleted(l) else r
            clash = b is None or core(active) != core(b) or deleted(b)
    elif duplicate:
        for f in ("tags", "entities"):
            x[f] = arrays(r[f], l[f])
        x["importance"] = max(l["importance"], r["importance"])
    else:
        for f in CORE:
            if l[f] == r[f]:
                continue
            if b and b[f] == r[f]:
                x[f] = l[f]
            elif b and b[f] == l[f]:
                pass
            else:
                clash = True
        if clash:
            x = r.copy()
    if clash:
        pair = [public_row(q) for q in (r, l)]
        signature = sha(stable([(q["id"], core(q), deleted(q)) for q in pair]).encode())
        issues.setdefault(signature, dict(key=key, versions=pair, time=now()))
    if x["content"] == l["content"] and x["content"] != r["content"]:
        x["embedding"] = l["embedding"]
    elif x["content"] == l["content"] == r["content"] and x["embedding"] is None:
        x["embedding"] = l["embedding"]
    for f in ("updated_at", "last_accessed_at", "access_count"):
        x[f] = max((q[f] for q in (l, r) if q[f] is not None), default=None)
    if (l.get("last_accessed_at") or "") > (r.get("last_accessed_at") or ""):
        x["effective_importance"] = l["effective_importance"]
    return x


def merge(base, local, cloud, meta):
    aliases = meta["aliases"]
    issues = meta["conflicts"]
    base = remap(base, aliases)
    local = remap(local, aliases)
    cloud = remap(cloud, aliases)
    b, l, r = base[0], local[0], cloud[0]

    # Deduplicate independent additions only, never silently collapse previously distinct rows.
    def ident(x):
        return (
            unicodedata.normalize("NFC", x["content"]).strip(),
            x["category"],
            x["source"],
        )

    candidates = collections.defaultdict(list)
    for k in sorted(r.keys() - b.keys() - l.keys()):
        if not deleted(r[k]):
            candidates[ident(r[k])].append(k)
    duplicates = set()
    for k in sorted(l.keys() - b.keys() - r.keys()):
        matches = candidates[ident(l[k])]
        if not deleted(l[k]) and matches:
            ref = matches.pop(0)
            aliases[k] = ref
            duplicates.add(ref)
    local = remap(local, aliases)
    b, l, r = base[0], local[0], cloud[0]
    items = {
        k: merge_item(k, b.get(k), l.get(k), r.get(k), issues, k in duplicates)
        for k in sorted(set(b) | set(l) | set(r))
    }
    be, le, re_ = base[1], local[1], cloud[1]
    links = {}
    for key in be.keys() | le.keys() | re_.keys():
        x, y, z = (q.get(key) for q in (be, le, re_))
        chosen = (
            y
            if x == z
            else z
            if x == y or y == z
            else (
                None
                if y is None or z is None
                else max([y, z], key=lambda v: (v[2], v[0]))
            )
        )
        if chosen is not None and key[0] in items and key[1] in items:
            links[key] = chosen
    log = list(cloud[2])
    n = max((v[0] for v in log), default=0)
    counts = collections.Counter(q[1:] for q in log) | collections.Counter(
        q[1:] for q in base[2]
    )
    for row in local[2]:
        if counts[row[1:]]:
            counts[row[1:]] -= 1
        else:
            n += 1
            log.append((n,) + row[1:])
    return items, links, log


def troubleshoot(result, meta):
    issues = meta["conflicts"]
    items = result[0]
    if not issues:
        print("没有待处理的冲突。")
    for token, entry in list(issues.items()):
        key = canonical(entry["key"], meta["aliases"])
        current = items[key]
        choices = entry["versions"]
        print("冲突编号", token[:10], "时间", entry["time"])
        for i, q in enumerate([current] + choices):
            print(
                i,
                "已删除" if deleted(q) else "有效",
                json.dumps({f: q[f] for f in CORE}, ensure_ascii=False),
            )
        answer = input(
            "保留当前版本并结案输 0，采用版本 1 或 2 输对应数字，保留两条有效记录输 3，回车跳过："
        ).strip()
        if answer not in ("0", "1", "2", "3"):
            continue
        if answer == "3":
            if (
                any(deleted(q) for q in choices)
                or deleted(current)
                or core(current) not in [core(q) for q in choices]
            ):
                print("有删除标记或后续修改，已跳过。")
                continue
            other = next((q for q in choices if core(q) != core(current)), None)
            if other:
                kid = str(uuid.uuid4())
                items[kid] = dict(
                    other,
                    id=kid,
                    embedding=None,
                    updated_at=now(),
                    created_at=now(),
                    stored_at=now(),
                )
        elif answer != "0":
            v = choices[int(answer) - 1]
            if (
                deleted(current)
                and not deleted(v)
                and input("这会恢复已删除内容，输入 RESTORE 确认：") != "RESTORE"
            ):
                continue
            items[key] = dict(
                current,
                **{f: v[f] for f in CORE},
                embedding=None,
                deleted_at=v["deleted_at"],
                updated_at=now(),
            )
        del issues[token]


JOURNAL = ROOT / "merge-pending.json"


def decode(rev, box, version_id):
    check(re.fullmatch("[0-9a-f]{40,64}", rev or ""), "版本号无效。")
    check(
        git("ls-tree", "--name-only", rev).splitlines()
        == [b"handoff.bin", b"memory.bin"],
        "不是预期的加密仓库。",
    )

    def blob(n):
        key = rev + ":" + n
        check(int(git("cat-file", "-s", key)) <= 2 * LIMIT, "加密文件超出限制。")
        return git("cat-file", "blob", key)

    meta = json.loads(box.decrypt(blob("handoff.bin")))
    payload = blob("memory.bin")
    check(
        meta["format"] in (1, 2)
        and meta["store"] == "shared"
        and meta["hash"] == sha(payload)
        and meta["version"] == version_id,
        "远端版本或校验不匹配。",
    )
    if meta["format"] == 2:
        check(
            meta.get("owner") is None
            and isinstance(meta["aliases"], dict)
            and isinstance(meta["conflicts"], dict),
            "合并记录格式异常。",
        )
    else:
        meta.update(aliases={}, conflicts={})
    return meta, box.decrypt(payload)


def read_remote(url, box, old):
    ensure_private(url)
    git("fetch", "--no-tags", url, REF)
    tip = git("rev-parse", "FETCH_HEAD").decode().strip()
    if old:
        git("merge-base", "--is-ancestor", old, tip)
    meta, data = decode(tip, box, "1.0.0")
    git("update-ref", "refs/local/seen", tip)
    return tip, meta, data


def make_commit(tip, meta, data, box):
    payload = box.encrypt(data)
    meta = dict(meta, owner=None, format=2, hash=sha(payload), parent=tip)
    encoded = stable(meta).encode()
    check(not SECRET.search(encoded), "冲突记录疑似含凭据，未上传。")
    hp = box.encrypt(encoded)
    check(len(hp) <= 2 * LIMIT, "冲突档案过大，请先核对。")
    rows = []
    for name, b in [("handoff.bin", hp), ("memory.bin", payload)]:
        oid = git("hash-object", "-w", "--stdin", data=b).strip()
        rows.append(b"100644 blob " + oid + b"\t" + name.encode() + b"\n")
    tree = git("mktree", data=b"".join(rows)).decode().strip()
    rev = (
        git("commit-tree", tree, *(["-p", tip] if tip else []), "-m", "sync")
        .decode()
        .strip()
    )
    git("update-ref", "refs/local/candidate", rev)
    return rev


def protect(local, box):
    if local is None:
        return None
    folder = ROOT / "backups"
    check(not folder.is_symlink(), "备份路径异常。")
    folder.mkdir(exist_ok=True)
    p = folder / ("merge-" + sha(local) + ".bin")
    if not p.exists():
        put(p, box.encrypt(local))
    check(box.decrypt(p.read_bytes()) == local, "备份校验失败。")
    return p.name


def recover(box, tip, state, local, tmp):
    j = load(JOURNAL)
    if not j:
        return None
    if state.get("tip") == j["rev"] and state.get("format") == 2:
        JOURNAL.unlink()
        return None
    check(j["base"] == state.get("tip"), "本机基线已变化，请保留数据核查。")
    if j["rev"] != tip:
        inhistory = git("rev-list", tip, "^" + j["base"]).decode().splitlines()
        if j["rev"] not in inhistory:
            check(j["phase"] == "sending", "远端历史未包含已确认版本，暂停。")
            JOURNAL.unlink()
            return None
    _, target = decode(j["rev"], box, "1.0.0")
    if not j["before"]:
        check(
            local is None or unpack(local, tmp) == unpack(target, tmp),
            "首次同步中断且本机已有不同数据，请先备份。",
        )
        return target
    check(re.fullmatch(r"merge-[a-f0-9]{64}\.bin", j["before"]), "备份名异常。")
    before = box.decrypt((ROOT / "backups" / j["before"]).read_bytes())
    check(local is not None, "同步期间本机库丢失，已停止。")
    if unpack(local, tmp) == unpack(target, tmp):
        return target
    if j["phase"] == "applying" and unpack(local, tmp) != unpack(before, tmp):
        raise RuntimeError("本机提交中断后又有新写入，已保留加密副本，请核对。")
    return before


def mark(tip, digest):
    git("update-ref", "refs/local/last", tip)
    save(STATE, dict(format=2, tip=tip, local=digest))
    JOURNAL.unlink(missing_ok=True)


def validate_cfg():
    cfg = load(CFG)
    configure(cfg.get("url"), cfg.get("username"))
    check(cfg.get("version") == "1.0.0" and KEY.is_file(), "请先配置 Gitee 及原密钥。")
    check(
        not any(
            p.is_symlink()
            for p in (
                ROOT,
                GIT,
                KEY,
                DB,
                DB.parent,
                DATA / "data",
                DATA,
                STATE,
                CFG,
                JOURNAL,
            )
        ),
        "检测到符号链接，请核对。",
    )
    check(not (DATA / "mnemon.db").exists(), "发现旧数据库，未写入。")
    check(
        os.getenv("MNEMON_STORE", "shared") == "shared"
        and Path(os.getenv("MNEMON_DATA_DIR", DATA)).expanduser().resolve()
        == DATA.resolve(),
        "当前环境指向其他库。",
    )
    os.environ["PATH"] = os.pathsep.join(
        dict.fromkeys(
            cfg.get("binpaths", []) + os.environ.get("PATH", "").split(os.pathsep)
        )
    )
    check(version() == cfg["version"], "Mnemon 版本不匹配。")
    return cfg


def merge_once(mode, tmp):
    cfg = validate_cfg()
    st = load(STATE)
    check(st.get("tip"), "缺少上次共同版本，请先恢复交接配置。")
    box = Fernet(KEY.read_bytes().strip())
    tip, meta, data = read_remote(GITEE, box, st["tip"])
    if mode == "status":
        print(
            "Gitee",
            tip[:10],
            "协议版本",
            meta["format"],
            "待处理冲突",
            len(meta["conflicts"]),
            "本地待确认",
            JOURNAL.exists(),
        )
        print("云端基线与本机一致" if tip == st["tip"] else "有新版本，待合并")
        return "状态检查完成"
    if meta["format"] == 1:
        check(
            meta["owner"] is None or (meta["owner"] == cfg["id"] and st["tip"] == tip),
            "另一台旧版设备仍持有使用权，请先在该机推送。",
        )
    quiet()
    local = snapshot(DB, tmp)
    check(local or st.get("local") is None, "已配置的本地库丢失，不做覆盖。")
    check(
        not local or st.get("local") is not None or JOURNAL.exists(),
        "未建立基线前本机已有数据，请先核对。",
    )
    if (
        mode not in ("resolve", "preview")
        and meta["format"] == 2
        and local
        and not JOURNAL.exists()
        and tip == st["tip"]
        and sha(local) == st.get("local")
    ):
        return "已是最新版本。待处理冲突 " + str(len(meta["conflicts"]))
    check(mode != "preview" or not JOURNAL.exists(), "存在待恢复的合并。请先运行同步。")
    base_override = recover(box, tip, st, local, tmp)
    cloud = unpack(data, tmp)
    old = unpack(local, tmp) if local else None
    record = copy.deepcopy(meta)
    if old is None:
        new = copy.deepcopy(cloud)
    else:
        if base_override is not None:
            base = unpack(base_override, tmp)
        elif st["tip"] == tip:
            base = cloud
        else:
            _, raw = decode(st["tip"], box, cfg["version"])
            base = unpack(raw, tmp)
        new = merge(base, old, cloud, record)
    if mode == "resolve":
        troubleshoot(new, record)
    raw = render(data, cloud, new, tmp)
    changed = new != cloud or record != meta or meta["format"] != 2
    if mode == "preview":
        return "只读预演完成，合并后有效记忆 %d 条，待处理冲突 %d 条。" % (
            sum(not deleted(v) for v in new[0].values()),
            len(record["conflicts"]),
        )
    quiet()
    check(snapshot(DB, tmp) == local, "合并准备期间有本机改动，等待下次重试。")
    if not changed and old == new:
        mark(tip, fingerprint(local))
        return "本地和云端内容一致。待处理冲突 " + str(len(record["conflicts"]))
    backup = protect(local, box)
    rev = make_commit(tip, record, raw, box) if changed else tip
    j = dict(base=st["tip"], rev=rev, before=backup, phase="sending")
    if changed:
        ensure_private(GITEE)
        if git("ls-remote", GITEE, REF).split()[0].decode() != tip:
            raise Race()
        quiet()
        check(snapshot(DB, tmp) == local, "准备上传时数据库发生变化，保留本机版本。")
        save(JOURNAL, j)
        try:
            git("push", GITEE, rev + ":" + REF)
        except (RuntimeError, subprocess.TimeoutExpired):
            if git("ls-remote", GITEE, REF).split()[0].decode() == tip:
                raise
            raise Race()
    if git("ls-remote", GITEE, REF).split()[0].decode() != rev:
        raise Race()
    if new != old:
        quiet()
        check(snapshot(DB, tmp) == local, "同步期间出现本地写入，下一轮继续合并。")
        j["phase"] = "applying"
        save(JOURNAL, j)
        try:
            apply_live(old, new, raw, tmp)
        except Exception:
            j["phase"] = "sending"
            save(JOURNAL, j)
            raise
    final = snapshot(DB, tmp)
    check(unpack(final, tmp) == new, "本机写入后有新变化，已保留备份，请核对。")
    mark(rev, sha(final))
    return "双向同步完成。有效记忆 %d 条，待处理冲突 %d 条，版本 %s。" % (
        sum(not deleted(x) for x in new[0].values()),
        len(record["conflicts"]),
        rev[:10],
    )


class Race(Exception):
    pass


def sync(mode, tmp):
    for attempt in range(4):
        try:
            with tempfile.TemporaryDirectory(dir=tmp) as d:
                msg = merge_once(mode, Path(d))
            print(msg, flush=True)
            return msg
        except Race:
            if mode == "resolve":
                raise RuntimeError("处理冲突时远端有变化，请重新核对。")
            if attempt == 3:
                raise RuntimeError("其他电脑持续写入，请稍后重试。")
            time.sleep(0.5 * (attempt + 1))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode", choices=["pull", "push", "sync", "preview", "resolve", "status"]
    )
    opt = parser.parse_args()
    check(CFG.is_file(), "请先按 README 完成配置。")
    with lock(), tempfile.TemporaryDirectory(dir=ROOT) as td:
        sync(opt.mode, Path(td))


if __name__ == "__main__":
    try:
        main()
    except InvalidToken:
        sys.exit("认证解密失败，请检查原密钥和版本。")
    except RuntimeError as e:
        sys.exit("暂停：" + str(e))
    except (Exception, KeyboardInterrupt) as e:
        sys.exit("同步未确认，请保留本地数据并重试。" + type(e).__name__)
