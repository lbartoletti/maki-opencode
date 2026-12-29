"""Tests for proxy/opencode_proxy.py. Run: python3 -m unittest discover -s tests"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "proxy"))
os.environ["MAKI_OPENCODE_BIN"] = os.path.join(HERE, "fake_opencode.py")
os.environ["MAKI_OPENCODE_MODELS_DEV_URL"] = os.path.join(HERE, "models_dev.json")

import opencode_proxy as proxy  # noqa: E402

PLAN_ON = "<context-update><system-reminder># Plan Mode\n\nCRITICAL: Plan mode ACTIVE. ...</system-reminder></context-update>"
SYSTEM = (
    "You are Maki.\n\nProject instructions (/p/AGENTS.md):\nproject rule\n\n"
    "Global instructions (/g/AGENTS.md):\nglobal rule\n\nMemory tags (memory `read` by `tags`): x"
)
PLAN_OFF = "<context-update>Plan mode ended. You may edit files again.</context-update>"


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


class Helpers(unittest.TestCase):
    def test_plan_reminder_holds_until_maki_ends_it(self):
        sysmsg = {"role": "system", "content": "You are Maki"}
        self.assertFalse(proxy.wants_plan([sysmsg, user("go")]))
        on = [sysmsg, user(PLAN_ON), user("a"), assistant("x"), user("b")]
        self.assertTrue(proxy.wants_plan(on))
        self.assertFalse(proxy.wants_plan(on + [assistant("y"), user(PLAN_OFF), user("c")]))

    def test_maki_reminders_are_not_sent_to_opencode(self):
        turns = proxy.conversation([user(PLAN_ON), user("<system-reminder>r</system-reminder>do it")])
        self.assertEqual(turns, [("user", "do it")])

    def test_new_text_is_everything_after_the_last_assistant_turn(self):
        msgs = [
            user("a"),
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "bash"}}]},
            {"role": "tool", "content": "out"},
            assistant("done"),
            user("b"),
            user([{"type": "text", "text": "c"}]),
        ]
        history, new = proxy.split_new(proxy.conversation(msgs))
        self.assertEqual(history[-1], ("assistant", "done"))
        self.assertEqual(history[1], ("assistant", "[called tools: bash]"))
        self.assertEqual(new, "b\n\nc")

    def test_images_are_replaced_by_a_marker(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
        turns = proxy.conversation([user([{"type": "text", "text": "see"}, image])])
        self.assertEqual(turns, [("user", "see\n[image omitted]")])

    def test_limits_are_keyed_by_provider_and_skip_unusable_rows(self):
        data = {
            "opencode": {"models": {"a": {"limit": {"context": 10}}, "b": {"limit": {}}, "c": {}}},
            "other": {"models": {"a": {"limit": {"context": 9}}, "d": {"limit": {"context": 0}}}},
        }
        self.assertEqual(proxy.parse_limits(data), {"opencode/a": 10, "other/a": 9})

    def test_limits_refuse_another_catalog_shape(self):
        for data in ([], {"opencode": {}}, {"opencode": {"models": {"a": None}}}):
            with self.assertRaises(ValueError):
                proxy.parse_limits(data)

    def test_failed_refresh_keeps_the_last_windows(self):
        self.addCleanup(proxy.limits_cache.update, at=0.0, windows={})
        proxy.limits_cache.update(at=0.0, windows={"opencode/a": 10})
        with mock.patch.dict(os.environ, MAKI_OPENCODE_MODELS_DEV_URL=os.path.join(HERE, "absent.json")):
            self.assertEqual(proxy.model_windows(), {"opencode/a": 10})

    def test_catalog_request_names_the_client(self):
        agents = []

        class Catalog(BaseHTTPRequestHandler):
            def do_GET(self):
                agents.append(self.headers["User-Agent"])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"opencode": {"models": {"a": {"limit": {"context": 10}}}}}')

            def log_message(self, fmt, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Catalog)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/" % server.server_address[1]
        with mock.patch.dict(os.environ, MAKI_OPENCODE_MODELS_DEV_URL=url):
            self.assertEqual(proxy.fetch_limits(), {"opencode/a": 10})
        self.assertEqual(agents, [proxy.USER_AGENT])

    def test_history_key_ignores_surrounding_whitespace_only(self):
        k = proxy.history_key
        self.assertEqual(k([("user", "a"), ("assistant", "x\n")]), k([("user", "a"), ("assistant", "x")]))
        self.assertNotEqual(k([("user", "a"), ("assistant", "x")]), k([("user", "a"), ("assistant", "y")]))


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "runs.jsonl")
        os.environ["FAKE_OPENCODE_LOG"] = self.log
        proxy.Handler.sessions = proxy.SessionMap(os.path.join(self.tmp.name, "map.json"))
        proxy.models_cache.update(at=0.0, ids=[])
        proxy.limits_cache.update(at=0.0, windows={})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), proxy.Handler)
        self.url = "http://127.0.0.1:%d/v1" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def post(self, body):
        req = urllib.request.Request(
            self.url + "/chat/completions", data=json.dumps(body).encode(), headers={"content-type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=30) as res:
            return res.status, res.read().decode()

    def runs(self):
        with open(self.log) as f:
            return [json.loads(line) for line in f]

    def test_models_drop_the_opencode_prefix(self):
        with urllib.request.urlopen(self.url + "/models", timeout=30) as res:
            ids = [m["id"] for m in json.load(res)["data"]]
        self.assertEqual(ids, ["alpha-free", "beta-free", "other/gamma"])

    def test_models_carry_the_catalog_context_window(self):
        with urllib.request.urlopen(self.url + "/models", timeout=30) as res:
            windows = {m["id"]: m.get("context_length") for m in json.load(res)["data"]}
        self.assertEqual(windows, {"alpha-free": 1048576, "beta-free": None, "other/gamma": 65536})

    def test_stream_carries_text_tools_and_usage(self):
        status, body = self.post({"model": "alpha-free", "stream": True, "messages": [user("hello")]})
        self.assertEqual(status, 200)
        chunks = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: {")]
        content = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"])
        reasoning = "".join(c["choices"][0]["delta"].get("reasoning_content", "") for c in chunks if c["choices"])
        self.assertEqual(content, "echo: hello")
        self.assertIn("[opencode shell] ls", reasoning)
        self.assertEqual(chunks[-1]["usage"], {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14})
        self.assertTrue(body.rstrip().endswith("data: [DONE]"))

    def test_second_turn_continues_the_session_with_only_the_new_text(self):
        cwd = os.path.realpath(self.tmp.name)
        _, body = self.post({"model": "alpha-free", "maki_cwd": cwd, "messages": [user("one")]})
        answer = json.loads(body)["choices"][0]["message"]["content"]
        self.post({"model": "alpha-free", "maki_cwd": cwd, "messages": [user("one"), assistant(answer), user("two")]})
        first, second = self.runs()
        self.assertNotIn("-s", first["argv"])
        self.assertEqual(second["argv"][second["argv"].index("-s") + 1], first["session"])
        self.assertEqual(second["argv"][-1], "two")
        self.assertEqual(second["cwd"], cwd)
        self.assertEqual(second["argv"][second["argv"].index("--agent") + 1], "build")

    def test_unknown_history_starts_a_session_with_the_transcript(self):
        self.post({"model": "alpha-free", "messages": [user("one"), assistant("from another model"), user("two")]})
        (run,) = self.runs()
        self.assertNotIn("-s", run["argv"])
        self.assertIn("from another model", run["argv"][-1])
        self.assertTrue(run["argv"][-1].endswith("two"))

    def test_plan_mode_selects_the_read_only_review_agent(self):
        self.post({"model": "alpha-free", "messages": [user(PLAN_ON), user("look")]})
        (run,) = self.runs()
        self.assertEqual(run["argv"][run["argv"].index("--agent") + 1], "review")
        self.assertTrue(os.path.isfile(os.path.join(run["config"], "agents", "review.md")))

    def test_maki_instructions_open_a_new_session_only(self):
        system = {"role": "system", "content": SYSTEM}
        _, body = self.post({"model": "alpha-free", "messages": [system, user("one")]})
        answer = json.loads(body)["choices"][0]["message"]["content"]
        self.post({"model": "alpha-free", "messages": [system, user("one"), assistant(answer), user("two")]})
        first, second = self.runs()
        self.assertIn("Project instructions (/p/AGENTS.md):\nproject rule", first["argv"][-1])
        self.assertIn("Global instructions (/g/AGENTS.md):\nglobal rule", first["argv"][-1])
        self.assertNotIn("Memory tags", first["argv"][-1])
        self.assertNotIn("You are Maki", first["argv"][-1])
        self.assertTrue(first["argv"][-1].endswith("one"))
        self.assertEqual(second["argv"][-1], "two")

    def test_opencode_error_becomes_an_http_error(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post({"model": "missing-free", "stream": True, "messages": [user("hi")]})
        self.assertEqual(caught.exception.code, 404)
        with caught.exception as err:
            self.assertIn("Model unavailable", err.read().decode())

    def test_free_limit_after_step_start_is_an_http_error_maki_does_not_retry(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post({"model": "limited-free", "stream": True, "messages": [user("hi")]})
        self.assertEqual(caught.exception.code, 400)
        with caught.exception as err:
            self.assertIn("provider.free-limit", err.read().decode())

    def test_error_after_the_answer_is_appended_to_it(self):
        _, body = self.post({"model": "late-error-free", "messages": [user("hi")]})
        content = json.loads(body)["choices"][0]["message"]["content"]
        self.assertTrue(content.startswith("echo: hi"))
        self.assertIn("[opencode error] provider.free-limit", content)

    def test_error_status_of_other_limits_is_429(self):
        self.assertEqual(proxy.error_status("RateLimitError"), 429)
        self.assertEqual(proxy.error_status("something.else"), 502)


class PortTakeover(unittest.TestCase):
    def test_waiting_proxy_serves_once_the_port_is_free(self):
        holder = socket.socket()
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        script = os.path.join(os.path.dirname(HERE), "proxy", "opencode_proxy.py")
        waiter = subprocess.Popen(
            [sys.executable, script, "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
        )
        try:
            self.assertIn("waiting to take it over", waiter.stderr.readline())
            self.assertIsNone(waiter.poll())
            holder.close()
            deadline = time.time() + 3 * proxy.BIND_RETRY_S + 5
            while True:
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/v1/models" % port, timeout=30) as res:
                        ids = [m["id"] for m in json.load(res)["data"]]
                    break
                except (urllib.error.URLError, ConnectionError):
                    if time.time() > deadline:
                        raise
                    time.sleep(0.2)
            self.assertEqual(ids, ["alpha-free", "beta-free", "other/gamma"])
        finally:
            holder.close()
            waiter.kill()
            waiter.wait()
            waiter.stderr.close()



if __name__ == "__main__":
    unittest.main()
