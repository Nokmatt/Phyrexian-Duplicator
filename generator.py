"""Compatibility entry point for the Gatherer-powered generator."""
# Python 3.15+ loads these on first use (PEP 810); older versions ignore the list.
__lazy_modules__ = ["concurrent.futures", "requests", "reportlab", "reportlab.lib.pagesizes", "reportlab.pdfgen"]

from gatherer import *
# Left out of gatherer's star export so that it stays lazy.
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from reportlab import rl_config
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


if __name__ == "__main__":
    raise SystemExit(run_cli())
