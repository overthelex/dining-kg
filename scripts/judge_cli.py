"""Answer exported judge questions with the Claude Code command line client (a Claude subscription, no API key).

    dining-kg ab2-judge --judge-export questions.jsonl          # where the data is
    python scripts/judge_cli.py questions.jsonl verdicts.jsonl  # where `claude` is logged in
    dining-kg ab2-judge --judge-verdicts verdicts.jsonl         # back where the data is

Answers already in the output file are kept, so the script can be stopped and started again.
"""
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

MODEL, EFFORT, WORKERS = "claude-sonnet-5-5", "low", 4
ENV = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
CWD = tempfile.mkdtemp()


def ask(q):
    try:
        r = subprocess.run(["claude", "-p", "--model", MODEL, "--effort", EFFORT, "--tools", "", "--strict-mcp-config",
                            "--system-prompt", q["system"], "--output-format", "json"],
                           input=q["user"], capture_output=True, text=True, timeout=300, env=ENV, cwd=CWD)
        j = json.loads(r.stdout[r.stdout.index("{"):])
        if j.get("is_error") or not j.get("result"):
            return {"k": q["k"], "error": str(j.get("result"))[:200]}
        return {"k": q["k"], "content": j["result"], "latency_ms": j.get("duration_ms", 0),
                "output_tokens": j.get("usage", {}).get("output_tokens", 0)}
    except Exception as e:
        return {"k": q["k"], "error": f"{type(e).__name__}: {str(e)[:200]}"}


def main(src, dst):
    done = set()
    if os.path.exists(dst):
        done = {json.loads(l)["k"] for l in open(dst)}
    todo = [q for q in map(json.loads, open(src)) if q["k"] not in done]
    print(f"{len(done)} answered, {len(todo)} to ask", flush=True)
    errors = 0
    with open(dst, "a") as out, ThreadPoolExecutor(WORKERS) as ex:
        for i, v in enumerate(ex.map(ask, todo), 1):
            if "content" in v:
                out.write(json.dumps(v, ensure_ascii=False) + "\n")
                out.flush()
            else:
                errors += 1
                print("error:", v["error"], flush=True)
                if errors >= 20 and errors > i / 2:
                    sys.exit("too many errors, stopping")
            if i % 50 == 0:
                print(i, "of", len(todo), "errors", errors, flush=True)
    print("done; errors", errors)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
