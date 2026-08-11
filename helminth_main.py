# helminth_main.py -- PyInstaller entry point wrapper
# Runs helminth as a package so relative imports in helminth/cli.py work.
from helminth.cli import main
main()
