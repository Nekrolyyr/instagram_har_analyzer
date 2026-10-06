import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import small_dataset

from har_analyzer.analysis import store
from har_analyzer.analysis.comments import prompts, runner
from har_analyzer.config import Paths


class FakeLlama:
    """llama-server stand-in: answers by keyword in the prompt and records every prompt."""

    def __init__(self, answers):
        self.answers, self.prompts, self.healthy = answers, [], True
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200 if fake.healthy else 503, {"status": "ok" if fake.healthy else "loading model"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.prompts.append(body)
                answer = next((a for key, a in fake.answers.items() if key in body["prompt"]), "0")
                self._send(200, {"content": answer})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()


@pytest.fixture
def llama():
    fake = FakeLlama({"how does the comment feel": "4", "relevant is the comment": "-2",
                      "relevant is the reply": "maybe"})
    yield fake
    fake.close()


@pytest.fixture
def data(tmp_path, llama):
    paths = small_dataset(
        Paths(root=tmp_path),
        users=[("O", "gsf_official", 100), ("U", "user_u", None)],
        media=[("P1", "code1", "O", 'Line one\nwith "quotes" ' + "x" * 50)],
        comments=[("c1", "P1", "U", None, "Great mission"),
                  ("c2", "P1", "U", "c1", "I agree"),
                  ("c3", "P1", "U", None, "🙏🇵🇸 @someone"),
                  ("c4", "P1", "U", "missing", "reply to a lost comment")])
    (tmp_path / "analysis.toml").write_text(f'[llm]\nurl = "{llama.url}"\nparallel = 2\nmax_caption_chars = 30\n',
                                            encoding="utf-8")
    return paths


def scores(paths):
    with store.opened(paths) as conn:
        return {(r["comment_pk"], r["dimension"]): (r["score"], r["status"])
                for r in conn.execute("SELECT * FROM comment_ratings")}


def test_prompt_helpers():
    assert prompts.clean('a\n "b"  c', 100) == "a 'b' c"
    assert prompts.clean("abcdef", 4) == "abc…"
    assert not prompts.has_letters("🙏🇵🇸 @someone") and prompts.has_letters("مرحبا")
    assert [prompts.parse_score(s) for s in ("4", " -5", "+3 points", "7", "five", "")] == [4, -5, 3, None, None, None]
    llm = {"model_label": "m", "temperature": 0}
    assert prompts.prompt_hash("sentiment", "T", "S", llm) != prompts.prompt_hash("sentiment", "T2", "S", llm)
    assert prompts.prompt_hash("sentiment", "T", "S", llm) != prompts.prompt_hash("sentiment", "T", "S2", llm)
    with pytest.raises(SystemExit):
        prompts.check_template("sentiment", "{comment} {typo}")
    prompts.check_template("sentiment", "{{literal}} {comment}")


def test_rates_all_dimensions_and_skips(data, llama):
    result = runner.run(data)
    got = scores(data)
    assert got[("c1", "sentiment")] == (4, "ok") and got[("c1", "relevance")] == (-2, "ok")
    assert ("c1", "relevance_parent") not in got                       # top-level comment
    assert got[("c2", "relevance_parent")] == (None, "error")         # "maybe" is not a number
    assert got[("c3", "sentiment")] == (None, "skipped")              # emoji / mention only
    assert got[("c4", "relevance_parent")] == (None, "skipped")       # parent not captured
    assert got[("c4", "sentiment")] == (4, "ok")
    assert result["ok"] == 6 and result["error"] == 1 and result["skipped"] == 3
    reply_prompt = next(p["prompt"] for p in llama.prompts if "relevant is the reply" in p["prompt"])
    assert 'Comment: "Great mission"' in reply_prompt and 'Reply: "I agree"' in reply_prompt
    caption_prompt = llama.prompts[0]["prompt"]
    assert "Line one with 'quotes'" in caption_prompt and "…" in caption_prompt
    assert llama.prompts[0]["grammar"] and llama.prompts[0]["cache_prompt"] is True


def test_resume_and_prompt_change(data, llama):
    runner.run(data)
    sent = len(llama.prompts)
    runner.run(data)
    assert len(llama.prompts) == sent                                  # nothing missing
    runner.run(data, retry_errors=True)
    assert len(llama.prompts) == sent + 1                              # only the failed reply rating
    toml = data.root / "analysis.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + '[comments.prompts.relevance]\n'
                    'template = "Post: {caption} Comment: {comment} relevant is the comment? Number:"\n',
                    encoding="utf-8")
    before = len(llama.prompts)
    runner.run(data)
    new = llama.prompts[before:]
    assert len(new) == 3 and all("Number:" in p["prompt"] for p in new)   # c1, c2, c4 relevance
    with store.opened(data) as conn:
        view = {r["comment_pk"]: dict(r) for r in conn.execute("SELECT * FROM v_comment_scores")}
    assert view["c1"]["sentiment"] == 4 and view["c1"]["relevance"] == -2


def test_limit_media_filter_and_dry_run(data, llama, capsys):
    runner.run(data, media=["code1"], limit=1)
    assert {k[0] for k in scores(data)} == {"c1"}
    runner.run(data, dry=True)
    out = capsys.readouterr().out
    assert "--- sentiment | comment c1" in out


def test_server_down_stops_with_message(data, llama):
    llama.healthy = False
    with pytest.raises(SystemExit, match="not ready"):
        runner.run(data)
