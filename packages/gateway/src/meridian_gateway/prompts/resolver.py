from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from meridian_common.errors import MeridianError
from meridian_common.schemas import ChatMessage
from meridian_gateway.pipeline.context import RequestContext

_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


@dataclass
class PromptVersionSpec:
    version: int
    template: list[dict[str, Any]]
    variables_schema: dict[str, Any] = field(default_factory=dict)


@dataclass
class PromptSplitTarget:
    version: int
    percentage: float


class InMemoryPromptStore:
    """Stores versioned prompts and per-environment A/B deployment splits."""

    def __init__(self) -> None:
        # (project_id, name) -> {version: PromptVersionSpec}
        self._versions: dict[tuple[str, str], dict[int, PromptVersionSpec]] = {}
        # (project_id, name, env) -> list[PromptSplitTarget]
        self._deployments: dict[tuple[str, str, str], list[PromptSplitTarget]] = {}

    def add_version(
        self,
        project_id: str,
        name: str,
        template: list[dict[str, Any]],
        variables_schema: dict[str, Any] | None = None,
    ) -> int:
        versions = self._versions.setdefault((project_id, name), {})
        next_ver = max(versions.keys(), default=0) + 1
        versions[next_ver] = PromptVersionSpec(
            version=next_ver,
            template=template,
            variables_schema=variables_schema or {},
        )
        return next_ver

    def deploy(
        self,
        project_id: str,
        name: str,
        environment: str,
        splits: list[PromptSplitTarget],
    ) -> None:
        self._deployments[(project_id, name, environment)] = splits

    def resolve(
        self, project_id: str, spec: str, end_user: str = ""
    ) -> tuple[str, PromptVersionSpec]:
        if "@" not in spec:
            name, ref = spec, "prod"
        else:
            name, ref = spec.split("@", 1)

        versions = self._versions.get((project_id, name))
        if not versions:
            raise MeridianError("invalid_request", f"Prompt '{name}' not found")

        if ref.isdigit():
            ver_num = int(ref)
            if ver_num not in versions:
                raise MeridianError("invalid_request", f"Prompt '{name}@{ver_num}' not found")
            return name, versions[ver_num]

        splits = self._deployments.get((project_id, name, ref))
        if not splits:
            latest = max(versions.keys())
            return name, versions[latest]

        if len(splits) == 1 or not end_user:
            chosen_ver = splits[0].version
        else:
            # Sticky deterministic A/B bucket per (prompt_name, end_user)
            digest = hashlib.sha256(f"{project_id}:{name}:{end_user}".encode()).digest()
            bucket = (int.from_bytes(digest[:4], "big") % 10000) / 100.0
            cumulative = 0.0
            chosen_ver = splits[-1].version
            for sp in splits:
                cumulative += sp.percentage
                if bucket < cumulative:
                    chosen_ver = sp.version
                    break

        return name, versions[chosen_ver]


def validate_and_render_template(
    template: list[dict[str, Any]],
    variables_schema: dict[str, Any],
    variables: dict[str, Any],
) -> list[ChatMessage]:
    required = variables_schema.get("required", [])
    props = variables_schema.get("properties", {})

    for key in required:
        if key not in variables:
            raise MeridianError(
                "invalid_request",
                f"Missing required prompt variable: '{key}'",
                param=key,
            )

    for key, val in variables.items():
        expected_type = props.get(key, {}).get("type")
        if expected_type == "string" and not isinstance(val, str):
            raise MeridianError(
                "invalid_request",
                f"Prompt variable '{key}' must be a string",
                param=key,
            )
        if expected_type == "integer" and not isinstance(val, int):
            raise MeridianError(
                "invalid_request",
                f"Prompt variable '{key}' must be an integer",
                param=key,
            )

    rendered: list[ChatMessage] = []
    for raw_msg in template:
        content = str(raw_msg.get("content", ""))

        def _subst(match: re.Match[str]) -> str:
            var_name = match.group(1)
            if var_name not in variables:
                raise MeridianError(
                    "invalid_request",
                    f"Missing prompt variable: '{var_name}'",
                    param=var_name,
                )
            return str(variables[var_name])

        rendered_text = _VAR_RE.sub(_subst, content)
        rendered.append(ChatMessage(role=raw_msg.get("role", "user"), content=rendered_text))
    return rendered


class PromptResolver:
    """Pipeline hook resolving versioned prompts + sticky A/B splits from X-Meridian-Prompt."""

    def __init__(self, store: InMemoryPromptStore | None = None) -> None:
        self.store = store or InMemoryPromptStore()

    async def __call__(self, ctx: RequestContext) -> None:
        if not ctx.prompt_header or ctx.key_record is None or ctx.chat_request is None:
            return
        name, ver_spec = self.store.resolve(
            ctx.key_record.project_id, ctx.prompt_header, end_user=ctx.end_user
        )
        variables = dict(ctx.chat_request.extras.get("prompt_variables", {}))
        # Also allow top-level prompt_variables passed in request body via model_extra
        if not variables and ctx.chat_request.model_extra:
            variables = dict(ctx.chat_request.model_extra.get("prompt_variables", {}))

        rendered_msgs = validate_and_render_template(
            ver_spec.template, ver_spec.variables_schema, variables
        )
        ctx.chat_request = ctx.chat_request.model_copy(
            update={"messages": rendered_msgs + ctx.chat_request.messages}
        )
        ctx.prompt_name = name
        ctx.prompt_version = ver_spec.version
