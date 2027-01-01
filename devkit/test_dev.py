"""./dev in a small made-up site: does it notice what it is there for?"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import releases

KIT = Path(__file__).resolve().parent
DEV = '''#!/usr/bin/env python3
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE / "devkit"))
import kit
PARTS = {
    "lists": (".", "./dev lists", [], ""),
    "web": ("web", "sh a.test.sh", ["build"], "web/a.test.sh web/e2e/*.spec.ts"),
}
sys.exit(kit.main(sys.argv[1:], here=HERE, name="small", parts=PARTS, first={"build": ("web", "test ! -e broken", [])}, sites={}, ports=[], screens="web"))
'''


class Dev(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.state, self.site = Path(t.name, "state"), Path(t.name, "repo/site")
        (self.site / "devkit").mkdir(parents=True)
        (self.site / "web/e2e").mkdir(parents=True)
        self.write("dev", DEV)
        (self.site / "dev").chmod(0o755)
        for f in ("kit.py", "releases.py"):
            shutil.copy(KIT / f, self.site / "devkit")
        self.write("web/a.test.sh", "# works\nexit 0\n")
        self.write("web/e2e/a.spec.ts", 'test("opens", async () => {});\n')
        self.lists()
        self.sh("git", "init", "-q", at=self.site.parent)
        self.commit()

    def write(self, name, text):
        (self.site / name).parent.mkdir(parents=True, exist_ok=True)
        (self.site / name).write_text(text)

    def lists(self, tests=("web/e2e/a.spec.ts::opens", "web/a.test.sh::works"), **mistake):
        m = {"what": "w", "date": "2026-12-31", "foundBy": "owner", "guard": "test", "tests": ["web/a.test.sh::works"]} | mistake
        self.write("devkit/features.json", json.dumps({"before": 1, "features": [{"name": "n", "reach": "#n", "tests": list(tests)}]}))
        self.write("devkit/mistakes.json", json.dumps({"mistakes": [m]}))

    def sh(self, *args, at=None, **env):
        e = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "DEPLOY_ANYWAY")}
        r = subprocess.run(args, cwd=at or self.site, env=e | {"DEV_STATE": str(self.state)} | env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def commit(self):
        self.sh("git", "add", "-A")
        code, said = self.sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
        self.assertEqual(code, 0, said)

    def refused(self, *args, says, **env):
        code, said = self.sh("./dev", *args, **env)
        self.assertNotEqual(code, 0, said)
        self.assertIn(says, said)

    def test_only_a_version_that_passed_may_be_deployed(self):
        self.refused("passed", says="hasn't passed")
        self.assertEqual(self.sh("./dev", "check", "web")[0], 0)
        self.refused("passed", says="hasn't passed")  # a part isn't the whole
        code, said = self.sh("./dev", "check")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.sh("./dev", "passed"), (0, ""))
        self.write("web/x.txt", "x")
        self.refused("passed", says="aren't committed")
        self.assertEqual(self.sh("./dev", "check")[0], 0)
        self.commit()
        self.refused("passed", says="hasn't passed")  # checked before it was committed
        self.sh("git", "checkout", "-q", "HEAD~1")
        self.assertEqual(self.sh("./dev", "passed")[0], 0)  # the way back needs no new check

    def test_a_failure_is_not_remembered(self):
        self.write("web/a.test.sh", "# works\necho the reason; exit 1\n")
        self.commit()
        self.refused("check", says="the reason")
        self.refused("passed", says="hasn't passed")

    def test_what_a_part_needs_failed(self):
        self.write("web/broken", "")
        self.refused("check", says="FAIL web         not run: build failed")

    def test_an_agent_may_not_go_round_it(self):
        self.refused("passed", says="is for the owner", DEPLOY_ANYWAY="1", CLAUDECODE="1")
        self.refused("passed", says="is for the owner", DEPLOY_ANYWAY="1")  # no terminal

    def test_a_test_file_nobody_runs(self):
        self.write("bin/read-add.test.sh", "")
        self.refused("lists", says="bin/read-add.test.sh is run by no part")
        self.write("web/new_test.go", "")  # in a folder a part knows, but not a file it runs
        self.refused("lists", says="web/new_test.go is run by no part")

    def test_a_feature_or_mistake_without_its_test(self):
        self.lists(tests=["web/e2e/a.spec.ts::open"])
        self.refused("lists", says="::open is not there")
        self.lists(tests=[])
        self.refused("lists", says="tests is empty")
        self.lists(tests=["web/a.test.sh::works"])
        self.refused("lists", says="opens belongs to no feature")
        self.lists(guard="care")
        self.refused("lists", says="guard is design")
        self.lists(foundBy="")
        self.refused("lists", says="foundBy")

    def test_a_key_pressed_before_the_page_is_ready(self):
        self.write("web/e2e/a.spec.ts", 'test("opens", async () => {\n  await page.goto("/");\n  await page.keyboard.press("k");\n});\n')
        self.refused("lists", says="presses a key straight after")

    def test_a_part_that_fails_by_chance_is_a_failure_until_its_cause_is_found(self):
        flag = self.state.parent / "flag"  # outside the site: its content stays the same
        self.write("web/a.test.sh", f"# works\ntest -e {flag}\n")
        self.commit()
        self.refused("check", says="1 failed: web")
        flag.touch()
        self.refused("check", says="it fails by chance")
        self.refused("check", says="it fails by chance")  # however often
        self.refused("passed", says="hasn't passed")
        self.refused("cause", "web", "the computer was busy with other work", says="isn't a cause")
        self.refused("cause", "web", "flag missing", says="isn't a cause")
        self.assertEqual(self.sh("./dev", "cause", "web", "the flag file of this test was not there yet")[0], 0)
        code, said = self.sh("./dev", "check")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.sh("./dev", "passed")[0], 0)

    def test_a_fix_needs_no_cause_told(self):
        self.write("web/a.test.sh", "# works\nexit 1\n")
        self.refused("check", says="1 failed: web")  # not even committed
        self.write("web/a.test.sh", "# works\nexit 0\n")
        self.assertEqual(self.sh("./dev", "check")[0], 0)

    def test_what_passed_only_the_second_time_fails(self):
        self.write("web/a.test.sh", "# works\necho '  1 flaky'\n")
        self.refused("check", says="it fails by chance")

    def test_nothing_is_tried_twice(self):
        for name, text in (("web/playwright.config.ts", "export default { retries: 1 }"), ("web/vitest.config.ts", "test: { retry: 2 }"), ("web/package.json", '{"scripts": {"e2e": "playwright test --retries=2"}}')):
            self.write(name, text)
            self.refused("lists", says=f"{name} tries a failed test again")
            (self.site / name).unlink()

    def test_a_new_feature_was_shown_first_and_is_used_at_length(self):
        def feature(**more):
            f = {"name": "n", "reach": "#n", "tests": ["web/e2e/a.spec.ts::opens"]} | more
            self.write("devkit/features.json", json.dumps({"before": 0, "features": [f]}))

        feature(long="short: one press")
        self.refused("lists", says="the day the owner saw it")
        feature(design={"shown": "2027-01-02"}, long="short: one press")
        self.refused("lists", says="the day the owner saw it")
        feature(design="as before")
        self.refused("lists", says="as long as the owner would")
        feature(design="as before", long="web/e2e/a.spec.ts::closes")
        self.refused("lists", says="is not there")
        feature(design={"shown": "2027-01-02", "said": "yes, like that"}, long="web/e2e/a.spec.ts::opens")
        self.assertEqual(self.sh("./dev", "lists")[0], 0)

    def test_files_changed_during_a_check(self):
        self.write("web/a.test.sh", "# works\ndate +%N > made.txt\n")
        self.refused("check", says="files were changed during the check")

    def test_a_release_is_counted(self):
        sessions = self.state.parent / "sessions/some-project"
        env = {"DEV_SESSIONS": str(sessions.parent), "CLAUDE_CODE_SESSION_ID": "s1"}

        def answer(path, **message):
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as f:
                f.write(json.dumps({"timestamp": "2999-01-01T00:00:00Z", "message": message}) + "\n")

        self.assertEqual(self.sh("./dev", "released", **env)[0], 0)
        time.sleep(1.1)  # times are in whole seconds
        flag = self.state.parent / "flag"
        self.write("web/a.test.sh", f"# works\ntest -e {flag}\n")
        self.commit()
        self.assertNotEqual(self.sh("./dev", "check", **env)[0], 0)
        flag.touch()
        self.assertNotEqual(self.sh("./dev", "check", **env)[0], 0)
        self.sh("./dev", "cause", "web", "the flag file of this test was not there yet", **env)
        self.assertEqual(self.sh("./dev", "check", **env)[0], 0)
        self.lists(what="another one")
        self.write("web/page.ts", "")
        self.commit()
        usage = {"input_tokens": 10, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000, "output_tokens": 20}
        answer(sessions / "s1.jsonl", id="a", usage=usage | {"output_tokens": 1})
        answer(sessions / "s1.jsonl", id="a", usage=usage)  # the same answer, whole
        answer(sessions / "s1/subagents/b.jsonl", id="b", usage=usage)
        answer(sessions / "s2.jsonl", id="c", usage=usage)  # never used ./dev
        code, said = self.sh("./dev", "released", **env)
        self.assertEqual(code, 0, said)
        r = json.loads((self.state / "releases.jsonl").read_text().splitlines()[-1])
        self.assertEqual([r["ownerFound"], r["checks"], r["checksFailed"], r["reruns"], r["byChance"]], [["another one"], 3, 2, 4, ["web"]])
        self.assertEqual([r["tokens"], r["sessions"], r["causes"]], [620, 1, ["web: the flag file of this test was not there yet"]])
        self.assertIn("nobody opened a picture", said)

    def test_pictures_that_were_opened(self):
        root = self.state.parent / "sessions"
        (root / "p").mkdir(parents=True)
        read = lambda f: {"type": "tool_use", "name": "Read", "input": {"file_path": f}}  # noqa: E731
        (root / "p/s1.jsonl").write_text(json.dumps({"timestamp": "2027-01-02T00:00:00Z", "message": {"id": "a", "content": [read("/l/a.png"), read("/l/a.png"), read("/else.md")]}}) + "\n")
        look = {"at": "2027-01-02T00:00:00Z", "kind": "look", "session": "s1", "pictures": ["/l/a.png", "/l/b.png"]}
        r = releases.line([look], None, {"at": "x", "commit": "y"}, [], [], 0, root)
        self.assertEqual([r["picturesTaken"], r["picturesOpened"]], [2, 1])

    def test_a_network_of_its_own(self):
        serve = "import http.server as h\nclass H(h.BaseHTTPRequestHandler):\n def do_GET(s): s.send_response(200); s.end_headers(); s.wfile.write(b'from outside')\n def log_message(*a): pass\ns=h.HTTPServer(('127.0.0.1',0),H); print(s.server_port,flush=True); s.serve_forever()"
        p = subprocess.Popen([sys.executable, "-c", serve], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.terminate(), p.wait(), p.stdout.close()))
        port = p.stdout.readline().strip()
        get = f"import urllib.request as u; print(u.urlopen('http://127.0.0.1:{port}', timeout=5).read().decode(), len(__import__('os').listdir('/sys/class/net')) and __import__('socket').if_nameindex())"
        net = [sys.executable, str(KIT / "own_net.py")]
        code, said = self.sh(*net, port, "--", sys.executable, "-c", get)
        self.assertEqual((code, said.strip()), (0, "from outside [(1, 'lo')]"))
        self.assertNotEqual(self.sh(*net, "--", sys.executable, "-c", get)[0], 0)  # a port nobody named stays shut
        self.assertEqual(self.sh(*net, "--", "sh", "-c", "exit 7")[0], 7)

    def test_unknown_names(self):
        self.refused("check", "nothing", says="no such part")


if __name__ == "__main__":
    unittest.main()
