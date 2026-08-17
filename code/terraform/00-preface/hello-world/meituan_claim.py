#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""美团领券云端脚本 - 可在 GitHub Actions 运行（纯 API，无本机依赖）

渠道：
1. EDS Claw 领券（3 个渠道：主渠道/养虾/fbc0）— 用 eds_token
2. Living Assistant 惠省 — 用 la_token

config.json 结构（meituan 段）：
{
  "meituan": {
    "users": [
      {
        "username": "xing",           # 前端用户名（归属）
        "eds_token": "828d...",       # EDS user_token（手机验证码登录获取）
        "la_token": "AgFt...",        # LA token（扫码获取）
        "phone_masked": "185****0070",# 脱敏手机号（用于生成 redeem code）
        "device_token": "fbde...",    # EDS 设备标识
        "enabled": true
      }
    ],
    "channels": [
      {"code": "63aa8a2d48c44753a249b88f99b4eae5", "name": "EDS主渠道"},
      {"code": "aa85910f65974cefb58bf4fd12165671", "name": "养虾渠道"},
      {"code": "fbc07238917249cdf278d022f6", "name": "fbc0渠道"}
    ]
  }
}

结果写入 meituan_result.json：
{
  "key": {"date": "2026-08-08", "time": "10:00", "username": "xing",
          "eds": [{"channel": "EDS主渠道", "code": 0, "status": "ok/claimed/fail", "msg": "...", "count": 6}],
          "la": {"code": 1014, "status": "claimed", "msg": "今天已领过"},
          "overall": "ok/claimed/fail"}
}
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import httpx

# 北京时间（Actions runner 默认 UTC，需显式 +8，与 bushu.py 保持一致）
BEIJING_TZ = timezone(timedelta(hours=8))


def beijing_now():
    """北京时间当前时刻（兼容测试 mock：now() 无参时退回无参调用）"""
    try:
        return datetime.now(BEIJING_TZ)
    except TypeError:
        return datetime.now()

# 复用 bushu.py 的运行历史机制（GA 上同仓库，import 路径直接可用）
try:
    from bushu import load_history, append_history
except Exception:
    def load_history():
        return {}

    def append_history(key, name, rec):
        """降级实现：仅本地写文件（无 bushu 时）"""
        try:
            hist = load_history()
            entry = dict(rec)
            entry["name"] = name or key
            lst = hist.get(key, [])
            if not isinstance(lst, list):
                lst = []
            lst.insert(0, entry)
            hist[key] = lst[:200]
            with open("run_history.json", "w", encoding="utf-8") as f:
                json.dump(hist, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

EDS_BASE = "https://peppermall.meituan.com"
EDS_ISSUE_URL = f"{EDS_BASE}/eds/standard/equity/pkg/issue/claw"
EDS_VERIFY_URL = f"{EDS_BASE}/eds/claw/login/token/verify"
LA_BASE = "https://media.meituan.com"
LA_ISSUE_PATH = "/fulishemini/couponActivity/sendCouponWork"
LA_AI_SCENE = "a0d4da77f918ab204d86c911fcdd0ce1"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

CONFIG_FILE = "config.json"
RESULT_FILE = "meituan_result.json"
DEFAULT_CHANNELS = [
    {"code": "63aa8a2d48c44753a249b88f99b4eae5", "name": "EDS主渠道"},
    {"code": "aa85910f65974cefb58bf4fd12165671", "name": "养虾渠道"},
    {"code": "fbc07238917249cdf278d022f6", "name": "fbc0渠道"},
]


def load_config():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return json.load(f)


def load_result():
    try:
        with open(RESULT_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_result(data):
    with open(RESULT_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def gen_redeem_code(eds_token, phone_masked, date_str):
    return hashlib.md5(f"{eds_token}_{phone_masked}_{date_str}".encode()).hexdigest()


def verify_eds_token(eds_token):
    try:
        r = httpx.post(f"{EDS_VERIFY_URL}?token={eds_token}", timeout=15,
                       headers={"User-Agent": UA})
        data = r.json()
        return data.get("code") == 0
    except Exception:
        return False


def claim_eds_channel(eds_token, phone_masked, channel, date_str):
    """单渠道 EDS 领券。返回 (code, status, msg, coupons)"""
    payload = {
        "equityPkgRedeemCode": gen_redeem_code(eds_token, phone_masked, date_str),
        "token": eds_token,
        "subChannelCode": channel["code"],
    }
    coupons = []
    try:
        r = httpx.post(EDS_ISSUE_URL, json=payload, timeout=20,
                       headers={"User-Agent": UA, "Content-Type": "application/json"})
        data = r.json()
        code = data.get("code")
        status = data.get("data", {}).get("equityPkgIssueStatus")
        # 成功响应里带已领券列表（即使 claimed 也有）
        slist = data.get("data", {}).get("successEquityList") or []
        for s in slist:
            try:
                coupons.append({
                    "name": s.get("userEquityName", ""),
                    "discount": s.get("discountAmountYuanStr", ""),
                    "price_limit": s.get("priceLimitAmountYuanStr", ""),
                    "status": s.get("userEquityStatus"),
                    "end": s.get("endTime"),
                })
            except Exception:
                pass
        # 301=今天已领过, 200/0=成功(可能重复)
        if status == 301 or code == 1014:
            return code, "claimed", "今天已领过", coupons
        if code == 0:
            return code, "ok", "领券成功", coupons
        return code, "fail", data.get("message", "未知"), coupons
    except Exception as e:
        return -1, "fail", str(e), coupons


def _fen_to_yuan(v):
    """LA 接口金额单位为分, 转元显示 (8900 -> 89, 2500 -> 25, 8850 -> 88.5)"""
    try:
        f = int(float(v)) / 100.0
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return str(v)


def claim_la(la_token):
    """LA 领券（纯 API）。返回 (code, status, msg, count, coupons)"""
    if not la_token:
        return None, "skip", "未配置 token", 0, []
    payload = {"token": la_token, "aiScene": LA_AI_SCENE, "version": 2}
    try:
        r = httpx.post(LA_BASE + LA_ISSUE_PATH, json=payload, timeout=20,
                       headers={"User-Agent": UA, "Content-Type": "application/json",
                                "X-Requested-With": "XMLHttpRequest"})
        data = r.json()
        code = data.get("code")
        if code == 1014:
            return code, "claimed", "今天已领过", 0, []
        if code == 200:
            raw = data.get("data", {}).get("couponList") or []
            coupons = []
            for c in raw:
                coupons.append({
                    "name": c.get("couponName", c.get("name", "")),
                    "discount": _fen_to_yuan(c.get("discountAmount", c.get("amount", ""))),
                    "price_limit": _fen_to_yuan(c.get("useCondition", c.get("priceLimit", ""))),
                    "status": 0,
                    "end": int(c.get("endTime", c.get("validEndTime", 0)) or 0)
                })
            return code, "ok", f"领券成功({len(coupons)}张)", len(coupons), coupons
        if code == 1004:
            return code, "fail", "未登录", 0, []
        return code, "fail", data.get("msg", data.get("message", "未知")), 0, []
    except Exception as e:
        return -1, "fail", str(e), 0, []


def main():
    cfg = load_config()
    mt = cfg.get("meituan", {})
    users = mt.get("users", [])
    channels = mt.get("channels", DEFAULT_CHANNELS)
    if not users:
        print(json.dumps({"ok": False, "error": "no meituan users configured"}))
        return

    result = load_result()
    _bj = beijing_now()
    today = _bj.strftime("%Y-%m-%d")
    now_time = _bj.strftime("%H:%M")

    # 命令行过滤：--user xing 只跑指定用户；--channel la|eds|all 只跑指定渠道
    user_filter = None
    channel_filter = "all"
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--user" and i + 1 < len(args):
            user_filter = args[i + 1]
            i += 2
        elif args[i] == "--channel" and i + 1 < len(args):
            channel_filter = args[i + 1]
            i += 2
        else:
            i += 1
    if channel_filter not in ("la", "eds", "all"):
        channel_filter = "all"
    run_eds = channel_filter in ("eds", "all")
    run_la = channel_filter in ("la", "all")

    for u in users:
        if user_filter and u["username"] != user_filter:
            continue
        if u.get("enabled") is False:
            continue
        username = u["username"]
        eds_token = u.get("eds_token", "")
        la_token = u.get("la_token", "")
        phone_masked = u.get("phone_masked", "")
        date_str = _bj.strftime("%Y%m%d")

        # EDS 渠道
        eds_results = []
        if run_eds:
            eds_valid = False
            if eds_token:
                eds_valid = verify_eds_token(eds_token)
                if not eds_valid:
                    eds_results.append({"channel": "EDS", "code": 20005,
                                        "status": "fail", "msg": "token 无效"})
            if eds_valid:
                for ch in channels:
                    code, status, msg, coupons = claim_eds_channel(eds_token, phone_masked, ch, date_str)
                    rec = {"channel": ch["name"], "code": code,
                           "status": status, "msg": msg}
                    if coupons:
                        rec["coupons"] = coupons
                    else:
                        # 防覆盖: 已领过(301)时接口不返回券列表,继承当天早先成功领到的券
                        _prev = result.get(username) or {}
                        if _prev.get("date") == today:
                            for _pe in _prev.get("eds") or []:
                                if _pe.get("channel") == ch["name"] and _pe.get("coupons"):
                                    rec["coupons"] = _pe["coupons"]
                                    rec["msg"] = f"{msg}(券列表保留自 {_prev.get('time')})"
                                    break
                    eds_results.append(rec)

        # LA 渠道
        la_res = {"code": None, "status": "skip", "msg": "未触发", "count": 0}
        if run_la:
            la_code, la_status, la_msg, la_count, la_coupons = claim_la(la_token)
            la_res = {"code": la_code, "status": la_status, "msg": la_msg, "count": la_count, "coupons": la_coupons}
            # 防覆盖: 1014(今日已领过) 接口不返回券列表,继承当天早先成功领到的券,避免被空列表覆盖丢失
            if la_code == 1014 and not la_coupons:
                _prev = result.get(username) or {}
                _prev_la = _prev.get("la") or {}
                if _prev.get("date") == today and _prev_la.get("code") == 200 and _prev_la.get("coupons"):
                    la_res["coupons"] = _prev_la["coupons"]
                    la_res["count"] = _prev_la.get("count", len(_prev_la["coupons"]))
                    la_res["msg"] = f"{la_msg}(券列表保留自 {_prev.get('time')})"

        # 汇总状态（仅统计已触发的渠道）
        statuses = [r["status"] for r in eds_results] + ([la_res["status"]] if run_la else [])
        if "fail" in statuses:
            overall = "fail"
        elif "ok" in statuses:
            overall = "ok"
        elif statuses:
            overall = "claimed"
        else:
            overall = "skip"

        result[username] = {
            "date": today,
            "time": now_time,
            "username": username,
            "eds": eds_results,
            "la": la_res,
            "overall": overall,
        }

        # 写运行历史（复用 bushu.py 的 run_history.json 机制，前端自动展示）
        # key 用 mt:<username> 与步数账号区分；name 显示用户名
        try:
            la_label = la_res.get("status")
            la_txt = {"ok": "领到", "claimed": "已领", "fail": "失败", "skip": "跳过"}.get(la_label, la_label)
            eds_txt = "".join(
                {"ok": "✓", "claimed": "已领", "fail": "✗"}.get(r["status"], r["status"])
                for r in eds_results
            )
            overall_txt = {"ok": "OK", "claimed": "已领过", "fail": "FAIL", "skip": "跳过"}.get(overall, overall)
            append_history(
                f"mt:{username}",
                f"美团[{username}]",
                {
                    "date": today,
                    "time": now_time,
                    "steps": None,
                    "status": "OK" if overall == "ok" else ("FAIL" if overall == "fail" else "OK"),
                    "msg": f"总体:{overall_txt} LA:{la_txt} EDS:{len(eds_results)}渠道({eds_txt})",
                },
            )
        except Exception as e:
            print(f"写美团历史失败: {e}")

    save_result(result)
    print(json.dumps({"ok": True, "users": [u["username"] for u in users],
                      "result": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
