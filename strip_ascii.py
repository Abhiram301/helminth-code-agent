import re, sys

replacements = {
    "\u2500": "-",
    "\u2502": "|",
    "\u25b8": ">",
    "\u25c8": "*",
    "\u2192": "->",
    "\u21a9": "<-",
    "\u2298": "[X]",
    "\u2713": "ok",
    "\u2717": "err",
    "\u26a0": "[!]",
    "\u2190": "<-",
    "\u2026": "...",
    "\u2014": "--",
    "\u00b7": ".",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
}

for fname in [
    "helminth/cli.py",
    "helminth/config.py",
    "helminth/tools.py",
    "helminth/providers.py",
]:
    text = open(fname, encoding="utf-8").read()
    for bad, good in replacements.items():
        text = text.replace(bad, good)
    # catch any remaining non-ASCII with ?
    text = text.encode("ascii", errors="replace").decode("ascii")
    open(fname, "w", encoding="utf-8").write(text)
    remaining = sum(1 for c in text if ord(c) > 127)
    print(f"cleaned {fname}  ({remaining} non-ASCII remaining)")
