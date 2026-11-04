"""GitHub repository files."""

# README
<function_calls>
<invoke name="create">
<parameter name="file_text"># ADS-B Receiver

Automatic Dependent Surveillance–Broadcast (ADS-B) receiver using RTL-SDR connected to a Raspberry Pi. Captures aircraft position data and stores it in PostgreSQL.

## Features

- 🚀 Remote installation of dump1090-fa on Raspberry Pi via AsyncSSH
- 📊 TCP/JSON streaming of aircraft data
- 🗄️ PostgreSQL data persistence
- 🔧 RTL-SDR device management and detection
- 🏥 Health checks and auto-recovery (USB reset)
- 📝 Comprehensive logging (JSON format)
- ✅ Full type annotations (PEP 484)
- 🧪 Unit tests with pytest
- 📚 Documentation with mkdocs

## Installation

### Prerequisites

- Python 3.10+
- PostgreSQL 12+
- Raspberry Pi with RTL-SDR device
- SSH access to Raspberry Pi

### Setup

```bash
git clone https://github.com/BINGOPB/adsb-receiver.git
cd adsb-receiver

# Install dependencies
pip install -e .
pip install -e ".[dev]"  # For development

# Configure settings
cp settings.toml settings.local.toml
# Edit settings.local.toml with your values
```

## Configuration

Edit `settings.toml` with your environment:

```toml
# Raspberry Pi
RASPBERRY_HOST = "192.168.1.100"
RASPBERRY_USERNAME = "pi"
RASPBERRY_SSH_KEY_PATH = "~/.ssh/id_rsa"

# Database
DATABASE_URL = "postgresql+psycopg://user:password@localhost/adsb"

# RTL-SDR
RTLSDR_DEVICE_INDEX = 0
RTLSDR_FREQUENCY = 1090000000
```

## Usage

### Start the application

```bash
python -m src.main
```

### Run tests

```bash
pytest
pytest --cov=src
```

### Lint and format code

```bash
ruff check .
black .
mypy src/
```

## Project Structure

```
adsb-receiver/
├── src/
│   ├── __init__.py
│   ├── config.py           # Settings management
│   ├── raspberry.py        # SSH connection
│   ├── dump1090.py         # Service management
│   ├── rtlsdr.py           # RTL-SDR utilities
│   ├── models.py           # Database models
│   ├── health.py           # Health checks
│   ├── logging_config.py   # Logging setup
│   └── main.py             # Application entry
├── tests/
│   ├── test_config.py
│   └── ...
├── docs/
│   ├── index.md
│   └── mkdocs.yml
├── settings.toml           # Configuration
├── pyproject.toml          # Project metadata
└── README.md
```

## Architecture

### Components

1. **RaspberryConnection** - Manages SSH connection and command execution
2. **Dump1090Service** - Handles dump1090-fa installation and lifecycle
3. **RTLSDRDevice** - Detects and manages RTL-SDR hardware
4. **HealthCheckService** - Monitors services and performs recovery
5. **PostgreSQL Models** - Aircraft reports and health status

### Data Flow

```
RTL-SDR Device → dump1090-fa → TCP:30005 (JSON)
                                    ↓
                        Local Receiver (port 8080)
                                    ↓
                            PostgreSQL Database
```

## API

### Health Check

```bash
curl http://localhost:8080/health
```

Response:
```json
{
  "status": "healthy",
  "services": {
    "dump1090-fa": "healthy",
    "rtlsdr": "healthy",
    "database": "healthy"
  }
}
```

## Development

### Code Quality

This project enforces:
- **Type annotations** (mypy strict mode)
- **Code formatting** (black)
- **Linting** (ruff with E/F/W/I/N/UP/C/B/A/RUF)
- **Docstrings** (PEP 257)

### Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=src --cov-report=html

# Run specific test
pytest tests/test_config.py::test_settings_defaults
```

## Contributing

1. Fork the repository
2. Create a feature branch
3. Commit with descriptive messages
4. Push to your fork
5. Create a Pull Request

## License

MIT License - see LICENSE file

## Contact

BINGOPB - info@bingopb.com
