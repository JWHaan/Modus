"""Candidate tool of the acceptance fixture: prints the sum of its arguments."""
import sys

print(sum(int(arg) for arg in sys.argv[1:]))
