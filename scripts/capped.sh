#!/bin/bash
# Run a command at low priority inside a hard memory cap (default 8 GB), so a long job cannot take the machine down.
exec systemd-run --user --scope --quiet -p MemoryMax="${PP_MEM_MAX:-8G}" -p MemorySwapMax=1G nice -n 10 "$@"
