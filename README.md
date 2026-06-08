# high-frequency-oct

Optical Coherence Tomography (OCT) spectrometer control and real-time signal visualization.

## Prerequisites

- Python 3.14+
- Windows (IMAQ camera driver required for hardware)

## Installation

### With uv (recommended)

```bash
git clone https://github.com/your-org/high-frequency-oct.git
cd high-frequency-oct
uv sync
```

### With pip

```bash
git clone https://github.com/your-org/high-frequency-oct.git
cd high-frequency-oct
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Linux/macOS
pip install .
```

## Project Structure

```
scripts/
  __init__.py
  Spectrometer.py   # Wavelength/wavenumber conversion, OPD computation
  WasatchAPI.py      # Awaiba Dragster spectrometer hardware driver
  Viewer.py          # Real-time PyQtGraph signal viewer
```

## Usage

All examples use `uv run python`. If you installed with pip/venv, replace
with `python` (make sure the venv is activated).

### Real-time viewer with mock data

```bash
uv run python -m scripts.Viewer
```

The viewer opens in a separate window. The terminal returns immediately.

### Real-time viewer with hardware

```bash
uv run python -m scripts.Viewer --module scripts.WasatchAPI --fn snap
```

### Viewer from Python

```python
from scripts.Spectrometer import Spectrometer
from scripts.Viewer import launch_viewer

spec = Spectrometer(400, 800, 2048)
proc = launch_viewer("scripts.WasatchAPI", "snap", spec)
# terminal is free
proc.terminate()  # stop viewer
```

### Interactive hardware control

```python
from scripts.WasatchAPI import WasatchAPI
from scripts.Spectrometer import Spectrometer
from scripts.Viewer import launch_viewer_from_api

# Connect to spectrometer
api = WasatchAPI()
api.select_camera("cam0")

# Configure sensor
api.gain = 194
api.offset = 255
api.integration_time = 90
api.line_time = 100

# Create spectrometer for signal processing
spec = Spectrometer(400, 800, 2048)

# Launch real-time viewer in background
proc = launch_viewer_from_api(api, spec)

# Full API access from terminal
frame = api.snap()                    # single frame
data = api.acquire(acquisition_time=5000)  # multi-frame acquisition
api.integration_time = 120            # adjust settings live

proc.terminate()  # stop viewer when done
```

### CLI options

```
uv run python -m scripts.Viewer [OPTIONS]

Options:
  --module MODULE       Module containing snap function
  --fn FN               Snap function name (default: snap)
  --min-wavelength NM   Min wavelength in nm (default: 400)
  --max-wavelength NM   Max wavelength in nm (default: 800)
  --num-pixels N        Number of pixels (default: 2048)
  --interval MS         Min ms between frames (default: 50)
```

## Development

```bash
# With uv
uv run ruff check scripts/
uv run ruff format scripts/

# With pip/venv
ruff check scripts/
ruff format scripts/
```
