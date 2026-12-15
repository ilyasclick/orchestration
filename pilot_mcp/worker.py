"""Detached mock coordinator; never executes live ChatGPT operations."""
from __future__ import annotations

import argparse
import os
import sys

from .queue import Queue
from .store import Store

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",required=True)
    parser.add_argument("--tenant",required=True)
    parser.add_argument("--group",required=True)
    parser.add_argument("--pace",type=float,default=60.0)
    parser.add_argument("--cooldown",type=float,default=None)
    args=parser.parse_args()
    if os.environ.get("PILOT_MOCK_MODE")!="1":
        raise SystemExit("Mock worker is disabled.")
    q=Queue(Store(args.db),pace_seconds=args.pace,cooldown_seconds=args.cooldown)
    q.run_group_mock(args.tenant,args.group)

if __name__=="__main__":
    main()
