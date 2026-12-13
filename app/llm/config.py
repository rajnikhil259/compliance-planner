"""Load and validate config/models.yaml."""
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

MODELS_PATH = Path("config/models.yaml")


class Price(BaseModel):
    input: float = Field(ge=0)
    output: float = Field(ge=0)


class Limits(BaseModel):
    requests_per_minute: int = Field(gt=0)
    tokens_per_minute: int = Field(gt=0)
    output_tokens_per_minute: int | None = Field(default=None, gt=0)  # some providers


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in the YAML is an error

    id: str
    api: Literal["openai", "anthropic"]
    base_url: str
    api_key_env: str
    model: str
    price_per_million_tokens: Price
    limits: Limits
    timeout_s: float = 60.0
    max_tokens_param: str = "max_tokens"  # some providers want max_completion_tokens
    extra_body: dict[str, Any] = Field(default_factory=dict)

    def api_key(self) -> str:
        key = os.getenv(self.api_key_env)
        if not key:
            raise RuntimeError(f"Set {self.api_key_env} to use model '{self.id}'")
        return key

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        price = self.price_per_million_tokens
        return (input_tokens * price.input + output_tokens * price.output) / 1_000_000


def load_models(path: Path = MODELS_PATH) -> dict[str, ModelConfig]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    models = [ModelConfig(**entry) for entry in raw["models"]]
    if not models:
        raise ValueError("models.yaml has no models")
    if len({m.id for m in models}) != len(models):
        raise ValueError("models.yaml has duplicate ids")
    return {m.id: m for m in models}
