#!/usr/bin/env python3
"""Make one edit to a file, for a scene: tweak.py <file> <after> <old> <new>.
Replaces the first <old> found after the first <after> ("" for the top of the file); fails if either is absent."""
import sys

path, after, old, new = sys.argv[1:5]
text = open(path).read()
start = text.index(after) if after else 0
at = text.index(old, start)
open(path, "w").write(text[:at] + new.replace("\\n", "\n") + text[at + len(old):])
