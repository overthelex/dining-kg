"""A Claude model as a judge for what has no exact truth, with stored verdicts and a spending cap.

The judge is not the truth. Where the truth is known (the synthetic world, a chain's allergen
table) it is counted directly and the judge is only *compared* with it; the judge's own verdicts
are used for what cannot be counted, such as how well a list fits what the diner asked for.

Needs ``pip install 'dining-kg[judge]'`` and ANTHROPIC_API_KEY (environment or .env).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .llm import extract_json, load_env

JUDGE_MODEL = "claude-sonnet-5-5"
PRICE_IN, PRICE_OUT = 2.00, 10.00           # USD per 1M tokens


class BudgetExceeded(RuntimeError):
    pass


class Judge:
    def __init__(self, model: str = JUDGE_MODEL, budget_usd: float = 50.0, cache_path: str | Path = ".cache/judge.sqlite",
                 effort: str = "low", export: str | Path | None = None):
        """export: do not call the API; write every question without a stored verdict to this JSONL file,
        to be answered elsewhere (scripts/judge_cli.py) and brought back with `load_verdicts`."""
        load_env()
        self.export = open(export, "w") if export else None
        self.exported = 0
        if not export:
            import anthropic
            self.anthropic = anthropic
            self.client = anthropic.Anthropic(max_retries=6)
        self.model, self.budget, self.effort = model, budget_usd, effort
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(cache_path, check_same_thread=False)
        self.db.execute("create table if not exists verdict (k text primary key, model text, content text, "
                        "input_tokens int, output_tokens int, latency_ms real)")
        self.lock = threading.Lock()
        row = self.db.execute("select coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0), count(*) "
                              "from verdict where model = ?", (model,)).fetchone()
        self.pin, self.pout, self.stored = row           # everything ever paid for with this store
        self.new_calls = self.refused = self.failed = 0

    def usd(self) -> float:
        return (self.pin * PRICE_IN + self.pout * PRICE_OUT) / 1e6

    def ask(self, system: str, user: str, max_tokens: int = 4000):
        """-> parsed JSON object of the verdict, or None (refused, failed or unusable)."""
        k = hashlib.sha256(json.dumps([self.model, self.effort, system, user]).encode()).hexdigest()
        with self.lock:
            row = self.db.execute("select content from verdict where k = ?", (k,)).fetchone()
            if row:
                return extract_json(row[0])
            if self.export:
                self.export.write(json.dumps({"k": k, "system": system, "user": user}, ensure_ascii=False) + "\n")
                self.export.flush()
                self.exported += 1
                return None
            if self.usd() >= self.budget:
                raise BudgetExceeded(f"judge spending reached ${self.usd():.2f} of ${self.budget:.2f}")
        t0 = time.perf_counter()
        try:
            r = self.client.messages.create(
                model=self.model, max_tokens=max_tokens, system=system,
                output_config={"effort": self.effort},
                messages=[{"role": "user", "content": user}])
        except self.anthropic.APIStatusError as e:
            with self.lock:
                self.failed += 1
            print(f"judge call failed: {e.status_code} {str(e)[:160]}", flush=True)
            return None
        except self.anthropic.APIConnectionError as e:
            with self.lock:
                self.failed += 1
            print(f"judge call failed: {e}", flush=True)
            return None
        text = "".join(b.text for b in r.content if b.type == "text")
        with self.lock:
            self.new_calls += 1
            self.pin += r.usage.input_tokens
            self.pout += r.usage.output_tokens
            if r.stop_reason == "refusal":
                self.refused += 1
                return None
            self.db.execute("insert or replace into verdict values (?,?,?,?,?,?)",
                            (k, self.model, text, r.usage.input_tokens, r.usage.output_tokens,
                             (time.perf_counter() - t0) * 1000))
            self.db.commit()
        return extract_json(text)

    def load_verdicts(self, path: str | Path) -> int:
        """Store verdicts produced outside (JSONL rows: k, content, input_tokens, output_tokens, latency_ms)."""
        n = 0
        for line in open(path):
            v = json.loads(line)
            if v.get("content"):
                self.db.execute("insert or replace into verdict values (?,?,?,?,?,?)",
                                (v["k"], self.model, v["content"], 0, 0, v.get("latency_ms", 0)))   # not billed to the key
                n += 1
        self.db.commit()
        return n

    def map(self, fn, items, workers: int = 4) -> list:
        with ThreadPoolExecutor(workers) as ex:
            return list(ex.map(fn, items))

    def stats(self) -> dict:
        return {"model": self.model, "effort": self.effort, "calls_in_this_run": self.new_calls,
                "verdicts_stored": self.db.execute("select count(*) from verdict where model = ?", (self.model,)).fetchone()[0],
                "refused": self.refused, "failed": self.failed, "questions_exported": self.exported,
                "usd_spent_in_total": round(self.usd(), 2), "budget_usd": self.budget}
