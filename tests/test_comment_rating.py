import json
import math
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
                if body.get("n_probs"):    # scoring = expected: a number answer gets 80 % ("5" 20 %), a word 99 %
                    p = 0.8 if prompts.parse_score(answer) is not None else 0.99
                    top = [{"token": " " + answer, "logprob": math.log(p)},
                           {"token": " 5", "logprob": math.log(1 - p)}]
                    self._send(200, {"content": " " + answer, "completion_probabilities": [{"top_logprobs": top}]})
                else:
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
    # A numeric sentiment prompt (the default one uses answer words, see test_label_scoring_default_prompt).
    (tmp_path / "analysis.toml").write_text(
        f'[llm]\nurl = "{llama.url}"\nparallel = 2\nmax_caption_chars = 30\n'
        '[comments.prompts.sentiment]\n'
        'template = """Post by @{poster}: "{caption}"\nComment: "{comment}"\n'
        'On a scale from -5 (very hostile) to +5 (very supportive), how does the comment feel about {subject}?\n'
        'Answer with one number."""\n',
        encoding="utf-8")
    return paths


def test_label_scoring_default_prompt(data, llama):
    llama.answers["attitude of this comment"] = "positive"   # fake: 80 % " positive", 20 % " 5"
    toml = data.root / "analysis.toml"
    toml.write_text(toml.read_text(encoding="utf-8").split("[comments.prompts.sentiment]")[0], encoding="utf-8")
    runner.run(data)
    got = scores(data)
    assert got[("c1", "sentiment")] == (5.0, "ok")            # only answer words count, " 5" is ignored
    sent = next(p for p in llama.prompts if "attitude of this comment" in p["prompt"])
    assert 'Global Sumud Flotilla: "Great mission"' in sent["prompt"] and "Line one" not in sent["prompt"]
    with store.opened(data) as conn:
        labels = conn.execute("SELECT settings FROM prompts WHERE dimension = 'sentiment'").fetchone()[0]
    assert '"positive": 5' in labels


def test_label_score_and_prompt_tables_replace_defaults(tmp_path):
    from har_analyzer.analysis import config

    assert prompts.label_score({" positive": 0.6, " negative": 0.2, " neutral": 0.2},
                               {"positive": 5, "negative": -5}) == (2.5, pytest.approx(0.8))
    assert prompts.label_score({" pos": 0.5, "Negative": 0.5}, {"positive": 5, "negative": -5}) == (0.0, 1.0)
    assert prompts.label_score({" The": 1.0}, {"positive": 5, "negative": -5}) == (None, 0.0)
    (tmp_path / "analysis.toml").write_text('[comments.prompts.sentiment]\ntemplate = "N: {comment}"\n',
                                            encoding="utf-8")
    spec = config.load(tmp_path)["comments"]["prompts"]["sentiment"]
    assert spec == {"template": "N: {comment}"}               # default labels are not merged in
    assert "labels" in config.DEFAULTS["comments"]["prompts"]["sentiment"]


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
    assert got[("c1", "sentiment")] == (4.2, "ok")                     # 0.8 * 4 + 0.2 * 5
    assert got[("c1", "relevance")] == (-0.6, "ok")                    # 0.8 * -2 + 0.2 * 5
    assert ("c1", "relevance_parent") not in got                       # top-level comment
    assert got[("c2", "relevance_parent")] == (None, "error")         # 80 % on "maybe": too little on numbers
    assert got[("c3", "sentiment")] == (None, "skipped")              # emoji / mention only
    assert got[("c4", "relevance_parent")] == (None, "skipped")       # parent not captured
    assert got[("c4", "sentiment")] == (4.2, "ok")
    assert result["ok"] == 6 and result["error"] == 1 and result["skipped"] == 3
    reply_prompt = next(p["prompt"] for p in llama.prompts if "relevant is the reply" in p["prompt"])
    assert 'Comment: "Great mission"' in reply_prompt and 'Reply: "I agree"' in reply_prompt
    caption_prompt = llama.prompts[0]["prompt"]
    assert "Line one with 'quotes'" in caption_prompt and "…" in caption_prompt
    assert llama.prompts[0]["n_probs"] == 40 and "grammar" not in llama.prompts[0]
    assert llama.prompts[0]["cache_prompt"] is True


def test_argmax_scoring_uses_grammar(data, llama):
    toml = data.root / "analysis.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("[llm]\n", '[llm]\nscoring = "argmax"\n'),
                    encoding="utf-8")
    runner.run(data)
    got = scores(data)
    assert got[("c1", "sentiment")] == (4, "ok") and got[("c2", "relevance_parent")] == (None, "error")
    assert llama.prompts[0]["grammar"].startswith("root ::=") and "n_probs" not in llama.prompts[0]


def test_expected_score():
    assert prompts.expected_score({" 5": 0.5, " -5": 0.25, " positive": 0.25}) == (pytest.approx(1.667, abs=1e-3), 0.75)
    assert prompts.expected_score({" yes": 1.0}) == (None, 0.0)
    assert prompts.expected_score({" 7": 0.5, "0": 0.5}) == (0.0, 0.5)              # 7 is out of range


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
    assert view["c1"]["sentiment"] == 4.2 and view["c1"]["relevance"] == pytest.approx(-0.6)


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


def test_sample_and_agreement(data, llama, tmp_path, capsys):
    import csv
    from har_analyzer.analysis.comments import validation

    assert validation.script_of("مرحبا بكم") == "arabic" and validation.script_of("Bravo") == "latin"
    assert validation.script_of("🙏") == "none"
    assert validation.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert validation.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)

    runner.run(data)
    path = tmp_path / "sample.csv"
    with store.opened(data) as conn:
        assert validation.export_sample(conn, path, 10) == 3           # c3 has no letters
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    assert "human_sentiment" in rows[0] and "sentiment" not in rows[0]  # blind: no model scores
    for row in rows:
        row["human_sentiment"] = "4" if row["comment_pk"] == "c1" else "-1"
        row["human_relevance"] = "-2"
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with store.opened(data) as conn:
        result = validation.agreement(conn, path)
    assert result["sentiment"]["n"] == 3 and result["sentiment"]["exact"] == 0
    assert result["sentiment"]["confusion"]["-"]["+"] == 2
    assert result["relevance"]["mae"] == pytest.approx(1.4)
    validation.print_agreement(result)
    assert "Spearman" in capsys.readouterr().out


def test_stratified_sample_rotates_scripts_and_posts():
    from har_analyzer.analysis.comments import validation

    rows = [{"comment_pk": f"{m}{i}", "media_pk": m, "text": t} for m, t in
            [("A", "hello"), ("B", "مرحبا")] for i in range(5)]
    rows += [{"comment_pk": f"C{i}", "media_pk": "C", "text": "ciao"} for i in range(5)]
    sample = validation.stratified_sample(rows, 4)
    assert {r["media_pk"] for r in sample} == {"A", "B", "C"}


def test_report_shows_comment_scores(data, llama, capsys):
    from har_analyzer.analysis import report

    runner.run(data)
    report.run(data)
    out = capsys.readouterr().out
    assert "Comment ratings" in out and "sentiment" in out and "+4:3" in out      # 4.2 rounds to 4


def test_split_minus_token_and_prompt_format():
    # Qwen-style tokens: "-" then a digit. P(-) = 0.5 with "3" certain after it, P("5") = 0.5 -> 1.0
    score, mass = prompts.expected_score({"-": 0.5, "5": 0.5}, {-1: {"3": 1.0}})
    assert (score, mass) == (1.0, 1.0)
    # "+" then 4 (p .5), "-" then 2 (p .5)  ->  0
    assert prompts.expected_score({"+": 0.5, "-": 0.5}, {1: {"4": 1.0}, -1: {"4": 1.0}}) == (0.0, 1.0)
    signs = prompts.sign_tokens({" -": 0.2, "-": 0.1, "+": 0.4, "5": 0.3})
    assert signs[-1] == (" -", pytest.approx(0.3)) and signs[1] == ("+", 0.4)
    assert prompts.expected_score({"-": 0.5, "5": 0.5}) == (5.0, 0.5)              # no second step: sign ignored
    llm = {"prompt_format": "<u>{prompt}</u>", "max_caption_chars": 50, "max_comment_chars": 50}
    assert prompts.render("C: {comment}", {"text": "hi"}, "S", llm) == "<u>C: hi</u>"
