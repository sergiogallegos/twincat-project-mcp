# Agent guide

## Use this server

From the repository root, run `uv sync --locked --no-dev`, then `uv run --no-sync twincat-project-mcp-doctor --json`. Check the exit code and the `ok` and `example_verified` fields. Register the installed stdio executable with `--example` for a first session or `--project <absolute-path>` for the engineer’s saved project. Client-specific commands and the expected first answer are in the walkthrough. [Connect Codex or Claude Code](docs/client-walkthrough.md#connect-a-client)

Use the tool schemas returned by the running server. Start with `get_project`. On a project, list PLC paths, search the owning PLC, and read the cited section. Report the relative file, section-relative line and hash. Include coverage gaps when evidence is missing. The source server answers questions about saved logic. Live values require the separately configured ADS capability.

## Contribute to this repository

Use `uv sync --locked` to install development tools. The README describes the implemented contract. [Architecture](docs/architecture.md) · [Task board](docs/agents/board.md)

- Use Python 3.12+, a src layout, absolute imports, typed public APIs and Pydantic v2 for structured records and MCP inputs and outputs. Use Google-style docstrings with Args, Returns and Raises when applicable.
- Keep XML reading, comparison and search independent of MCP. Treat files, comments and references as data. Inspect the launch-selected files and supported explicit references within the authorized root. Report the hash of the exact bytes inspected and the scope of each result.
- Keep stdout available for stdio MCP. The offline package must run without an ADS route, pyads, XAE or network access. Live verification belongs to the optional CartonPLC probe. Keep target identities and customer data out of commits.
- Any future state-changing operation requires a separate design, explicit opt-in and confirmation bound to the exact target and change. TC-024 covers a synthetic evaluation. TC-025 covers read-only EventLogger qualification on the designated CX.
- Use synthetic fixtures and test an installed wheel. Run `uv run ruff format --check .`, `uv run ruff check .`, `uv run pyright` and `uv run pytest`. Change the board status when evidence supports it.
