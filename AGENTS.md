# AGENTS.md

## Project Overview

Python 3.14+ application for OCT (Optical Coherence Tomography) spectrometer control and real-time signal visualization. Uses `uv` for dependency management. Hardware interface via pylablib IMAQ. GUI via PySide6 + pyqtgraph.

## Build / Lint / Test Commands

- Install dependencies: `uv sync`
- Run linter: `uv run ruff check .`
- Fix auto-fixable issues: `uv run ruff check --fix .`
- Format code: `uv run ruff format .`
- Run all tests: `uv run pytest`
- Run single test: `uv run pytest tests/path/to/test_file.py::test_function_name -v`
- Run single test class: `uv run pytest tests/path/to/test_file.py::TestClass -v`
- Run with verbose output: `uv run pytest -v`
- Run application: `uv run python main.py`

Always run `uv run ruff check .` and `uv run ruff format .` before committing.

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
- Example:
  ```python
  import time

  import numpy as np
  from numpy.typing import ArrayLike
  from scipy.interpolate import interp1d

  from .Spectrometer import Spectrometer
  ```

### Naming Conventions
- Modules: `snake_case.py` (except legacy `PascalCase.py` files in `scripts/` — match existing file naming within a directory)
- Classes: `PascalCase`
- Functions / methods / variables: `snake_case`
- Private attributes: leading underscore (`_attribute`)
- Constants: `UPPER_SNAKE_CASE`

### Types & Data Structures
- Prefer `np.ndarray` for array data. Use `numpy.typing.ArrayLike` for input parameters that accept sequences.
- Prefer explicit `list`, `dict`, `tuple` over `typing.List`, `typing.Dict`, etc.
- Use builtin generics: `tuple[np.ndarray, np.ndarray]` not `Tuple[np.ndarray, np.ndarray]`.

### Error Handling
- Raise `ValueError` for invalid arguments or illegal state transitions.
- Wrap hardware calls in `try/except` and re-raise as `ValueError` with descriptive messages.
- Do not silently swallow exceptions.
- Pattern for hardware setters:
  ```python
  try:
      self.set_parameter(key, value)
      self.__setattr__(f"_{parameter}", value)
  except Exception as e:
      raise ValueError(f"Error setting parameter: {e}")
  ```

### Documentation
- Every public class must have a module-level docstring explaining its purpose.
- Every public method must have a docstring describing behavior, parameters, return values, and raised exceptions.
- Use present tense in descriptions.
- Include `Attributes:` section in class docstrings for public instance attributes.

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
- `C90` enforces complexity limits (functions with McCabe complexity > 18 will fail).

## GUI Guidelines (PySide6 / pyqtgraph)

- Use `pyqtgraph` for real-time plotting. Prefer `PlotWidget` or `PlotItem` for static plots; use `ImageView` for 2D data.
- Use `PySide6.QtWidgets` for UI controls. Follow Qt naming: `QMainWindow`, `QWidget`, `QVBoxLayout`.
- Signal/slot connections: use `signal.connect(slot)` pattern. Slots are regular methods.
- Keep GUI logic separate from hardware/spectral processing. The `scripts/` package is data/logic only; GUI code belongs in a separate module.
- For real-time updates, use `QTimer` to poll or schedule plot refreshes.

## Hardware Abstraction Patterns

- `Spectrometer` is the base class for spectral processing. It holds sensor parameters and computes OPD.
- `WasatchAPI` inherits `Spectrometer` and adds hardware I/O via pylablib's IMAQ interface.
- Properties use `@property` with `_private` backing fields. Setters validate and forward to hardware.
- Camera operations: `select_camera()` opens connection, `snap()` acquires single frame, `acquire()` acquires sequence with timestamps.
- Guard all hardware methods with `if self.camera is None: raise ValueError(...)`.

## Testing Guidelines

- Place tests in `tests/` at repository root.
- Name test files `test_*.py`.
- Name test functions `test_*`.
- Use `pytest` fixtures for shared setup (e.g., mock hardware objects).
- Mock hardware calls in unit tests; do not require live hardware.
- Test both happy path and error conditions (e.g., `ValueError` when no camera selected).

## Notes for Agents

- Do not commit the `.venv` directory or `__pycache__`.
- There are no existing Cursor rules (`.cursorrules`) or GitHub Copilot instructions to incorporate.
- When adding tests, place them in a `tests/` directory at the repository root.
- The `scripts/` package uses PascalCase filenames (`Spectrometer.py`, `WasatchAPI.py`). Match this convention when adding files to that directory.
- Do not introduce `typing` imports for types available as builtins (`list`, `dict`, `tuple`, `int`, `float`, `str`).
- Use `np.array()` to convert sequences to numpy arrays, not `np.asarray()` unless zero-copy is required.
