import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import small_dataset

from har_analyzer.analysis import store
from har_analyzer.analysis.comments import prompts, rules, runner
from har_analyzer.config import Paths


class FakeLlama:
    """llama-server stand-in: answers by keyword in the prompt and records every prompt.

    A key is a substring of the prompt, or a tuple of substrings that must all occur; the first
    matching key wins."""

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
                answer = next((a for key, a in fake.answers.items()
                               if all(k in body["prompt"] for k in ((key,) if isinstance(key, str) else key))), "0")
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


BASE_Q = "Answer with 1, 0 or -1"      # the sentiment step 1 questions
TARGET_Q = "Answer with one letter"    # the sentiment step 2 question


@pytest.fixture
def llama():
    fake = FakeLlama({"relevant is the comment": "-2", "relevant is the reply": "maybe",
                      ("murderers", TARGET_Q): "C", ("murderers", BASE_Q): "-1",
                      TARGET_Q: "A", BASE_Q: "1"})
    yield fake
    fake.close()


@pytest.fixture
def data(tmp_path, llama):
    paths = small_dataset(
        Paths(root=tmp_path),
        users=[("O", "gsf_official", 100), ("U", "user_u", None), ("A", "auswaertigesamt", 480000)],
        media=[("P1", "code1", "O", 'Line one\nwith "quotes" ' + "x" * 50)],
        comments=[("c1", "P1", "U", None, "Great mission"),
                  ("c2", "P1", "U", "c1", "I agree"),
                  ("c3", "P1", "U", None, "🙏🇵🇸 @someone"),
                  ("c4", "P1", "U", "missing", "reply to a lost comment"),
                  ("c5", "P1", "U", None, "Israel are murderers"),
                  ("c6", "P1", "U", None, "@auswaertigesamt"),
                  ("c7", "P1", "U", None, ".")])
    (tmp_path / "analysis.toml").write_text(
        f'[llm]\nurl = "{llama.url}"\nparallel = 2\nmax_caption_chars = 30\n', encoding="utf-8")
    return paths


def scores(paths):
    with store.opened(paths) as conn:
        return {(r["comment_pk"], r["dimension"]): (r["score"], r["status"])
                for r in conn.execute("SELECT * FROM comment_ratings")}


def raw_output(paths, comment_pk, dimension="sentiment"):
    with store.opened(paths) as conn:
        return json.loads(conn.execute("SELECT raw_output FROM comment_ratings WHERE comment_pk = ? AND dimension = ?",
                                       (comment_pk, dimension)).fetchone()[0])


def test_rates_all_dimensions_and_skips(data, llama):
    result = runner.run(data)
    got = scores(data)
    assert got[("c1", "sentiment")] == (5.0, "ok")                      # five answers of 1, target A: no flip
    assert got[("c5", "sentiment")] == (5.0, "ok")                      # five answers of -1 at Israel: flipped
    assert got[("c3", "sentiment")] == (5, "ok")                        # rule: emoji only (the tag is private)
    assert got[("c6", "sentiment")] == (3, "ok")                        # rule: tags the foreign office only
    assert got[("c7", "sentiment")] == (None, "skipped")
    assert got[("c1", "relevance")] == (-0.6, "ok")                     # 0.8 * -2 + 0.2 * 5
    assert ("c1", "relevance_parent") not in got                        # top-level comment
    assert got[("c2", "relevance_parent")] == (None, "error")          # 80 % on "maybe": too little on numbers
    assert got[("c3", "relevance")] == (None, "skipped")               # emoji / mention only
    assert got[("c4", "relevance_parent")] == (None, "skipped")        # parent not captured
    assert result["ok"] == 10 and result["error"] == 1 and result["skipped"] == 5 and result["rule"] == 2
    reply_prompt = next(p["prompt"] for p in llama.prompts if "relevant is the reply" in p["prompt"])
    assert 'Comment: "Great mission"' in reply_prompt and 'Reply: "I agree"' in reply_prompt
    caption_prompt = next(p["prompt"] for p in llama.prompts if "relevant is the comment" in p["prompt"])
    assert "Line one with 'quotes'" in caption_prompt and "…" in caption_prompt
    assert llama.prompts[0]["n_probs"] == 40 and "grammar" not in llama.prompts[0]
    assert llama.prompts[0]["cache_prompt"] is True


def test_sentiment_steps_and_raw_output(data, llama):
    runner.run(data)
    sent = [p["prompt"] for p in llama.prompts if '"Great mission"' in p["prompt"] and "relevant" not in p["prompt"]]
    assert sum(BASE_Q in p for p in sent) == 5 and sum(TARGET_Q in p for p in sent) == 1
    assert not any("Line one" in p for p in sent)                       # no caption in either step
    raw = raw_output(data, "c5")
    assert raw["answers"] == [-1.0] * 5 and raw["base"] == -5.0
    assert raw["target"] == "israel" and raw["flip"] is True and raw["target_p"]["israel"] == 1.0
    assert raw_output(data, "c3") == {"rule": "positive"} and raw_output(data, "c7") == {"rule": "no clear emoji"}
    with store.opened(data) as conn:
        template, settings = conn.execute(
            "SELECT template, settings FROM prompts WHERE dimension = 'sentiment'").fetchone()
    assert json.loads(template)["flip"]["israel"] is True and '"rules_version"' in settings


def test_tagged_accounts_in_target_prompt(data, llama, tmp_path):
    paths = small_dataset(
        Paths(root=tmp_path / "t"),
        users=[("O", "gsf_official", 100), ("U", "user_u", None), ("A", "auswaertigesamt", 480000)],
        media=[("P1", "code1", "O", "caption")],
        comments=[("c1", "P1", "U", None, "@auswaertigesamt bitte helft ihnen endlich!")])
    (paths.root / "analysis.toml").write_text(f'[llm]\nurl = "{llama.url}"\n', encoding="utf-8")
    runner.run(paths)
    target = next(p["prompt"] for p in llama.prompts if TARGET_Q in p["prompt"])
    assert "Accounts tagged in the comment" in target
    assert "- @auswaertigesamt: government, politics or institution" in target


def test_rule_only_run_needs_no_server(llama, tmp_path):
    llama.healthy = False
    paths = small_dataset(Paths(root=tmp_path / "r"), users=[("O", "gsf_official", 100), ("U", "user_u", None)],
                          media=[("P1", "code1", "O", "caption")],
                          comments=[("c1", "P1", "U", None, "❤️❤️"), ("c2", "P1", "U", None, "🤡")])
    (paths.root / "analysis.toml").write_text(f'[llm]\nurl = "{llama.url}"\n', encoding="utf-8")
    result = runner.run(paths)
    assert result["rule"] == 2 and not llama.prompts
    assert scores(paths)[("c2", "sentiment")] == (-5, "ok")


def test_emoji_rules():
    cfg = rules_cfg()
    rule = lambda text: (o.rule, o.score) if (o := rules.apply(text, {}, cfg)) else None  # noqa: E731
    assert rule("❤️❤️❤️") == ("positive", 5) and rule("🇵🇸🇵🇸") == ("positive", 5)
    assert rule("👏🏽👏🏽") == ("positive", 5)                            # skin tones are ignored
    assert rule("😢😢") == ("sympathy", 3) and rule("😢❤️") == ("positive", 5)
    assert rule("🤡🤡") == ("hostile", -5) and rule("😂😂") == ("mocking", -3)
    assert rule("🇮🇱🇮🇱") == ("israel_flag", -5) and rule("🇪🇸♥️🇮🇱") == ("israel_flag", -5)
    assert rule("🖕🇮🇱☠️") == ("against_israel", 5) and rule("🇵🇸💩") == ("against_palestine", -5)
    assert rule("👏👏🤣🤣") is None                                      # mixed: the model decides
    assert rule("Free Palestine 🇵🇸") is None                            # words: the model decides
    anger = rules.apply("😡😡", {}, cfg)
    assert anger.rule == "anger" and anger.base == -5 and anger.score is None   # only step 1 is skipped
    assert rules.apply(".", {}, cfg).skip and rules.apply("🇹🇳", {}, cfg).skip


def test_tag_rules_and_account_kinds():
    cfg = rules_cfg()
    kind = lambda name, user=None: rules.account_kind(name, user, {"globalsumudflotilla"}, cfg)  # noqa: E731
    assert kind("globalsumudflotilla") == "source" and kind("germany_globalsumud") == "source"
    assert kind("auswaertigesamt", {"category": "Regierungsinstitution"}) == "official"
    assert kind("utrikesdep") == "official" and kind("unitednatilns") == "official"     # no profile / misspelt
    assert kind("b.netanyahu") == "israel" and kind("germanyinisrael") == "official"
    assert kind("gretathunberg", {"is_verified": 1}) == "public" and kind("rtl_de") == "public"
    assert kind("anna.k") == "private"
    assert rules.account_kind("anna.k", None, set(), {**cfg, "official_accounts": ["Anna.K"]}) == "official"
    apply = lambda text, kinds: rules.apply(text, kinds, cfg)  # noqa: E731
    assert apply("@auswaertigesamt", {"auswaertigesamt": "official"}).score == 3
    assert apply("@b.netanyahu @macron 😡", {"b.netanyahu": "israel", "macron": "public"}).rule == "tag_official"
    assert apply("@idf", {"idf": "israel"}).score == -3 and apply("@idf 🖕", {"idf": "israel"}).score == 3
    assert apply("@friend", {"friend": "private"}).rule == "tag_private"
    assert apply("@friend 😂😂", {"friend": "private"}).rule == "mocking"
    assert apply("@auswaertigesamt bitte helft", {"auswaertigesamt": "official"}) is None
    assert rules.tagged_usernames("@A.b. hi @a.b @c") == ["a.b", "c"]


def rules_cfg():
    from har_analyzer.analysis import config

    return config.DEFAULTS["comments"]["sentiment"]["rules"]


def test_label_scoring(data, llama):
    llama.answers["agree or disagree"] = "agree"                         # fake: 99 % " agree", 1 % " 5"
    toml = data.root / "analysis.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "[comments.prompts.stance_parent]\n"
                    'template = """Comment: "{parent_comment}"\nReply: "{comment}"\n'
                    'Does the reply agree or disagree?"""\n'
                    "labels = { agree = 5, disagree = -5 }\n", encoding="utf-8")
    runner.run(data)
    assert scores(data)[("c2", "stance_parent")] == (5.0, "ok")          # only answer words count, " 5" is ignored
    with store.opened(data) as conn:
        labels = conn.execute("SELECT settings FROM prompts WHERE dimension = 'stance_parent'").fetchone()[0]
    assert '"agree": 5' in labels


def test_label_score_and_prompt_tables_replace_defaults(tmp_path):
    from har_analyzer.analysis import config

    assert prompts.label_score({" positive": 0.6, " negative": 0.2, " neutral": 0.2},
                               {"positive": 5, "negative": -5}) == (2.5, pytest.approx(0.8))
    assert prompts.label_score({" pos": 0.5, "Negative": 0.5}, {"positive": 5, "negative": -5}) == (0.0, 1.0)
    assert prompts.label_score({" The": 1.0}, {"positive": 5, "negative": -5}) == (None, 0.0)
    (tmp_path / "analysis.toml").write_text('[comments.prompts.stance_parent]\ntemplate = "N: {comment}"\n',
                                            encoding="utf-8")
    spec = config.load(tmp_path)["comments"]["prompts"]["stance_parent"]
    assert spec == {"template": "N: {comment}"}               # default labels are not merged in
    assert "labels" in config.DEFAULTS["comments"]["prompts"]["stance_parent"]


def test_old_sentiment_prompt_table_is_rejected(tmp_path):
    from har_analyzer.analysis import config

    (tmp_path / "analysis.toml").write_text('[comments.prompts.sentiment]\ntemplate = "N: {comment}"\n',
                                            encoding="utf-8")
    with pytest.raises(SystemExit, match=r"\[comments.sentiment\]"):
        config.load(tmp_path)
    (tmp_path / "analysis.toml").write_text('[comments.sentiment.flip]\nisrael = false\n', encoding="utf-8")
    cfg = config.load(tmp_path)["comments"]["sentiment"]
    assert cfg["flip"]["israel"] is False and cfg["flip"]["politicians"] is True     # merged key by key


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
    with pytest.raises(SystemExit):
        prompts.check_template("sentiment base_template", "{comment} {caption}", prompts.BASE_PLACEHOLDERS)


def test_argmax_scoring_uses_grammar(data, llama):
    toml = data.root / "analysis.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("[llm]\n", '[llm]\nscoring = "argmax"\n'),
                    encoding="utf-8")
    runner.run(data)
    got = scores(data)
    assert got[("c1", "relevance")] == (-2, "ok") and got[("c2", "relevance_parent")] == (None, "error")
    assert got[("c1", "sentiment")] == (5.0, "ok")                      # the sentiment steps always use probabilities
    relevance = next(p for p in llama.prompts if "relevant is the comment" in p["prompt"])
    assert relevance["grammar"].startswith("root ::=") and "n_probs" not in relevance


def test_expected_score():
    assert prompts.expected_score({" 5": 0.5, " -5": 0.25, " positive": 0.25}) == (pytest.approx(1.667, abs=1e-3), 0.75)
    assert prompts.expected_score({" yes": 1.0}) == (None, 0.0)
    assert prompts.expected_score({" 7": 0.5, "0": 0.5}) == (0.0, 0.5)              # 7 is out of range
    # step 1 answers: only -1, 0, 1 count; "-" then "1" (Qwen) is -1
    assert prompts.expected_score({" 1": 0.5, " 5": 0.5}, max_abs=1) == (1.0, 0.5)
    assert prompts.expected_score({"-": 0.5, "0": 0.5}, {-1: {"1": 0.9, "5": 0.1}}, max_abs=1) == (-0.5, 1.0)


def test_option_probs():
    probs, mass = prompts.option_probs({" A": 0.6, "C.": 0.2, "Answer": 0.2}, ("A", "B", "C"))
    assert probs == pytest.approx({"A": 0.75, "B": 0.0, "C": 0.25}) and mass == pytest.approx(0.8)
    assert prompts.option_probs({" The": 1.0}, ("A", "B")) == ({}, 0.0)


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
    assert len(new) == 4 and all("Number:" in p["prompt"] for p in new)   # c1, c2, c4, c5 relevance
    toml.write_text(toml.read_text(encoding="utf-8") + "[comments.sentiment.rules]\ntag_official = 2\n",
                    encoding="utf-8")
    before = len(llama.prompts)
    runner.run(data)                                                   # a rule score change re-rates the sentiment
    assert len(llama.prompts) - before == 4 * 6                        # c1 c2 c4 c5: 6 requests each, c3 c6 c7: none
    with store.opened(data) as conn:
        c6 = dict(conn.execute("SELECT r.score, p.template FROM comment_ratings r JOIN prompts p USING (prompt_hash) "
                               "WHERE r.comment_pk = 'c6' AND r.dimension = 'sentiment' ORDER BY p.first_used_at")
                  .fetchall())
        view = {r["comment_pk"]: dict(r) for r in conn.execute("SELECT * FROM v_comment_scores")}
    assert sorted(c6) == [2, 3]                                        # one rating per prompt hash
    assert view["c1"]["sentiment"] == 5.0 and view["c1"]["relevance"] == pytest.approx(-0.6)


def test_limit_media_filter_and_dry_run(data, llama, capsys):
    runner.run(data, media=["code1"], limit=1)
    assert {k[0] for k in scores(data)} == {"c1"}
    runner.run(data, dry=True)
    out = capsys.readouterr().out
    assert "--- sentiment | comment c1" in out and out.count(BASE_Q) >= 5 and TARGET_Q in out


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
        assert validation.export_sample(conn, path, 10) == 4           # c3, c6, c7 have no letters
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
    assert result["sentiment"]["n"] == 4 and result["sentiment"]["exact"] == 0
    assert result["sentiment"]["confusion"]["-"]["+"] == 3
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
    assert "Comment ratings" in out and "sentiment" in out and "+3:1" in out and "+5:5" in out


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
