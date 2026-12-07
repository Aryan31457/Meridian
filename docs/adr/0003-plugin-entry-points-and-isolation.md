# ADR 0003: Entry-Point Plugin Architecture with Timeout Isolation

- **Status**: Accepted
- **Context**: Teams need custom providers, guardrails, and evaluators without forking Meridian core.
- **Decision**: Define `typing.Protocol` interfaces in `meridian-common`, discover third-party packages via `importlib.metadata.entry_points(group="meridian.plugins")`, validate semantic API compatibility (`PluginManifest`), enforce shared contract tests, and wrap hot-path guardrails in `asyncio.timeout`.
- **Consequences**: Faulty or slow plugins cannot stall the gateway event loop.
