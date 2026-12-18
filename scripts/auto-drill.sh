#!/usr/bin/env bash
set -euo pipefail

# Compatibility entry point; only provider-native read-only checks are allowed.
exec python3 "$(dirname "$0")/auto-drill.py"
