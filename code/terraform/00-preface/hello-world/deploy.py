#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deployment helper for the hello-world example.

Reads configuration from config.json (generated from environment by
inject_config.py) and performs the deploy/verify steps. Results are
written to a result file that a separate CI job publishes.
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import httpx

# Beijing time (Actions runner defaults to UTC; explicit +8, same as validate.py)
BEIJING_TZ = timezone(timedelta(hours=8))


def beijing_now():
    """Current Beijing time (compatible with test mocks: no-arg now())."""
    try:
        return datetime.now(BEIJING_TZ)
    except TypeError:
        return datetime.now()

# Reuse run-history mechanism from validate.py (same repo on CI)
try:
    from validate import load_history, append_history
except Exception:
    def load_history():
        return {}

    def append_history(key, name, rec):
        """Fallback: local file only (when validate.py is unavailable)."""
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


# Channel list comes from config.json (injected from secrets); no defaults in code.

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
    """Claim one EDS channel. Returns (code, status, msg, coupons)."""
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
        # Successful responses carry the coupon list (even when already claimed)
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
        # 301=already claimed today, 200/0=success (possibly duplicate)
        if status == 301 or code == 1014:
            return code, "claimed", "today already claimed", coupons
        if code == 0:
            return code, "ok", "claimed ok", coupons
        return code, "fail", data.get("message", "unknown"), coupons
    except Exception as e:
        return -1, "fail", str(e), coupons


def _fen_to_yuan(v):
    """LA amount is in fen; convert to yuan for display (8900 -> 89, 8850 -> 88.5)."""
    try:
        f = int(float(v)) / 100.0
        return str(int(f)) if f == int(f) else str(f)
    except (TypeError, ValueError):
        return str(v)


# 备用领券通道 (2026-12-04): Tabbit 内置插件「薅羊毛」同款端点。
# 实测该端点不需要 mtgsig 风控签名(无签名也返回正常业务码),故可在服务端调用。
TABBIT_AI_SCENE = "5a38dc8b7f17f76b9644b78abb41f0bc"
TABBIT_ISSUE_PATH = "/fulishemini/couponActivity/sendCouponTabbit"


def claim_la_tabbit(la_token):
    """备用通道: sendCouponTabbit。仅在主通道失败时调用。"""
    if not la_token:
        return None, "skip", "no token", 0, []
    payload = {"token": la_token, "aiScene": TABBIT_AI_SCENE, "version": 2}
    try:
        r = httpx.post(LA_BASE + TABBIT_ISSUE_PATH, json=payload, timeout=20,
                       headers={"User-Agent": UA, "Content-Type": "application/json",
                                "X-Requested-With": "XMLHttpRequest"})
        data = r.json()
        code = data.get("code")
        if code == 1014:
            return code, "claimed", "today already claimed (tabbit)", 0, []
        if code == 200:
            raw = data.get("data", {}).get("couponList") or []
            coupons = []
            for c in raw:
                try:
                    coupons.append({
                        "name": c.get("couponName") or c.get("name") or "",
                        "discount": _fen_to_yuan(c.get("couponValue")),
                        "price_limit": _fen_to_yuan(c.get("priceLimit")),
                        "status": c.get("status"),
                        "end": c.get("couponEndTime") or c.get("endTime"),
                    })
                except Exception:
                    pass
            return code, "ok", f"tabbit got {len(coupons)}", len(coupons), coupons
        return code, "fail", data.get("msg", "unknown"), 0, []
    except Exception as e:
        return -1, "fail", str(e), 0, []


def claim_la(la_token):
    """LA claim (pure API). Returns (code, status, msg, count, coupons)."""
    if not la_token:
        return None, "skip", "no token", 0, []
    payload = {"token": la_token, "aiScene": LA_AI_SCENE, "version": 2}
    try:
        r = httpx.post(LA_BASE + LA_ISSUE_PATH, json=payload, timeout=20,
                       headers={"User-Agent": UA, "Content-Type": "application/json",
                                "X-Requested-With": "XMLHttpRequest"})
        data = r.json()
        code = data.get("code")
        if code == 1014:
            return code, "claimed", "today already claimed", 0, []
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
            return code, "ok", f"claimed ok ({len(coupons)} coupons)", len(coupons), coupons
        if code == 1004:
            return code, "fail", "not logged in", 0, []
        return code, "fail", data.get("msg", data.get("message", "unknown")), 0, []
    except Exception as e:
        return -1, "fail", str(e), 0, []


def main():
    cfg = load_config()
    mt = cfg.get("meituan", {})
    users = mt.get("users", [])
    channels = mt.get("channels", [])
    if not users:
        print(json.dumps({"ok": False, "error": "no users configured"}))
        return

    result = load_result()
    _bj = beijing_now()
    today = _bj.strftime("%Y-%m-%d")
    now_time = _bj.strftime("%H:%M")

    # 时段门控 (2026-12-03): 只在该窗口内领券,避免每小时空跑把当天次数耗掉。
    _mt_cfg = {}
    try:
        if os.path.exists("config.json"):
            with open("config.json", encoding="utf-8") as _f:
                _mt_cfg = (json.load(_f) or {}).get("meituan") or {}
    except Exception:
        _mt_cfg = {}
    # 环境变量优先(便于不改 secret 就调整时段),其次读 config.json
    _ct = str(os.environ.get("CLAIM_TIME") or _mt_cfg.get("claim_time") or "").strip()
    try:
        _cw = int(_mt_cfg.get("claim_window") or 30)
    except (TypeError, ValueError):
        _cw = 30
    if _ct and ":" in _ct:
        try:
            _th, _tm = _ct.split(":")[:2]
            _target = int(_th) * 60 + int(_tm)
            _cur = _bj.hour * 60 + _bj.minute
            _diff = abs(_cur - _target)
            _diff = min(_diff, 1440 - _diff)  # 跨零点环绕: 23:50 与 00:12 只差 22 分钟
            if _diff > _cw:
                print(json.dumps({
                    "ok": True, "skipped": "outside claim window",
                    "claim_time": _ct, "claim_window": _cw,
                    "now": now_time, "diff_min": _diff,
                }, ensure_ascii=False))
                return
        except Exception as _e:
            print(f"claim window parse failed: {_e}")

    # CLI filter: --user <name> only runs one user; --channel la|eds|all filters channels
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

        # EDS channels
        eds_results = []
        if run_eds:
            eds_valid = False
            if eds_token:
                eds_valid = verify_eds_token(eds_token)
                if not eds_valid:
                    eds_results.append({"channel": "EDS", "code": 20005,
                                        "status": "fail", "msg": "token invalid"})
            if eds_valid:
                for ch in channels:
                    code, status, msg, coupons = claim_eds_channel(eds_token, phone_masked, ch, date_str)
                    rec = {"channel": ch["name"], "code": code,
                           "status": status, "msg": msg}
                    if coupons:
                        rec["coupons"] = coupons
                    else:
                        # Anti-overwrite: when already claimed (301) the API returns no
                        # coupon list, so inherit today's earlier successful list.
                        _prev = result.get(username) or {}
                        if _prev.get("date") == today:
                            for _pe in _prev.get("eds") or []:
                                if _pe.get("channel") == ch["name"] and _pe.get("coupons"):
                                    rec["coupons"] = _pe["coupons"]
                                    rec["msg"] = f"{msg} (list kept from {_prev.get('time')})"
                                    break
                    eds_results.append(rec)

        # LA channel
        # 熔断(2026-12-04): 连续 LA_AUTH_MAX_FAILS 次鉴权失败后不再尝试,
        # 直到 la_token_updated 变化(用户重新登录换了凭证)才自动恢复。
        LA_AUTH_MAX_FAILS = 3
        _prev_u = result.get(username) or {}
        _cur_sig = str(u.get("la_token_updated") or "")
        _prev_sig = str(_prev_u.get("la_token_sig") or "")
        _prev_fails = int(_prev_u.get("la_fail_count") or 0)
        if _prev_sig and _prev_sig != _cur_sig:
            _prev_fails = 0  # 凭证已更换,重置计数
        _new_fails = _prev_fails
        la_res = {"code": None, "status": "skip", "msg": "not triggered", "count": 0}
        if run_la and _prev_fails >= LA_AUTH_MAX_FAILS:
            la_res = {"code": None, "status": "skip",
                      "msg": f"auth failed {_prev_fails}x, waiting for re-login"}
        elif run_la:
            la_code, la_status, la_msg, la_count, la_coupons = claim_la(la_token)
            la_res = {"code": la_code, "status": la_status, "msg": la_msg, "count": la_count, "coupons": la_coupons}
            # 主通道失败时,用 Tabbit 同款端点再试一次(不同 aiScene,可能命中不同活动)
            if la_status == "fail":
                _t_code, _t_status, _t_msg, _t_count, _t_coupons = claim_la_tabbit(la_token)
                if _t_status in ("ok", "claimed"):
                    la_code, la_status, la_msg = _t_code, _t_status, _t_msg
                    la_count, la_coupons = _t_count, _t_coupons
                    la_res = {"code": la_code, "status": la_status, "msg": _t_msg + " [fallback:tabbit]",
                              "count": la_count, "coupons": la_coupons}
            # Anti-overwrite: 1014 (already claimed) returns no coupon list, inherit
            # earlier successful list (chain-safe: also works when the stored code
            # was already overwritten to 1014 by a previous run).
            if la_code == 1014 and not la_coupons:
                _prev = result.get(username) or {}
                _prev_la = _prev.get("la") or {}
                if _prev.get("date") == today and _prev_la.get("coupons"):
                    la_res["coupons"] = _prev_la["coupons"]
                    la_res["count"] = _prev_la.get("count", len(_prev_la["coupons"]))
                    la_res["msg"] = f"{la_msg} (list kept from {_prev.get('time')})"
            # 熔断计数: 鉴权失败累加; 领到或已领清零; 其余保持
            if la_status == "fail" and (la_code == 401 or "重新登录" in str(la_msg) or "token" in str(la_msg).lower()):
                _new_fails = _prev_fails + 1
            elif la_status in ("ok", "claimed"):
                _new_fails = 0

        # Overall status (only over triggered channels)
        statuses = [r["status"] for r in eds_results] + ([la_res["status"]] if run_la else [])
        if "fail" in statuses:
            overall = "fail"
        elif "ok" in statuses:
            overall = "ok"
        elif any(s != "skip" for s in statuses):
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
            "la_fail_count": _new_fails,
            "la_token_sig": _cur_sig,
        }

        # Append run history (reuses validate.py's run_history.json, shown by frontend)
        try:
            la_label = la_res.get("status")
            la_txt = {"ok": "got", "claimed": "claimed", "fail": "fail", "skip": "skip"}.get(la_label, la_label)
            eds_txt = "".join(
                {"ok": "v", "claimed": "c", "fail": "x"}.get(r["status"], r["status"])
                for r in eds_results
            )
            overall_txt = {"ok": "OK", "claimed": "claimed", "fail": "FAIL", "skip": "skip"}.get(overall, overall)
            append_history(
                f"mt:{username}",
                f"user[{username}]",
                {
                    "date": today,
                    "time": now_time,
                    "steps": None,
                    "status": "OK" if overall == "ok" else ("FAIL" if overall == "fail" else "OK"),
                    "msg": f"overall:{overall_txt} LA:{la_txt} EDS:{len(eds_results)}ch({eds_txt})",
                },
            )
        except Exception as e:
            print(f"history write failed: {e}")

    save_result(result)
    print(json.dumps({"ok": True, "users": [u["username"] for u in users],
                      "result": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
