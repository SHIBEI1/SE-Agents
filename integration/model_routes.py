"""Select a provider per task without serializing credentials into RunConfig."""
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from integration.schemas import ModelGroup, RunConfig
from integration.secret_guard import guard_request


@dataclass(frozen=True)
class Route:
    name: str
    endpoint: str
    key: str = field(repr=False)
    deepseek: bool = False


def group_for(phase: str, role: str) -> ModelGroup:
    if phase in {"task_execute", "project_file", "project_patch", "project_runtime_repair",
                 "project_html_tail", "project_test_case", "project_test_outline"}:
        return "CODE"
    if (phase.startswith(("critique", "score", "review_")) or phase.endswith("_review")
            or phase in {"signoff", "feasibility_gate", "feedback_impact"}
            or (role == "devil" and phase not in {"diverge", "supplement_divergence"})):
        return "REVIEW"
    return "DRAFT"


def resolve_model(config: RunConfig, group: ModelGroup) -> Route:
    if config.mode == "mock":
        return Route("mock", "", "")
    default = config.base_url if config.mode == "api" and config.base_url else "https://api.deepseek.com"
    fallback = os.getenv("MODEL_API_KEY" if config.mode == "api" else "DEEPSEEK_API_KEY", "").strip()
    prefix = f"MODEL_{group}_"
    endpoint = os.getenv(prefix + "BASE_URL", "").strip().rstrip("/") or default
    name = os.getenv(prefix + "NAME", "").strip() or config.model
    key = os.getenv(prefix + "API_KEY", "").strip()
    parsed = urlsplit(endpoint)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.query or parsed.fragment):
        raise ValueError(f"{prefix}BASE_URL 接口地址无效")
    guard_request(config.model, default, name, endpoint)
    # Never forward the default credential to a different endpoint.
    if endpoint != default and not key:
        return Route(config.model, default, fallback, config.mode == "deepseek")
    return Route(name, endpoint, key or fallback, config.mode == "deepseek" and endpoint == default)
