# ADS-B Receiver

Automatic Dependent Surveillance–Broadcast (ADS-B) receiver using RTL-SDR hardware connected to a Raspberry Pi.

This application:
- Remotely installs and manages dump1090-fa on Raspberry Pi
- Captures aircraft position reports in real-time
- Stores data in PostgreSQL
- Provides health monitoring and auto-recovery

## Quick Start

```bash
git clone https://github.com/BINGO-PB/adsb-receiver.git
cd adsb-receiver
pip install -e .
# Edit settings.toml
python -m src.main
```

## Features

- 🚀 Remote deployment via AsyncSSH
- 🔧 Idempotent service installation
- 📊 TCP/JSON data streaming
- 🗄️ PostgreSQL persistence
- 🏥 Health checks with auto-recovery
- 📝 Structured JSON logging
- ✅ Full type safety
- 🧪 Comprehensive tests

See the documentation for detailed setup and usage.
