"""Show/switch an explicit local prompt profile; never trains or edits persona."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'app/dsh-bridge'))
from memory import write_json
from reply_policy import PROFILE_PATH, PROFILES, local_prompt_profile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['show', 'set'])
    parser.add_argument('--profile', choices=PROFILES)
    parser.add_argument('--experimental', action='store_true')
    args = parser.parse_args()
    if args.action == 'set':
        if not args.profile: parser.error('--profile is required')
        if args.profile == 'task-first' and not args.experimental:
            parser.error('task-first has open factuality regressions; explicit --experimental required')
        write_json(PROFILE_PATH, {'profile': args.profile})
    profile = local_prompt_profile()
    print(json.dumps({'profile': profile, 'experimental': profile == 'task-first',
                      'source': 'environment' if os.getenv('COMPANION_REPLY_PROFILE') is not None else ('file' if PROFILE_PATH.exists() else 'default'),
                      'scope': 'Known loopback Qwen native requests with code-provided runtime facts only',
                      'saved_persona_modified': False}, ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
