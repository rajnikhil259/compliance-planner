"""Save model replies on disk, so a rerun costs nothing and a stopped run can resume."""
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from app.llm.client import LLMResponse
from app.pipeline.run import parse_json

CACHE = Path("reports/cache.jsonl")


class CachedGateway:
    def __init__(self, gateway, path: Path = CACHE):
        self.gateway, self.path = gateway, path
        self.seconds = 0.0    # model time since the caller last reset it
        self.new_spend = 0.0  # money actually spent, not served from the cache
        self.cache = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                self.cache[entry["key"]] = entry["reply"]

    async def complete(self, http, preferred, system, user, max_tokens, deadline, budget=None):
        model = self.gateway.chain(preferred)[0]  # works if selected.yaml names an old model
        preferred = model.id
        identity = [model.base_url, model.model, model.extra_body, system, user, max_tokens]
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        if key in self.cache:
            reply = LLMResponse(**self.cache[key])
            if budget:  # still counts towards the cost of this answer
                budget.spent += model.cost(reply.input_tokens, reply.output_tokens)
        else:
            reply, model = await self.gateway.complete(http, preferred, system, user,
                                                       max_tokens, deadline, budget)
            self.new_spend += model.cost(reply.input_tokens, reply.output_tokens)
            try:
                parse_json(reply.text)  # never cache a broken reply
            except ValueError:
                pass
            else:
                self.cache[key] = asdict(reply)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as out:
                    out.write(json.dumps({"key": key, "reply": asdict(reply)}) + "\n")
        self.seconds += reply.seconds
        return reply, model
