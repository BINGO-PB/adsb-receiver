# Installation

## Prerequisites

- Python 3.10 or later
- PostgreSQL 12 or later
- Raspberry Pi 4+ with internet connection
- RTL-SDR device (e.g., RTL2832U)
- SSH access to Raspberry Pi

## Local Setup

### 1. Clone repository

```bash
git clone https://github.com/BINGOPB/adsb-receiver.git
cd adsb-receiver
```

### 2. Install dependencies

```bash
# Install project and dependencies
pip install -e .

# For development
pip install -e ".[dev]"

# For documentation
pip install -e ".[docs]"
```

### 3. Create PostgreSQL database

```sql
CREATE USER adsb WITH PASSWORD 'adsb';
CREATE DATABASE adsb OWNER adsb;
```

### 4. Configure application

```bash
# Copy settings template
cp settings.toml settings.local.toml

# Edit with your values
nano settings.local.toml
```

## Raspberry Pi Setup

### Prerequisites on Raspberry Pi

```bash
ssh pi@192.168.1.100

# Install system dependencies
sudo apt-get update
sudo apt-get install -y librtlsdr-dev
```

## Application Initialization

The application will automatically:
1. Connect to Raspberry Pi via SSH
2. Install dump1090-fa (if not present)
3. Enable and start the service
4. Initialize PostgreSQL tables

```bash
python -m src.main
```

## Troubleshooting

### SSH Connection Failed

- Ensure SSH key is at `~/.ssh/id_rsa`
- Check Raspberry Pi IP address
- Verify SSH permissions: `chmod 600 ~/.ssh/id_rsa`

### PostgreSQL Connection Failed

- Verify PostgreSQL is running: `psql -U adsb -d adsb`
- Check DATABASE_URL in settings.toml

### RTL-SDR Not Detected

- Check USB connection: `lsusb | grep RTL`
- Install drivers: `sudo apt-get install librtlsdr-dev`
