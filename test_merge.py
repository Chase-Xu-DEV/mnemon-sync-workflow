import concurrent.futures
import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import types
import uuid
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

base = Path(__file__).resolve().parent
code = (base / "client.py").read_bytes()
if not __debug__:
    raise SystemExit("Run without -O")


def device(n, code=code):
    home = root / n
    home.mkdir(exist_ok=True)
    os.environ["HOME"] = str(home)
    os.environ["USERPROFILE"] = str(home)
    h = types.ModuleType(n)
    exec(compile(code, "client.py", "exec"), h.__dict__)
    assert h.ROOT.parent.resolve() == home.resolve()
    assert h.DB.resolve().is_relative_to(home.resolve())
    h.ROOT.mkdir(exist_ok=True)
    h.DB.parent.mkdir(exist_ok=True, parents=True)
    h.configure("https://gitee.com/example/sync-demo.git", "example")
    h.KEY.write_bytes(key)
    h.save(
        h.CFG,
        dict(url=h.GITEE, username=h.USERNAME, id=n, version="1.0.0", binpaths=[]),
    )
    h.quiet = lambda: None
    h.version = lambda: "1.0.0"
    h.ensure_private = lambda u: h.check(u == h.GITEE, "bad test destination")

    def route(repo, *args, data=b"", login=False):
        assert Path(repo).resolve().is_relative_to(root.resolve())
        args = [str(remote) if arg == h.GITEE else arg for arg in args]
        assert not any("://" in a for a in args)
        proc = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=" + str(root / "empty-hooks"),
                "-c",
                "protocol.allow=never",
                "-c",
                "protocol.file.allow=always",
                *args,
            ],
            cwd=repo,
            input=data,
            capture_output=True,
            timeout=30,
        )
        if proc.returncode:
            raise RuntimeError("local git " + args[0] + " failed")
        return proc.stdout

    h.git_call = route
    if not h.GIT.exists():
        h.git_call(home, "init", "--bare", str(h.GIT))
    return h


def call(h, mode="sync"):
    with h.lock(), tempfile.TemporaryDirectory(dir=h.ROOT) as t:
        return h.sync(mode, Path(t))


def db(h, sql, *values):
    with contextlib.closing(sqlite3.connect(h.DB)) as c:
        with c:
            return c.execute(sql, values).fetchall()


def add(h, content, k=None):
    k = k or uuid.uuid4().hex
    db(
        h,
        "INSERT INTO insights(id,content,created_at,updated_at) values (?,?,?,?)",
        k,
        content,
        h.now(),
        h.now(),
    )
    db(
        h,
        "insert into oplog(operation,insight_id,created_at) values('remember',?,?)",
        k,
        h.now(),
    )
    return k


def ls(h):
    return dict(
        db(h, "select id,content from insights where deleted_at is null order by id")
    )


def current(h):
    return h.decode(h.load(h.STATE)["tip"], Fernet(key), "1.0.0")[0]


def join(h):
    tip = git_ref()
    h.save(h.STATE, dict(local=None, tip=tip))
    call(h, "pull")


def git_ref():
    return (
        subprocess.check_output(
            ["git", "--git-dir=" + str(remote), "rev-parse", "refs/heads/main"]
        )
        .decode()
        .strip()
    )


with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    for k in list(os.environ):
        if k.startswith(("GIT_", "GCM_", "MNEMON_")):
            os.environ.pop(k)
    os.environ.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="Demo",
        GIT_COMMITTER_NAME="Demo",
        GIT_AUTHOR_EMAIL="demo@example.invalid",
        GIT_COMMITTER_EMAIL="demo@example.invalid",
    )
    remote = root / "test.git"
    key = Fernet.generate_key()
    subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
    a = device("mac")
    with contextlib.closing(sqlite3.connect(a.DB)) as conn:
        conn.executescript((base / "schema.sql").read_text(encoding="utf-8"))
    for i in range(10):
        add(a, "seed" + str(i), "seed" + str(i))
    box = Fernet(key)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        data = a.snapshot(a.DB, Path(tmp))
    payload = box.encrypt(data)
    meta = dict(
        format=1, store="shared", hash=a.sha(payload), owner=None, version="1.0.0"
    )
    rows = []
    for name, blob in [
        ("handoff.bin", box.encrypt(json.dumps(meta).encode())),
        ("memory.bin", payload),
    ]:
        oid = a.git("hash-object", "-w", "--stdin", data=blob).strip()
        rows.append(b"100644 blob " + oid + b"\t" + name.encode() + b"\n")
    tree = a.git("mktree", data=b"".join(rows)).decode().strip()
    tip = a.git("commit-tree", tree, "-m", "push").decode().strip()
    a.git("push", a.GITEE, tip + ":" + a.REF)
    a.save(a.STATE, dict(tip=tip, local=a.sha(data)))
    b = device("device_b")
    c = device("device_c")
    call(a)
    join(b)
    join(c)
    for i in range(5):
        add(a, "A" + str(i))
    for i in range(3):
        add(b, "B" + str(i))
    call(b)
    for i in range(5, 7):
        add(a, "A" + str(i))
    call(a)
    call(b)
    assert ls(a) == ls(b) and len(ls(a)) == 20
    tip = git_ref()
    call(b)
    call(a)
    assert git_ref() == tip
    print("PASS 10+5+3+2=20, no-op stable")
    ka = add(a, "same")
    kb = add(b, "same")
    db(
        b,
        "insert into edges(source_id,target_id,edge_type,created_at) values (?,?,?,?)",
        kb,
        "seed0",
        "semantic",
        a.now(),
    )
    call(a)
    call(b)
    call(a)
    assert len(ls(a)) == 21 and db(a, "select source_id from edges") == [(ka,)]
    print("PASS alias dedup & FK")
    db(a, "update insights set content='x' where id='seed1'")
    db(b, "update insights set content='y' where id='seed1'")
    db(a, "update insights set deleted_at='2026' where id='seed2'")
    db(b, "update insights set content='edited' where id='seed2'")
    db(a, "delete from insights where id='seed3'")
    call(a)
    call(b)
    call(a)
    assert (
        len(current(a)["conflicts"]) == 2
        and "seed2" not in ls(a)
        and "seed3" not in ls(b)
    )
    add(c, "late")
    call(c)
    call(b)
    assert ls(c) == ls(b) and "seed2" not in ls(c) and "seed3" not in ls(c)
    print("PASS concurrent edits, edit vs delete, hard delete, stale third device")

    def select(prompt):
        if "RESTORE" in prompt:
            return "RESTORE"
        return "2"

    with patch("builtins.input", side_effect=select):
        call(c, "resolve")
    call(a)
    assert not current(a)["conflicts"]
    call(b)
    assert (
        "seed2" in ls(a)
        and ls(a)["seed2"] == "edited"
        and ls(b)["seed2"] == "edited"
        and ls(a)["seed1"] == "y"
    )
    assert len(current(b)["conflicts"]) == 0
    print("PASS conflict resolution incl tombstone restore")
    add(a, "net1")
    orig = a.git

    def lost(*args, **kw):
        result = orig(*args, **kw)
        if args[0] == "push":
            raise subprocess.TimeoutExpired("git", 5)
        return result

    a.git = lost
    call(a)
    a.git = orig
    assert "net1" in ls(a).values() and not a.JOURNAL.exists()
    print("PASS lost acknowledgement")
    add(b, "net2")
    old = b.apply_live

    def fail(*args, **kw):
        raise RuntimeError("simulate power failure")

    b.apply_live = fail
    try:
        call(b)
        raise AssertionError
    except RuntimeError as e:
        assert "power failure" in str(e)
    b.apply_live = old
    add(b, "during-retry")
    call(b)
    call(a)
    assert (
        ls(a) == ls(b) and "net2" in ls(a).values() and "during-retry" in ls(a).values()
    )
    print("PASS interruption then new offline write")
    add(a, "race A")
    add(b, "race B")
    gate = threading.Barrier(2)

    def setup(h):
        orig = h.git

        def racing(*args, **kw):
            if args[0] == "push":
                h.git = orig
                gate.wait(timeout=10)
            return orig(*args, **kw)

        h.git = racing

    setup(a)
    setup(b)
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        list(pool.map(call, [a, b]))
    call(a)
    call(b)
    assert ls(a) == ls(b) and {"race A", "race B"} <= set(ls(a).values())
    print("PASS non-fast-forward retry")
    wrong = device("bad")
    wrong.KEY.write_bytes(Fernet.generate_key())
    try:
        join(wrong)
        raise AssertionError
    except wrong.InvalidToken:
        assert not wrong.DB.exists()
    print("PASS wrong key")
    assert (
        db(a, "pragma integrity_check") == [("ok",)]
        and db(a, "pragma foreign_key_check") == []
    )
    assert not subprocess.check_output(
        ["git", "--git-dir=" + str(remote), "fsck", "--no-dangling", "--full"]
    ).strip()
    print("PASS integrity")
    watch = types.ModuleType("watch")
    exec(
        compile((base / "watch.py").read_bytes(), "watch.py", "exec"),
        watch.__dict__,
    )
    assert watch.STAMP == a.sha(code), "Build first to refresh source hashes"
    add(a, "from-tick")
    os.utime(a.DB, (10, 10))
    watch.tick(a, root)
    launched = []
    watch.launch(b, root, "fake-client", launched.append)
    assert launched == ["fake-client"] and ls(a) == ls(b)
    print("PASS timer and launch core, stubbed operating system")
    install = types.ModuleType("setup")
    install.__file__ = str(base / "setup.py")
    exec(
        compile((base / "setup.py").read_bytes(), install.__file__, "exec"),
        install.__dict__,
    )
    for invalid in (
        "http://gitee.com/example/demo.git",
        "https://example.invalid/example/demo.git",
        "https://gitee.com/a/b.git?query",
        "https://gitee.com/../b.git",
        "https://user@gitee.com/a/b.git",
    ):
        try:
            a.configure(invalid, "example")
            raise AssertionError
        except RuntimeError:
            pass

    def prepare(device_name):
        model = device(device_name)
        model.CFG.unlink()
        shutil.rmtree(model.GIT)
        model.KEY.unlink()
        install.h = model
        install.R = model.ROOT
        install.APP = model.ROOT / "handoff.py"
        return model

    remote = root / "empty.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
    one = prepare("one")
    install.keygen()
    with contextlib.closing(sqlite3.connect(one.DB)) as conn:
        conn.executescript((base / "schema.sql").read_text(encoding="utf-8"))
    add(one, "synthetic note for init")
    install.provision("init", one.GITEE, one.USERNAME, root)
    initial = git_ref()
    for path, body in install.assets().items():
        if path.suffix == ".command" and sys.platform == "darwin":
            subprocess.run(["/bin/zsh", "-n"], input=body, check=True)
    two = prepare("two")
    two.KEY.write_bytes(one.KEY.read_bytes())
    install.provision("join", two.GITEE, two.USERNAME, root)
    assert ls(one) == ls(two) and git_ref() == initial
    add(two, "local only")
    before = ls(two)
    call(two, "preview")
    assert ls(two) == before and git_ref() == initial
    call(two, "pull")
    call(one, "push")
    assert ls(one) == ls(two) and git_ref() != initial
    three = prepare("three")
    install.keygen()
    shutil.copy(one.DB, three.DB)
    for mode in ("init", "join"):
        try:
            install.provision(mode, three.GITEE, three.USERNAME, root)
            raise AssertionError
        except RuntimeError as e:
            assert ("空私有库" if mode == "init" else "没有 shared") in str(e)
    assert not three.CFG.exists()
    print("PASS init, join, preview, bidirectional buttons, rejection guards")
    print("ALL TESTS PASSED")
