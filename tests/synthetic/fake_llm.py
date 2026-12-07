"""A stand-in for llama.cpp's ``llama-server`` that answers by keyword, so every LLM step has a known result.

It implements the two endpoints the analyzer uses (``/health`` and ``/completion``) and recognises the
prompt by its last instruction:

    sentiment step 1 ("Answer with 1, 0 or -1 only.")   -1 if the comment says "shame", else 1
    sentiment step 2 ("Answer with one letter.")        B (politicians) if the comment says "government", else A
    relevance / relevance to the parent comment         4
    community name (asks for a line "Name: ")           from the biographies: Genoa / Palermo

Every answer gets probability 1, so a score is exactly the answer's value. This checks the plumbing
(prompts, probabilities, the sign flip, storage), not the quality of a real model.

    python tests/synthetic/fake_llm.py --port 8089
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_QUOTED = re.compile(r'^(?:Instagram comment under a post by the flotilla|Comment under an Instagram post by @\S+, '
                     r'an account of .*?): "(.*)"$', re.M)


def answer(prompt: str) -> str:
    if "Name: " in prompt:
        members = prompt.split("What its members have in common")[0]     # not the names already given
        if "Genoa" in members:
            return "Its members sail from the harbour of Genoa.\nName: Genoa Sailing Club"
        if "Palermo" in members:
            return "Its members sing in a choir in Palermo.\nName: Palermo Choir"
        return "Name: Other Accounts"
    match = _QUOTED.search(prompt)
    comment = match.group(1).lower() if match else ""
    if "Answer with 1, 0 or -1 only." in prompt:
        return "-1" if "shame" in comment else "1"
    if "Answer with one letter." in prompt:
        return "B" if "government" in comment else "A"
    if "how relevant" in prompt:
        return "4"
    return "0"


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):          # /health
        self._send({"status": "ok"})

    def do_POST(self):         # /completion
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        text = answer(body["prompt"])
        if body.get("n_probs"):
            self._send({"content": text, "completion_probabilities": [
                {"token": text, "logprob": 0.0, "top_logprobs": [{"token": text, "logprob": 0.0}]}]})
        else:
            self._send({"content": text})

    def log_message(self, *args):
        pass


def serve(port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """Start the server in a background thread; returns it and its URL (port 0 = any free port)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8089)
    args = parser.parse_args()
    srv, url = serve(args.port)
    print(f"Keyword model listening on {url} (Ctrl+C stops it)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
