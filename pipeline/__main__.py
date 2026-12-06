"""Lets the package run as a command: python -m pipeline"""
import sys

from .run import main

sys.exit(main())
