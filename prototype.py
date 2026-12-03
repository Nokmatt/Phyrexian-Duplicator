#!/usr/bin/env python3
"""Command-line entry point for the Gatherer-backed deck PDF generator."""
from generator import main, run_cli

if __name__ == "__main__":
    raise SystemExit(run_cli())
