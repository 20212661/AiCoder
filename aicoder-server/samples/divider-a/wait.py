"""Pause the scripted sample: ``python wait.py SECONDS``.

The scripted model runs this between two writes, so a run has a pause in
the middle of it — long enough to be cancelled, or for a subscriber to
disconnect and reconnect, while it is still going on.
"""
import sys
import time

time.sleep(float(sys.argv[1]))
