#!/usr/bin/env python
import sys
sys.path.insert(0, '.')

from helminth.cli import main
import io
from unittest.mock import patch

# Simulate user input: unknown command then exit
test_input = "/modle\n/exit\n"

with patch('builtins.input', side_effect=lambda _: test_input.strip() if test_input else ''):
    try:
        main()
    except SystemExit:
        pass