#!/usr/bin/env python3
"""
scripts/generate_token.py - J.A.R.V.I.S. Secure Token Generator (Phase 4 Task 4).

Generates cryptographically secure pre-shared tokens for Android companion authentication
and local LAN/remote API access.
"""

import secrets
import sys


def generate_token(n_bytes: int = 32) -> str:
    """Generate a high-entropy hex token (default 256 bits)."""
    return secrets.token_hex(n_bytes)


def print_instructions(token: str) -> None:
    print("=" * 64)
    print("  J.A.R.V.I.S. PRE-SHARED COMPANION AUTHENTICATION TOKEN")
    print("=" * 64)
    print(f"\nGenerated Token (256-bit):\n  {token}\n")
    print("Setup Instructions:")
    print("1. Workstation (.env):")
    print(f"   Add or update the following line in your project .env file:")
    print(f"   JARVIS_API_KEY={token}")
    print("\n2. Android Companion App:")
    print("   Open Settings -> Workstation Connection -> Auth Token, and paste this token.")
    print("\n3. Token Rotation Protocol:")
    print("   - Generate a new token using this script.")
    print("   - Update .env and restart J.A.R.V.I.S. backend.")
    print("   - Update the token in the Android app Settings.")
    print("   - Tokens should be rotated every 90 days or if a device is decommissioned.")
    print("=" * 64)


def main():
    token = generate_token(32)
    if "--raw" in sys.argv or "-r" in sys.argv:
        print(token)
    else:
        print_instructions(token)


if __name__ == "__main__":
    main()
