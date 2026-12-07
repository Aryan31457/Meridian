# Meridian Plugin Author Guide

Meridian discovers third-party plugins automatically via Python entry points in the `meridian.plugins` group.

## 1. Implement a Plugin Protocol

Choose a protocol from `meridian_common.plugins` (`Provider`, `Guardrail`, `Evaluator`, `RouterStrategy`, `Notifier`, `EventSink`) and expose a `PluginManifest`:

```python
from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest

class CustomGuardrail:
    manifest = PluginManifest(
        name="my_guardrail",
        version="0.1.0",
        kind="guardrail",
        compatible_with=">=0.1,<0.3",
    )
    stage = "pre_request"
    timeout_ms = 50

    async def setup(self, config: dict) -> None: ...
    async def health_check(self) -> bool: return True
    async def teardown(self) -> None: ...
    async def check(self, ctx: GuardrailContext) -> GuardrailAction:
        return GuardrailAction(action="allow", guardrail_name=self.manifest.name)
```

## 2. Register Entry Point in `pyproject.toml`

```toml
[project.entry-points."meridian.plugins"]
my_guardrail = "my_pkg:CustomGuardrail"
```

## 3. Verify with Meridian Contract Tests

```python
from meridian_plugins.contracts import assert_guardrail_contract
await assert_guardrail_contract(CustomGuardrail())
```

A starter template is included under `docs/cookiecutter-plugin/`.
