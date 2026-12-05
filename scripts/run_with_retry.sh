#!/bin/bash
# Run a command until it exits 0 (max 8 tries).  CPython 3.14.4 occasionally segfaults in the cyclic GC while it
# unpickles the 0.5 GB event files; every retry starts from scratch, so a crash costs only the load time.
for i in 1 2 3 4 5 6 7 8; do
  echo "=== attempt $i $(date +%T)"
  "$@" && exit 0
  echo "exit $?"
done
exit 1
