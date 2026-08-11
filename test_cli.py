#!/usr/bin/env python
import sys
import os
sys.path.insert(0, '.')

# Mock the API key resolution to avoid payment required errors
os.environ['OPENROUTER_API_KEY'] = 'test-key'

from helminth.cli import main
from unittest.mock import patch
import io
import contextlib

# Capture output
f = io.StringIO()
with patch('builtins.input', side_effect=['/modle', '/exit']):
    with patch('sys.stdout', new=f):
        try:
            main()
        except SystemExit:
            pass
        except Exception as e:
            print(f"Exception: {e}")

output = f.getvalue()
print("OUTPUT:")
print(output)