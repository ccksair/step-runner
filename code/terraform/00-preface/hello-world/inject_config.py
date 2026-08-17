# -*- coding: UTF-8 -*-
"""从 GitHub Secrets 生成 config.json（运行于公共仓库 step-runner 的 Actions 中）。

Secrets:
  USERS_CONFIG    - 登录用户列表 JSON（数组）
  STEP_ACCOUNTS   - 步数账号配置 JSON（数组）
  MEITUAN_CONFIG  - 美团配置 JSON（对象，含 users 等）
  PUSH_ON_SUCCESS - 成功推送开关
  PUSH_ON_FAIL    - 失败推送开关

输出: 仓库根目录 config.json（bushu.py/meituan_claim.py 默认从该路径读取）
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
        print(f"[inject] WARN {name} 不是合法 JSON: {e}")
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

    for k in ("PUSH_ON_SUCCESS", "PUSH_ON_FAIL"):
        v = os.environ.get(k)
        if v is not None:
            cfg[k.lower()] = str(v).lower() in ("1", "true", "yes", "on")

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)

    print(f"[inject] config.json 已生成: users={len(cfg.get('users', []))}, "
          f"accounts={len(cfg.get('accounts', []))}, "
          f"meituan_users={len((cfg.get('meituan') or {}).get('users', []))}")


if __name__ == "__main__":
    main()
