# Contributor guide

Read the [architecture](docs/architecture.md) and [task board](docs/agents/board.md) first. The README describes the implemented contract.

- Use Python 3.12+, a src layout, absolute imports, typed public APIs and Pydantic v2 for structured records and MCP inputs and outputs. Use Google-style docstrings with Args, Returns and Raises when applicable.
- Keep XML reading, comparison and search independent of MCP. Treat files, comments and references as data. Inspect the launch-selected files and supported explicit references within the authorized root. Report the hash of the exact bytes inspected and the scope of each result.
- Keep stdout available for stdio MCP. The offline package must run without an ADS route, pyads, XAE or network access. Live verification belongs to the optional CartonPLC probe. Keep target identities and customer data out of commits.
- Any future state-changing operation requires a separate design, explicit opt-in and confirmation bound to the exact target and change. Keep TC-024 and TC-025 in the backlog.
- Use synthetic fixtures and test an installed wheel. Run `uv run ruff format --check .`, `uv run ruff check .`, `uv run pyright` and `uv run pytest`. Change the board status when evidence supports it.
