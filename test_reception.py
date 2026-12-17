#!/usr/bin/env python3
"""Test ADS-B reception on Raspberry Pi."""

import asyncio
import sys
from datetime import datetime

from src.config import get_settings
from src.logging_config import setup_logging
from src.raspberry import RaspberryConnection


class AdsBeReceptionTester:
    """Test ADS-B receiver status and data flow."""

    def __init__(self):
        """Initialize tester."""
        self.settings = get_settings()
        setup_logging("ERROR", "json")
        self.tests_passed = 0
        self.tests_failed = 0

    async def test_ssh_connection(self) -> bool:
        """Test SSH connection to Raspberry Pi."""
        print("\n1️⃣  Testing SSH connection...", end=" ", flush=True)
        try:
            async with RaspberryConnection(self.settings) as raspberry:
                stdout, _, code = await raspberry.execute_command("uname -a")
                if code == 0:
                    print("✅ OK")
                    self.tests_passed += 1
                    return True
                else:
                    print("❌ FAILED")
                    self.tests_failed += 1
                    return False
        except Exception as e:
            print(f"❌ ERROR: {e}")
            self.tests_failed += 1
            return False

    async def test_rtlsdr_detection(self) -> bool:
        """Test RTL-SDR device detection."""
        print("2️⃣  Testing RTL-SDR detection...", end=" ", flush=True)
        async with RaspberryConnection(self.settings) as raspberry:
            stdout, _, code = await raspberry.execute_command(
                "lsusb | grep -i RTL"
            )
            if code == 0 and stdout.strip():
                print(f"✅ OK\n   {stdout.strip()}")
                self.tests_passed += 1
                return True
            else:
                print("❌ NOT FOUND")
                # Show all USB devices
                stdout, _, _ = await raspberry.execute_command("lsusb")
                print("   Available USB devices:")
                for line in stdout.strip().split("\n"):
                    print(f"      {line}")
                self.tests_failed += 1
                return False

    async def test_rtlsdr_driver(self) -> bool:
        """Test RTL-SDR driver availability."""
        print("3️⃣  Testing RTL-SDR driver...", end=" ", flush=True)
        async with RaspberryConnection(self.settings) as raspberry:
            stdout, _, code = await raspberry.execute_command("which rtl_test")
            if code == 0:
                print("✅ OK")
                self.tests_passed += 1
                return True
            else:
                print("❌ NOT FOUND")
                print("   Try: sudo apt install rtl-sdr")
                self.tests_failed += 1
                return False

    async def test_dump1090_installation(self) -> bool:
        """Test dump1090-fa installation."""
        print("4️⃣  Testing dump1090-fa installation...", end=" ", flush=True)
        async with RaspberryConnection(self.settings) as raspberry:
            stdout, _, code = await raspberry.execute_command(
                "which dump1090-fa"
            )
            if code == 0:
                print(f"✅ OK\n   Location: {stdout.strip()}")
                self.tests_passed += 1
                return True
            else:
                print("❌ NOT INSTALLED")
                self.tests_failed += 1
                return False

    async def test_dump1090_service(self) -> bool:
        """Test dump1090-fa service status."""
        print("5️⃣  Testing dump1090-fa service...", end=" ", flush=True)
        async with RaspberryConnection(self.settings) as raspberry:
            stdout, _, code = await raspberry.execute_command(
                "sudo systemctl is-active dump1090-fa"
            )
            if code == 0:
                print("✅ ACTIVE")
                self.tests_passed += 1
                return True
            else:
                print("❌ INACTIVE")
                # Get more details
                stdout, _, _ = await raspberry.execute_command(
                    "sudo systemctl status dump1090-fa 2>&1 | head -n 5"
                )
                print("   Service status:")
                for line in stdout.strip().split("\n"):
                    if line.strip():
                        print(f"      {line}")
                self.tests_failed += 1
                return False

    async def test_tcp_port(self) -> bool:
        """Test if dump1090 is listening on TCP port."""
        print("6️⃣  Testing TCP port 30005...", end=" ", flush=True)
        async with RaspberryConnection(self.settings) as raspberry:
            stdout, _, code = await raspberry.execute_command(
                "sudo ss -tulpn 2>/dev/null | grep 30005 || sudo netstat -tulpn 2>/dev/null | grep 30005"
            )
            if code == 0 and stdout.strip():
                print("✅ OK")
                print(f"   {stdout.strip()}")
                self.tests_passed += 1
                return True
            else:
                print("❌ NOT LISTENING")
                self.tests_failed += 1
                return False

    async def test_data_flow(self) -> bool:
        """Test if data is flowing through TCP."""
        print("7️⃣  Testing data flow on TCP...", end=" ", flush=True)
        async with RaspberryConnection(self.settings) as raspberry:
            stdout, stderr, code = await raspberry.execute_command(
                "timeout 3 nc 127.0.0.1 30005 2>&1 | head -c 100 || true"
            )
            if stdout and "{" in stdout:
                print("✅ OK (JSON detected)")
                print(f"   Sample: {stdout[:100]}")
                self.tests_passed += 1
                return True
            else:
                print("❌ NO DATA")
                self.tests_failed += 1
                return False

    async def test_database_connection(self) -> bool:
        """Test database connectivity."""
        print("8️⃣  Testing PostgreSQL connection...", end=" ", flush=True)
        # Note: This would require psycopg on the Raspberry
        print("⏭️  SKIPPED (test from local machine)")
        return True

    async def run_all_tests(self) -> None:
        """Run all tests."""
        print("\n" + "="*70)
        print("🔍 ADS-B RECEIVER DIAGNOSTICS")
        print("="*70)
        print(f"Raspberry Pi: {self.settings.raspberry_host}")
        print(f"Timestamp: {datetime.now().isoformat()}")
        print("="*70)

        try:
            await self.test_ssh_connection()

            if self.tests_failed == 0:
                await self.test_rtlsdr_detection()
                await self.test_rtlsdr_driver()
                await self.test_dump1090_installation()
                await self.test_dump1090_service()
                await self.test_tcp_port()
                await self.test_data_flow()
                await self.test_database_connection()

        except KeyboardInterrupt:
            print("\n\n⚠️  Tests interrupted by user")
            sys.exit(130)

        self.print_summary()

    def print_summary(self) -> None:
        """Print test summary."""
        total = self.tests_passed + self.tests_failed
        status = "✅ ALL TESTS PASSED" if self.tests_failed == 0 else "❌ SOME TESTS FAILED"

        print("\n" + "="*70)
        print(f"📊 SUMMARY: {status}")
        print("="*70)
        print(f"Passed: {self.tests_passed}/{total}")
        print(f"Failed: {self.tests_failed}/{total}")
        print("="*70)

        if self.tests_failed > 0:
            print("\n💡 NEXT STEPS:")
            print("1. Connect RTL-SDR device to Raspberry Pi")
            print("2. Run: sudo apt install -y rtl-sdr")
            print("3. Run: sudo modprobe rtl_sdr")
            print("4. Run this script again")
            print("5. Run: sudo systemctl restart dump1090-fa")
            print("6. Test data flow: nc 192.168.10.2 30005")
        else:
            print("\n✅ ADS-B receiver is working properly!")
            print("Monitor aircraft data with:")
            print("  nc 192.168.10.2 30005 | head -20")


async def main() -> None:
    """Main entry point."""
    tester = AdsBeReceptionTester()
    await tester.run_all_tests()


if __name__ == "__main__":
    asyncio.run(main())
