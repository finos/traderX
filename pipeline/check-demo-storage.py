#!/usr/bin/env python3
"""Read-only host disk/inode checks for an external runner; never exports logs."""
import json
import os
import sys

fs = os.statvfs('/')
used = 1 - fs.f_bavail / fs.f_blocks
inode_used = 1 - fs.f_favail / fs.f_files if fs.f_files else 0
status = 'critical' if max(used, inode_used) >= .85 else 'warning' if max(used, inode_used) >= .75 else 'ok'
print(json.dumps({'status': status, 'disk_used_fraction': used, 'inode_used_fraction': inode_used,
                  'free_bytes': fs.f_bavail * fs.f_frsize}))
sys.exit(0 if status == 'ok' else 1)
