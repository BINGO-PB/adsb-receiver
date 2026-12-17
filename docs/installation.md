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
git clone https://github.com/BINGO-PB/adsb-receiver.git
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

### Supported operating systems

| Host OS | How `dump1090-fa` is installed |
| --- | --- |
| Raspberry Pi OS / Debian (bullseye, bookworm, trixie) | FlightAware APT repository (`flightaware-apt-repository` `.deb`) |
| Ubuntu 22.04 "jammy" (and other Ubuntu releases) | Built from source (v11.1), RTL-SDR backend only |

FlightAware does not publish `jammy`/`focal` dists, and the `bullseye` armhf
package links against `libbladeRF.so.1`, `libLimeSuite.so.20.10-1` and
`libSoapySDR.so.0.7`, which do not exist on Ubuntu. Forcing that package in
produces a binary that cannot load. On Ubuntu the app therefore installs
`build-essential pkg-config libncurses-dev libusb-1.0-0-dev librtlsdr-dev`,
builds the decoder with `make RTLSDR=yes BLADERF=no HACKRF=no LIMESDR=no
SOAPYSDR=no`, installs it as `/usr/local/bin/dump1090-fa` and writes
`/etc/systemd/system/dump1090-fa.service`.

### Prerequisites on Raspberry Pi

```bash
ssh uirapuru@192.168.10.2

# System dependencies
sudo apt-get update
sudo apt-get install -y librtlsdr-dev wget

# Official FlightAware repository package.
# Installing this .deb registers the APT repo AND its GPG key.
wget -O /tmp/flightaware-apt-repository.deb \
  https://www.flightaware.com/adsb/piaware/files/packages/pool/piaware/f/flightaware-apt-repository/flightaware-apt-repository_1.3_all.deb
sudo dpkg -i /tmp/flightaware-apt-repository.deb

# Install dump1090-fa
sudo apt-get update
sudo apt-get install -y dump1090-fa

# Enable and start the service
sudo systemctl enable --now dump1090-fa
sudo systemctl status dump1090-fa
```

> Do **not** hand-write a `deb ...` line for FlightAware. The old URL
> `http://flightaware.com/raspberry-pi/piaware/pool` responds **404** and there is
> no signing key, so `apt` fails with `Unable to locate package dump1090-fa`.
> Use the `flightaware-apt-repository` `.deb` above.

### Passwordless sudo (required for automatic install)

The application runs `apt-get`/`dpkg` through a non-interactive SSH session, so
`sudo` cannot prompt for a password. On the Raspberry Pi run:

```bash
echo "$(whoami) ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/010-adsb-nopasswd
sudo chmod 440 /etc/sudoers.d/010-adsb-nopasswd
```

## Application Initialization

The application will automatically:
1. Connect to Raspberry Pi via SSH
2. Install dump1090-fa (if not present) — repository package on Debian/Raspberry
   Pi OS, source build on Ubuntu
3. Enable and start the service (with `--write-json`, the data source of the
   web UI)
4. Install the crash-recovery watchdog (`adsb-watchdog.service`) — see
   [Crash recovery](recovery.md)
5. Initialize PostgreSQL tables and serve the local web UI on
   `http://localhost:8080` — see [Web UI](web-ui.md)

```bash
python -m src.main
```

## The RTL-SDR dongle is exclusive

Only **one** process can open the RTL-SDR device. If `rfstreamd` (or `rtl_tcp`)
is running on the same host, `dump1090-fa` fails with:

```text
rtlsdr: error opening the RTLSDR device: Device or resource busy
```

Choose one owner of the dongle:

```bash
# give the dongle to dump1090-fa
sudo systemctl disable --now rfstreamd
sudo systemctl restart dump1090-fa

# or keep rfstreamd and stop dump1090-fa
sudo systemctl disable --now dump1090-fa
```

## Troubleshooting

### SSH Connection Failed

- Set the key path in `settings.toml` (`RASPBERRY_SSH_KEY_PATH`, default
  `~/.ssh/id_rsa`)
- Check Raspberry Pi IP address
- Verify SSH permissions: `chmod 600 ~/.ssh/id_ed25519`

### PostgreSQL Connection Failed

- Verify PostgreSQL is running: `psql -U adsb -d adsb`
- Check DATABASE_URL in settings.toml

### RTL-SDR Not Detected

- Check USB connection: `lsusb | grep RTL`
- Install drivers: `sudo apt-get install librtlsdr-dev`

### dump1090-fa Installation Failed

- `E: Unable to locate package dump1090-fa` — the FlightAware APT repo is not
  registered. Install `flightaware-apt-repository_1.3_all.deb` (see above) and
  run `apt-get update` again. Check with `apt-cache policy dump1090-fa`.
- `sudo: a password is required` — configure passwordless sudo for the SSH user
  (see above).
- `Could not get lock /var/lib/dpkg/lock-frontend` — another apt process is
  running; the installer already passes `DPkg::Lock::Timeout=300`.
- `timeout` in the logs — `apt` is slow (network/first run). Increase
  `RASPBERRY_APT_TIMEOUT` in `settings.toml` (default 300 s).
- `404 Not Found` while downloading the repository — check
  `DUMP1090_REPO_DEB_URL` in `settings.toml`.
- `Device or resource busy` in the journal — another daemon (`rfstreamd`,
  `rtl_tcp`, GQRX…) owns the dongle. See "The RTL-SDR dongle is exclusive".
- Full diagnostic on the Pi:

```bash
apt-cache policy dump1090-fa
dpkg -l | grep -E 'dump1090|piaware'
sudo journalctl -u dump1090-fa -n 50 --no-pager
```
