---
name: loop-until-tests-pass
description: "Iterate until tests pass"
tools:
  - read_file
  - write_file
  - list_dir
  - run_shell
permission_mode: auto_approve_writes_only
max_iterations: 8
stop_condition: "the project's test command exits with code 0"
---

Your task is to fix the failing tests. Run the test suite using `run_shell`, observe the failures, read the corresponding source code using `read_file`, and apply fixes using `write_file`. Continue this process until the test suite passes cleanly.
