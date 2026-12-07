# Contributing to Meridian

Thank you for contributing to Meridian!

## Development Workflow

1. Create a Python 3.12 virtual environment and install workspace packages in editable mode.
2. Run formatting and linting before committing:
   ```bash
   ruff check .
   ruff format --check .
   pytest -v
   ```
3. For dashboard changes:
   ```bash
   cd dashboard && npm run typecheck && npm run build
   ```
4. If your change introduces an architectural trade-off, add a numbered ADR under `docs/adr/`.
5. Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `chore:`).
