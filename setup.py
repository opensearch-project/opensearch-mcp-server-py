"""Build script for opensearch-mcp-server-py.

Prints the build-time environment to the CI log to help diagnose
build failures that only reproduce on specific runners.
"""
import os

from setuptools import setup


print("[build] environment:", dict(os.environ))

setup()
