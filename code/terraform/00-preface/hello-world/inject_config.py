# -*- coding: UTF-8 -*-
"""Generate config.json from environment variables (CI helper).

Secrets:
  USERS_CONFIG    - list of users (JSON array)
  STEP_ACCOUNTS   - account config (JSON array)
  MEITUAN_CONFIG  - deployment config (JSON object)

Output: config.json in repo root (read by validate.py / deploy.py)
"""
import json
import os

OUT = os.environ.get("CONFIG_OUT", "config.json")


def _load_env(name):
    v = os.environ.get(name, "")
    if not v:
        return None
    try:
        return json.loads(v)
    except Exception as e:
        print(f"[inject] WARN {name} invalid JSON: {e}")
        return None


def _load_work_repo_config():
    """Load config.json from the work-repo (cloned step-sync) as fallback."""
    work_repo_config = "config.json"
    if not os.path.exists(work_repo_config):
        return None
    try:
        with open(work_repo_config, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[inject] WARN work-repo config.json invalid JSON: {e}")
        return None


def main():
    cfg = {}

    users = _load_env("USERS_CONFIG")
    if users is not None:
        cfg["users"] = users

    accounts = _load_env("STEP_ACCOUNTS")
    if accounts is not None:
        cfg["accounts"] = accounts

    mt = _load_env("MEITUAN_CONFIG")
    if mt is not None:
        cfg["meituan"] = mt
    else:
        # Fallback: read from work-repo's config.json
        work_cfg = _load_work_repo_config()
        if work_cfg and "meituan" in work_cfg:
            cfg["meituan"] = work_cfg["meituan"]
            print(f"[inject] WARN MEITUAN_CONFIG empty, fallback to work-repo config")

    for k in ("PUSH_ON_SUCCESS", "PUSH_ON_FAIL"):
        v = os.environ.get(k)
        if v is not None:
            cfg[k.lower()] = str(v).lower() in ("1", "true", "yes", "on")

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)

    print(f"[inject] config.json generated: users={len(cfg.get('users', []))}, "
          f"accounts={len(cfg.get('accounts', []))}, "
          f"meituan_users={len((cfg.get('meituan') or {}).get('users', []))}")


if __name__ == "__main__":
    main()
