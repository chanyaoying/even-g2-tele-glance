"""Start, test, look at and release a project: the general part, the same for every project. Its own part is ./dev beside this folder.

  ./dev start [SITE]        the site with made-up data, until ./dev stop
  ./dev check [PART ...]    every test; with names, only those parts (./dev parts lists them)
  ./dev look FOLDER [SITE [SCREEN ...]]
                            pictures: phone and desktop, light and dark
  ./dev stop
  ./dev passed              has this exact version passed the whole check? deploy.sh asks this
  ./dev cause PART "..."    what made a part fail by chance, when it was nothing in this folder
  ./dev released            deploy.sh says so; notes the release's numbers
  ./dev releases            those numbers, a line for each release

A whole check of committed files is remembered by their content, so the same version isn't tested twice, and an earlier version that passed
can be put back at once. Nothing is tried twice by itself. A part that fails, and then passes on the very same content, has failed by chance:
that counts as a failure until its cause is found. devkit/README.md says how.
"""
import concurrent.futures as cf
import datetime
import fcntl
import fnmatch
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import releases

AT_ONCE = 5
TEST_FILES = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_test\.go|[^/]+\.test\.(tsx?|sh)|[^/]+\.spec\.ts)$")
AGAIN = re.compile(r"\bretries:\s*[1-9]|\bretry:\s*[1-9]|--retries[ =][1-9]|\.retry\(")
# Said twice of a fault that was real. It isn't a cause.
NO_CAUSE = re.compile(r"\b(busy|load(ed)?|slow|flak\w*|tim(ed|ing|eout)|random\w*|chance)\b", re.I)
HERE = STATE = Path()
NAME = SCREENS = ""
PARTS, FIRST, SITES, PORTS = {}, {}, {}, []


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=HERE, check=True, capture_output=True, text=True).stdout


def now() -> str:
    return f"{datetime.datetime.now(datetime.UTC):%Y-%m-%dT%H:%M:%SZ}"


def note(kind: str, **more) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "events.jsonl").open("a") as f:
        f.write(json.dumps({"at": now(), "kind": kind, "session": os.environ.get("CLAUDE_CODE_SESSION_ID"), **more}, ensure_ascii=False) + "\n")


def events() -> list[dict]:
    return releases.rows(STATE / "events.jsonl")


def content() -> str:
    """This folder's content as it is now, committed or not. The same as version() when all of it is committed."""
    index = Path(HERE, git("rev-parse", "--git-path", "index").strip())
    with tempfile.TemporaryDirectory() as t:
        shutil.copy(index, f"{t}/index")
        env = os.environ | {"GIT_INDEX_FILE": f"{t}/index"}
        run = lambda *a: subprocess.run(["git", *a], cwd=HERE, env=env, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
        run("add", "-A", ".")
        return run("rev-parse", f'{run("write-tree")}:{git("rev-parse", "--show-prefix").strip().rstrip("/")}')


def version() -> tuple[str, str]:
    """The content of this folder as committed, and what in it isn't."""
    return git("rev-parse", "HEAD:./").strip(), git("status", "--porcelain", "--", ".").strip()


def free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


# --- lists ---------------------------------------------------------------------------------------------------------


def files() -> list[str]:
    return [f for f in git("ls-files", "--cached", "--others", "--exclude-standard").splitlines() if (HERE / f).exists()]


def titles(text: str) -> list[str]:
    """Titles of browser tests, as written in the file."""
    return [m[2] for m in re.finditer(r"""^\s*test\((["'`])(.+?)\1,""", text, re.M)]


def names_a_test(proof: str) -> str | None:
    """`file::name of the test`: what is wrong with it, or None."""
    file, _, name = proof.partition("::")
    if not name:
        return "is not file::name"
    if not TEST_FILES.search(file) or not (HERE / file).is_file():
        return "is in no test file here"
    text = (HERE / file).read_text()
    if file.endswith(".py"):
        ok = re.search(rf"^\s*def {re.escape(name)}\(", text, re.M)
    elif file.endswith(".go"):
        ok = re.search(rf"^func {re.escape(name)}\(", text, re.M)
    elif file.endswith(".sh"):
        ok = f"# {name}\n" in text
    else:
        ok = re.search(rf"""\b(test|it)\((["'`]){re.escape(name)}\2""", text)
    return None if ok else "is not there"


def lists() -> list[str]:
    bad = []
    features = json.loads((HERE / "devkit/features.json").read_text())["features"]
    mistakes = json.loads((HERE / "devkit/mistakes.json").read_text())["mistakes"]
    here = files()
    for kind, rows, needs in (("feature", features, ("name", "reach", "tests")), ("mistake", mistakes, ("what", "date", "foundBy", "guard", "tests"))):
        seen = set()
        for row in rows:
            who = f'{kind} "{row.get("name") or row.get("what")}"'
            bad += [f"{who}: {n} is empty" for n in needs if not row.get(n)]
            bad += [f"{who}: {t} {why}" for t in row.get("tests") or [] if (why := names_a_test(t))]
            if who in seen:
                bad.append(f"{who} is there twice")
            seen.add(who)
    for m in mistakes:
        if m.get("foundBy") not in ("owner", "reviewer", "builder", "live"):
            bad.append(f'mistake "{m.get("what")}": foundBy is owner, reviewer, builder or live')
        if m.get("guard") not in ("design", "rule", "test", "score"):
            bad.append(f'mistake "{m.get("what")}": guard is design, rule, test or score')
    for f in here:
        # Until the page has drawn itself, nothing listens to the keyboard; that shows only on a busy computer.
        if f.endswith(".spec.ts") and re.search(r"\.(goto|reload)\([^\n]*\n\s*await page\.keyboard\.", (HERE / f).read_text()):
            bad.append(f"{f} presses a key straight after opening a page; wait for something on it first")
    old = json.loads((HERE / "devkit/features.json").read_text()).get("before", 0)  # so many are from before the next two rules
    for f in features[old:]:
        who, design, long = f'feature "{f.get("name")}"', f.get("design"), f.get("long") or ""
        if design != "as before" and not (isinstance(design, dict) and design.get("shown") and design.get("said")):
            bad.append(f'{who}: design is "as before", or for a new screen or layout {{"shown": the day the owner saw it, "said": their words}}')
        if not long.startswith("short: ") and (why := names_a_test(long)):
            bad.append(f'{who}: long, the test that uses it as long as the owner would, at phone size, {why}; or "short: " and why it has no length')
    for f in here:
        if (f.endswith((".spec.ts", ".spec.tsx", "package.json")) or re.search(r"(^|/)[^/]*(playwright|vite|vitest)[^/]*\.config\.[a-z]+$", f)) and AGAIN.search((HERE / f).read_text()):
            bad.append(f"{f} tries a failed test again; find out why it fails")
    bad += [f"./dev: {n} tries a failed test again" for n, (_, command, *_) in PARTS.items() if AGAIN.search(command)]
    claimed = {t for f in features for t in f.get("tests") or []}
    for f in here:
        if f.startswith("web/e2e/") and f.endswith(".spec.ts"):
            bad += [f"{f}::{t} belongs to no feature" for t in titles((HERE / f).read_text()) if f"{f}::{t}" not in claimed]
        if TEST_FILES.search(f) and not any(fnmatch.fnmatchcase(f, p) for *_, runs in PARTS.values() for p in runs.split()):
            bad.append(f"{f} is run by no part of ./dev")
    return bad


# --- by chance ------------------------------------------------------------------------------------------------------


def chance(tree: str, part: str) -> str | None:
    """When this part failed on this very content, and nobody has said why."""
    at = None
    for e in events():
        if e["kind"] == "check" and e["tree"] == tree and part in e["failed"]:
            at = e["at"]
        elif e["kind"] == "cause" and e["part"] == part:
            at = None
    return at


def cause(part: str, why: str) -> int:
    if part not in PARTS:
        print(f"no such part: {part}", file=sys.stderr)
    elif not any(e["kind"] == "check" and part in e["failed"] for e in events()):
        print(f"{part} hasn't failed", file=sys.stderr)
    elif len(why.split()) < 5 or NO_CAUSE.search(why):
        print("that isn't a cause. Say what happened and what shows it; a busy computer was blamed twice, and both times the fault was real", file=sys.stderr)
    else:
        note("cause", part=part, cause=why)
        print(f"noted, and it will be in the release's line. {part} has to pass again")
        return 0
    return 1


# --- check ---------------------------------------------------------------------------------------------------------


def run(name: str, logs: Path) -> tuple[str, bool, float, Path]:
    folder, command, *_ = (PARTS | FIRST)[name]
    log, began = logs / f"{name}.log", time.monotonic()
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")} | {"DEV_HERE": str(HERE), "DEV_GO": str(STATE / "go-cache"), "OWN_NET": f"{sys.executable} {HERE}/devkit/own_net.py"}
    with log.open("w") as out:
        try:
            code = subprocess.run(["bash", "-c", command], cwd=HERE / folder, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, timeout=1200).returncode
        except (OSError, subprocess.TimeoutExpired) as e:
            print(e, file=out)
            code = 1
    return name, code == 0, time.monotonic() - began, log


def check(names: list[str]) -> int:
    if unknown := [n for n in names if n not in PARTS]:
        print(f"no such part: {', '.join(unknown)}; there are {', '.join(PARTS)}", file=sys.stderr)
        return 2
    chosen, before, tree = names or list(PARTS), version(), content()
    STATE.mkdir(parents=True, exist_ok=True)
    logs = STATE / "logs" / f"{datetime.datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}"
    logs.mkdir(parents=True)
    # The made-up sites have fixed addresses, so two checks on this machine take turns.
    turn = (Path.home() / f".local/state/dev/{NAME}-ports.lock").open("w")
    if any("playwright" in PARTS[n][1] for n in chosen):
        try:
            fcntl.flock(turn, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another check of this site is running; waiting for it", flush=True)
            fcntl.flock(turn, fcntl.LOCK_EX)
        if taken := [str(p) for p in PORTS if not free(p)]:
            print(f"port {' and '.join(taken)} is taken: ./dev stop, or a test run elsewhere", file=sys.stderr)
            return 1
    began, results, ran, lucky = time.monotonic(), {}, set(), set()

    def say(r):
        name, ok, took, log = r
        if name in PARTS:
            ran.add(name)
            if ok and (re.search(r"^\s+\d+ flaky", log.read_text(errors="replace"), re.M) or chance(tree, name)):
                ok = False
                lucky.add(name)
        results[name] = ok
        print(f"{'ok  ' if ok else 'FAIL'} {name:<11} {took:4.0f} s", flush=True)
        if name in lucky:
            print(f"     it passed now, but failed on the same content before ({chance(tree, name) or 'in this run'}), so it fails by chance. Find the cause and fix it.\n     When it was nothing in this folder: ./dev cause {name} \"what happened, and what shows it\"")
        elif not ok:
            print("     " + "\n     ".join(log.read_text(errors="replace").splitlines()[-25:]) + f"\n     all of it: {log}", flush=True)

    needed = {n for p in chosen for n in PARTS[p][2]}
    needed |= {n for p in needed for n in FIRST[p][2]}
    waiting, running = [n for n in FIRST if n in needed] + chosen, {}
    with cf.ThreadPoolExecutor(AT_ONCE) as pool:
        while waiting or running:
            for n in list(waiting):
                wants = (PARTS | FIRST)[n][2]
                if any(results.get(w) is False for w in wants):
                    waiting.remove(n)
                    results[n] = False
                    print(f"FAIL {n:<11} not run: {', '.join(wants)} failed", flush=True)
                elif len(running) < AT_ONCE and all(results.get(w) for w in wants):
                    waiting.remove(n)
                    running[pool.submit(run, n, logs)] = n
            for f in cf.wait(running, return_when=cf.FIRST_COMPLETED).done if running else []:
                running.pop(f)
                say(f.result())
    failed = [n for n, ok in results.items() if not ok]
    if content() != tree:
        print("files were changed during the check, so it says nothing about what is there now", file=sys.stderr)
        return 1
    # A part that passed by luck isn't noted as failed: what failed before it is, and ./dev cause looks for that.
    note("check", tree=tree, whole=not names, ran=sorted(ran), failed=sorted((set(failed) & ran) - lucky), chance=sorted(lucky), seconds=round(time.monotonic() - began))
    print(f"{f'{len(failed)} failed: ' + ', '.join(failed) if failed else 'all passed'}, {time.monotonic() - began:.0f} s")
    if failed:
        return 1
    if names:
        print("not remembered: only some parts ran")
    elif before[1] or version() != before:
        print("not remembered: there are changes that aren't committed; commit, then check again before a deploy")
    else:
        (STATE / "passed").mkdir(exist_ok=True)
        (STATE / "passed" / before[0]).write_text(f"{now()} {git('rev-parse', 'HEAD')}")
        print("remembered: this version may be deployed")
    return 0


def passed() -> int:
    tree, changes = version()
    if not changes and (STATE / "passed" / tree).exists():
        return 0
    why = "it has changes that aren't committed" if changes else "it hasn't passed ./dev check"
    if os.environ.get("DEPLOY_ANYWAY") == "1":
        # Only the owner, at a terminal. This stops accidents, not somebody determined to get round it.
        if os.environ.get("CLAUDECODE") or not sys.stdin.isatty():
            print("DEPLOY_ANYWAY is for the owner, typed in their own terminal", file=sys.stderr)
            return 1
        if input(f"This version isn't checked: {why}. Type deploy to go on: ").strip() == "deploy":
            STATE.mkdir(parents=True, exist_ok=True)
            with (STATE / "unchecked.log").open("a") as f:
                f.write(f"{now()} {tree} {why}\n")
            return 0
        return 1
    print(f"this version may not be deployed: {why}. Run ./dev check", file=sys.stderr)
    return 1


# --- start, look, stop ---------------------------------------------------------------------------------------------


def start(which: list[str], copies: int = 1) -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    for name in ("packages", "build"):
        _, ok, _, log = run(name, STATE)
        if not ok:
            print(log.read_text()[-2000:], file=sys.stderr)
            return 1
    began = []
    for w, n in ((w, n) for w in which for n in range(copies)):
        port, variable, serve, _ = SITES[w]
        port += n
        if not free(port):
            print(f"{w}: port {port} is taken already", file=sys.stderr)
            return 1
        log = STATE / f"{port}.log"
        p = subprocess.Popen(["node", serve], cwd=HERE / "web", stdin=subprocess.DEVNULL, stdout=log.open("w"), stderr=subprocess.STDOUT, start_new_session=True, env=os.environ | {variable: str(port)})
        (STATE / f"{port}.pid").write_text(str(p.pid))
        began.append((w, port, p, log))
    for w, port, p, log in began:
        for _ in range(240):
            if p.poll() is not None or not free(port):
                break
            time.sleep(0.5)
        if p.poll() is not None or free(port):
            print(f"{w} didn't start: {log}", file=sys.stderr)
            return 1
        print(f"{w}: http://127.0.0.1:{port}/")
    return 0


def stop() -> int:
    asked = []
    for port in PORTS:
        f = STATE / f"{port}.pid"
        try:
            pid = int(f.read_text())
            # Only what start began: a number may belong to another program by now.
            if b"serve.mjs" in Path(f"/proc/{pid}/cmdline").read_bytes():
                os.kill(pid, signal.SIGTERM)
                asked.append(port)
        except (OSError, ValueError):
            pass
        f.unlink(missing_ok=True)
    for _ in range(40):
        if all(map(free, asked)):
            return 0
        time.sleep(0.5)
    print("still running after 20 s", file=sys.stderr)
    return 1


def look(folder: str, which: list[str], screens: list[str]) -> int:
    out = Path(folder).resolve()
    if taken := [str(p) for p in PORTS if not free(p)]:
        print(f"port {' and '.join(taken)} is taken: ./dev stop, or a test run elsewhere", file=sys.stderr)
        return 1
    try:
        if start(which, 2):
            return 1
        shots = [
            subprocess.Popen(["node", script, str(out / w), *screens], cwd=HERE / "web", env=os.environ | {"SCHEME": colour, variable: str(port + n)})
            for w, (port, variable, _, script) in SITES.items()
            if w in which
            for n, colour in enumerate(("light", "dark"))
        ]
        if any([s.wait() for s in shots]):
            return 1
    finally:
        stop()
    pictures = sorted(map(str, out.rglob("*.png")))
    note("look", sites=which, pictures=pictures)
    print(f"{len(pictures)} pictures in {out}. Look at them.")
    return 0


# --- releases -------------------------------------------------------------------------------------------------------


def released() -> int:
    book = STATE / "releases.jsonl"
    before = (releases.rows(book) or [None])[-1]
    path = "devkit/mistakes.json"
    there = lambda *a: subprocess.run(["git", *a], cwd=HERE, capture_output=True, text=True)  # noqa: E731
    was = there("show", f'{before["commit"]}:./{path}') if before else None
    known = json.loads(was.stdout)["mistakes"] if was and was.returncode == 0 else []
    changed = there("diff", "--name-only", before["commit"], "HEAD", "--", SCREENS).stdout.split() if before and SCREENS else []
    row = releases.line(
        events(), before, {"at": now(), "commit": git("rev-parse", "HEAD").strip()}, json.loads((HERE / path).read_text())["mistakes"], known,
        len([f for f in changed if ".test." not in f]), Path(os.environ.get("DEV_SESSIONS", releases.SESSIONS)),
    )
    STATE.mkdir(parents=True, exist_ok=True)
    with book.open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(releases.say(row))
    if row["screensChanged"] and not row["picturesOpened"]:
        print("screens were changed, and nobody opened a picture of them")
    return 0


def main(args: list[str], *, here: Path, name: str, parts: dict, first: dict, sites: dict, ports: list[int], screens: str = "") -> int:
    """parts: name: (folder, command, what it needs first, the test files it runs). first: name: (folder, command, what it needs).
    sites: name: (port, the variable that holds it, what serves it, what takes its pictures). screens: the folder a screen is made from."""
    global HERE, NAME, STATE, PARTS, FIRST, SITES, PORTS, SCREENS
    HERE, NAME, PARTS, FIRST, SITES, PORTS, SCREENS = here, name, parts, first, sites, ports, screens
    STATE = Path(os.environ.get("DEV_STATE", Path.home() / ".local/state/dev" / name))
    match args:
        case ["check", *names]:
            return check(names)
        case ["lists"]:
            bad = lists()
            print("\n".join(bad) or "ok: every feature and mistake has its tests, and every test is run")
            return bool(bad)
        case ["parts"]:
            print("\n".join(PARTS))
            return 0
        case ["passed"]:
            return passed()
        case ["cause", part, why]:
            return cause(part, why)
        case ["released"]:
            return released()
        case ["releases"]:
            print("\n".join(releases.say(r) for r in releases.rows(STATE / "releases.jsonl") if "tokens" in r) or "none yet")
            return 0
        case ["start"]:
            return start(list(SITES))
        case ["start", w] if w in SITES:
            return start([w])
        case ["look", folder]:
            return look(folder, list(SITES), [])
        case ["look", folder, site, *screens_] if site in SITES:
            return look(folder, [site], screens_)
        case ["stop"]:
            return stop()
    print(__doc__, file=sys.stderr)
    return 2
