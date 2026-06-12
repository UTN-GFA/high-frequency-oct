# AGENTS.md

## Project Overview

Python 3.14+ application for OCT (Optical Coherence Tomography) spectrometer control and real-time signal visualization. Uses `uv` for dependency management.

## Build / Lint / Test Commands

- Install dependencies: `uv sync`
- Run linter: `uv run ruff check .`
- Fix auto-fixable issues: `uv run ruff check --fix .`
- Format code: `uv run ruff format .`
- Run all tests: `uv run pytest`
- Run single test: `uv run pytest tests/path/to/test_file.py::test_function_name -v`
- Run application: `uv run python main.py`

## Code Style Guidelines

### General
- Follow PEP 8.
- Use type hints everywhere (function signatures, attributes, returns). Prefer `X | None` over `Optional[X]`.
- Use docstrings for all public modules, classes, methods, and functions. Use Google-style docstring format (`Args`, `Returns`, `Raises`, `Note`).
- Keep lines to a reasonable length (Ruff enforces standard E/W rules).
- Use `ruff` for both linting and formatting. Do not use `black`, `flake8`, or `isort` separately.

### Imports
- Group imports in three blocks separated by blank lines:
  1. Standard library
  2. Third-party packages (e.g., `numpy`, `scipy`, `pylablib`)
  3. Local / relative imports (e.g., `from .Spectrometer import Spectrometer`)
- Use absolute imports for cross-package references; relative imports are acceptable within the same package.

### Naming Conventions
- Modules: `snake_case.py` (except legacy `PascalCase.py` files in `scripts/` — match existing file naming within a directory)
- Classes: `PascalCase`
- Functions / methods / variables: `snake_case`
- Private attributes: leading underscore (`_attribute`)
- Constants: `UPPER_SNAKE_CASE`

### Types & Data Structures
- Prefer `np.ndarray` for array data. Use `numpy.typing.ArrayLike` for input parameters that accept sequences.
- Prefer explicit `list`, `dict`, `tuple` over `typing.List`, `typing.Dict`, etc.

### Error Handling
- Raise `ValueError` for invalid arguments or illegal state transitions.
- Wrap hardware calls in `try/except` and re-raise as `ValueError` with descriptive messages.
- Do not silently swallow exceptions.

### Documentation
- Every public class must have a module-level docstring explaining its purpose.
- Every public method must have a docstring describing behavior, parameters, return values, and raised exceptions.
- Use present tense in descriptions.

## Project Structure

```
high-frequency-oct/
├── main.py              # Entry point
├── scripts/             # Core modules
│   ├── __init__.py
│   ├── Spectrometer.py  # Spectral processing (OCT math)
│   └── WasatchAPI.py    # Hardware driver for Awaiba Dragster via IMAQ
├── pyproject.toml       # Project metadata, deps, ruff config
└── uv.lock              # Lock file
```

## Dependencies

Key runtime dependencies: `pylablib-lightweight`, `pyqtgraph`, `pyside6`, `numpy`, `scipy`.
Dev dependency: `ruff`.

## Ruff Configuration

Ruff is configured in `pyproject.toml` with the following extended rules:
`PTH`, `FLY`, `I`, `C90`, `NPY`, `PD`, `E`, `W`, `DOC`, `D`, `F`, `PL`.

- `I` (isort) enforces import sorting.
- `D` / `DOC` enforces docstring conventions.
- `NPY` enforces numpy-specific best practices.

## Notes for Agents

- Do not commit the `.venv` directory or `__pycache__`.
- There are no existing Cursor rules (`.cursorrules`) or GitHub Copilot instructions to incorporate.
- When adding tests, place them in a `tests/` directory at the repository root.
