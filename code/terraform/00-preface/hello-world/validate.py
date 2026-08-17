# -*- coding: UTF-8 -*-

import requests, os, re, time, json
from random import randint


# ======================== Defaults ========================
DEFAULT_USER = ""
DEFAULT_PASSWORD = ""
DEFAULT_MIN_STEPS = 9000
DEFAULT_MAX_STEPS = 15000
DEFAULT_STEP_VALUE = 12020
DEFAULT_TIME = "09:00"
DEFAULT_START = "08:00"
DEFAULT_END = "11:00"

MAX_STEPS_LIMIT = 60000  # step upper limit (validated by both frontend and backend)

# push switches (default on; can be overridden at config.json top level)
PUSH_ON_SUCCESS = True  # push on success
PUSH_ON_FAIL = True     # push on fail

# config file (repo root config.json, editable from web UI without git)
CONFIG_FILE = "config.json"


def load_config():
    """Read config.json; return {} on failure. Priority: env > config.json > defaults."""
    global PUSH_ON_SUCCESS, PUSH_ON_FAIL
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
            if isinstance(cfg, dict):
                return cfg
    except Exception:
        pass
    # read push switches from config.json top level (overrides globals)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            _cfg2 = json.load(f)
        if isinstance(_cfg2, dict):
            if "push_on_success" in _cfg2: PUSH_ON_SUCCESS = bool(_cfg2["push_on_success"])
            if "push_on_fail" in _cfg2: PUSH_ON_FAIL = bool(_cfg2["push_on_fail"])
    except Exception:
        pass
    return {}

# Token cache file (/tmp is the only writable dir on FaaS; per-key isolation)
def token_file(key="default"):
    return f"/tmp/token_{key}.txt"

# PushPlus token (WeChat push; supports env MI_PUSHPLUS_TOKEN)
PUSHPLUS_TOKEN = ""

# ServerChan SendKey (WeChat push; supports env MI_SENDKEY)
SERVER_CHAN_SENDKEY = ""


# ======================== Token cache ========================
def logToken(lt, key="default"):
    try:
        with open(token_file(key), "w", encoding="utf-8") as f:
            f.write(lt)
    except Exception:
        pass  # FaaS write failure must not block the flow


def readToken(key="default"):
    try:
        if os.path.isfile(token_file(key)):
            with open(token_file(key), "r", encoding="utf-8") as f:
                lt = f.read().strip()
                if lt:
                    return lt
    except Exception:
        pass
    return False


# ======================== Login ========================
def login(uu, pwd, key="default"):
    PHONE_PATTERN = r"(^(1)\d{10}$)"
    if re.match(PHONE_PATTERN, uu):
        uu = f"+86{uu}"
        third_name = "huami_phone"
    else:
        third_name = "huami"

    headers = {
        "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
        "user-agent": "MiFit/6.12.0 (MCE16; Android 16; Density/1.5)",
        "app_name": "com.xiaomi.hm.health",
    }

    # Stage 1: get code (new zepp.com domain)
    url1 = "https://api-user.zepp.com/registrations/" + uu + "/tokens"
    data1 = f"client_id=HuaMi&country_code=CN&json_response=true&name={uu}&password={pwd}&redirect_uri=https://s3-us-west-2.amazonaws.com/hm-registration/successsignin.html&state=REDIRECTION&token=access"
    res1 = requests.post(url1, data=data1, headers=headers, timeout=15)

    if res1.status_code == 200:
        res1 = res1.json()
        if "access" in res1:
            code = res1["access"]
        else:
            print("------ username or password error, please retry ------")
            return None
    elif res1.status_code == 429:
        print("------ too many requests, please change IP or retry later ------")
        return None
    else:
        print(f"------ Access Code: {res1.status_code}, login failed ------")
        return None

    # Stage 2: exchange code for token (new zepp.com domain)
    url2 = "https://account.zepp.com/v2/client/login"
    data2 = f"app_name=com.xiaomi.hm.health&country_code=CN&code={code}&device_id=02:00:00:00:00:00&device_model=android_phone&app_version=6.12.0&grant_type=access_token&allow_registration=false&source=com.xiaomi.hm.health&third_name={third_name}"
    res2 = requests.post(url2, data=data2, headers=headers, timeout=15)

    if res2.status_code == 200:
        res2 = res2.json()
        logToken(res2["token_info"]["login_token"], key)
        token_info = {
            "user_id": res2["token_info"]["user_id"],
            "app_token": res2["token_info"]["app_token"],
        }
        return token_info
    else:
        print(f"------ Login Code: {res2.status_code}, login failed ------")
        return None


def getToken(lt, key="default"):
    headers = {
        "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
        "user-agent": "MiFit/6.12.0 (MCE16; Android 16; Density/1.5)",
        "app_name": "com.xiaomi.hm.health",
    }

    # Token renewal (new zepp.com domain)
    url1 = f"https://account.zepp.com/v1/client/renew_login_token?login_token={lt}"
    try:
        res1 = requests.get(url1, headers=headers, timeout=15)
        res1 = res1.json()
        if "token_info" in res1:
            logToken(res1["token_info"]["login_token"], key)
    except Exception as e:
        print(f"Token renewal failed: {e}")

    url2 = f"https://account.zepp.com/v1/client/app_tokens?login_token={lt}"
    try:
        res2 = requests.get(url2, headers=headers, timeout=15)
        res2 = res2.json()
        if "token_info" in res2:
            token_info = {
                "user_id": res2["token_info"]["user_id"],
                "app_token": res2["token_info"]["app_token"],
            }
            return token_info
    except Exception as e:
        print(f"App token fetch failed: {e}")

    print("------ Token fetch failed ------")
    return None


# ======================== Timestamp ========================
def get_time():
    try:
        url = "https://acs.m.taobao.com/gw/mtop.common.getTimestamp/"
        headers = {
            "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": "MiFit/6.12.0 (MCE16; Android 16; Density/1.5)",
        }
        res = requests.get(url, headers=headers, timeout=10)
        res = res.json()
        t = res["data"]["t"]
        return t
    except Exception as e:
        print(f"------ timestamp fetch failed: {e} ------")
        # fallback: generate locally
        return str(int(time.time() * 1000))


def send_pushplus(title, content, token=None):
    """
    Push a message via PushPlus to WeChat.
    Uses env MI_PUSHPLUS_TOKEN or the default config when token is empty.
    """
    if token is None:
        token = os.environ.get("MI_PUSHPLUS_TOKEN") or PUSHPLUS_TOKEN
    if not token:
        print("------ PushPlus token not configured, skip push ------")
        return
    try:
        url = "http://www.pushplus.plus/send"
        data = {"token": token, "title": title, "content": content, "type": "markdown"}
        r = requests.post(url, json=data, timeout=10)
        resp = r.json()
        if resp.get("code") == 0:
            print(f"PushPlus推送成功: {title}")
        else:
            print(f"PushPlus推送失败: {resp}")
    except Exception as e:
        print(f"PushPlus推送异常: {e}")


# ======================== Server酱推送 ========================
def send_server_chan(title, content, sendkey=None):
    """
    Push a message via ServerChan to WeChat.
    Uses env MI_SENDKEY or the default config when sendkey is empty.
    """
    if sendkey is None:
        sendkey = os.environ.get("MI_SENDKEY") or SERVER_CHAN_SENDKEY
    if not sendkey:
        print("------ ServerChan sendkey not configured, skip push ------")
        return
    try:
        url = f"https://sctapi.ftqq.com/{sendkey}.send"
        data = {"title": title, "desp": content}
        r = requests.post(url, data=data, timeout=10)
        resp = r.json()
        if resp.get("code") == 0:
            print(f"Server酱推送成功: {title}")
        else:
            print(f"Server酱推送失败: {resp}")
    except Exception as e:
        print(f"Server酱推送异常: {e}")


# ======================== Main logic (single account) ========================
def main(uu, pwd, min_steps=None, max_steps=None, key="default"):
    """Run steps for one account. key isolates the token cache."""
    # priority: args > env > config.json > defaults
    cfg = load_config()
    if not uu:
        uu = os.environ.get("MI_USER") or cfg.get("user") or DEFAULT_USER
    if not pwd:
        pwd = os.environ.get("MI_PASSWORD") or cfg.get("password") or DEFAULT_PASSWORD
    if min_steps is None:
        min_steps = os.environ.get("MI_MIN_STEPS") or cfg.get("min_steps") or DEFAULT_MIN_STEPS
        min_steps = int(min_steps)
    if max_steps is None:
        max_steps = os.environ.get("MI_MAX_STEPS") or cfg.get("max_steps") or DEFAULT_MAX_STEPS
        max_steps = int(max_steps)

    token = None
    relog = readToken(key)

    if relog is False:
        token = login(uu, pwd, key)
    else:
        token = getToken(relog, key)
        if token is None:
            token = login(uu, pwd, key)

    if token is None:
        msg = "------ step submission failed, please check ------"
        print(msg)
        return msg

    timestamp = get_time()
    dateToday = time.strftime("%F")
    steps = str(randint(min_steps, max_steps))

    # data_json template (includes summary / type fields)
    data_json = "%5B%7B%22data_hr%22%3A%22%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F9L%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FVv%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F0v%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F9e%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F0n%5C%2Fa%5C%2F%5C%2F%5C%2FS%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F0b%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F1FK%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FR%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F9PTFFpaf9L%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FR%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F0j%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F9K%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FOv%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2Fzf%5C%2F%5C%2F%5C%2F86%5C%2Fzr%5C%2FOv88%5C%2Fzf%5C%2FPf%5C%2F%5C%2F%5C%2F0v%5C%2FS%5C%2F8%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FSf%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2Fz3%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F0r%5C%2FOv%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FS%5C%2F9L%5C%2Fzb%5C%2FSf9K%5C%2F0v%5C%2FRf9H%5C%2Fzj%5C%2FSf9K%5C%2F0%5C%2F%5C%2FN%5C%2F%5C%2F%5C%2F%5C%2F0D%5C%2FSf83%5C%2Fzr%5C%2FPf9M%5C%2F0v%5C%2FOv9e%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FS%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2Fzv%5C%2F%5C%2Fz7%5C%2FO%5C%2F83%5C%2Fzv%5C%2FN%5C%2F83%5C%2Fzr%5C%2FN%5C%2F86%5C%2Fz%5C%2F%5C%2FNv83%5C%2Fzn%5C%2FXv84%5C%2Fzr%5C%2FPP84%5C%2Fzj%5C%2FN%5C%2F9e%5C%2Fzr%5C%2FN%5C%2F89%5C%2F03%5C%2FP%5C%2F89%5C%2Fz3%5C%2FQ%5C%2F9N%5C%2F0v%5C%2FTv9C%5C%2F0H%5C%2FOf9D%5C%2Fzz%5C%2FOf88%5C%2Fz%5C%2F%5C%2FPP9A%5C%2Fzr%5C%2FN%5C%2F86%5C%2Fzz%5C%2FNv87%5C%2F0D%5C%2FOv84%5C%2F0v%5C%2FO%5C%2F84%5C%2Fzf%5C%2FMP83%5C%2FzH%5C%2FNv83%5C%2Fzf%5C%2FN%5C%2F84%5C%2Fzf%5C%2FOf82%5C%2Fzf%5C%2FOP83%5C%2Fzb%5C%2FMv81%5C%2FzX%5C%2FR%5C%2F9L%5C%2F0v%5C%2FO%5C%2F9I%5C%2F0T%5C%2FS%5C%2F9A%5C%2Fzn%5C%2FPf89%5C%2Fzn%5C%2FNf9K%5C%2F07%5C%2FN%5C%2F83%5C%2Fzn%5C%2FNv83%5C%2Fzv%5C%2FO%5C%2F9A%5C%2F0H%5C%2FOf8%5C%2F%5C%2Fzj%5C%2FPP83%5C%2Fzj%5C%2FS%5C%2F87%5C%2Fzj%5C%2FNv84%5C%2Fzf%5C%2FOf83%5C%2Fzf%5C%2FOf83%5C%2Fzb%5C%2FNv9L%5C%2Fzj%5C%2FNv82%5C%2Fzb%5C%2FN%5C%2F85%5C%2Fzf%5C%2FN%5C%2F9J%5C%2Fzf%5C%2FNv83%5C%2Fzj%5C%2FNv84%5C%2F0r%5C%2FSv83%5C%2Fzf%5C%2FMP%5C%2F%5C%2F%5C%2Fzb%5C%2FMv82%5C%2Fzb%5C%2FOf85%5C%2Fz7%5C%2FNv8%5C%2F%5C%2F0r%5C%2FS%5C%2F85%5C%2F0H%5C%2FQP9B%5C%2F0D%5C%2FNf89%5C%2Fzj%5C%2FOv83%5C%2Fzv%5C%2FNv8%5C%2F%5C%2F0f%5C%2FSv9O%5C%2F0ZeXv%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F1X%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F9B%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2FTP%5C%2F%5C%2F%5C%2F1b%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F0%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F9N%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2F%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%5C%2Fv7%2B%22%2C%22date%22%3A%222025-08-17%22%2C%22data%22%3A%5B%7B%22start%22%3A0%2C%22stop%22%3A1439%2C%22value%22%3A%22UA8AUBQAUAwAUBoAUAEAYCcAUBkAUB4AUBgAUCAAUAEAUBkAUAwAYAsAYB8AYB0AYBgAYCoAYBgAYB4AUCcAUBsAUB8AUBwAUBIAYBkAYB8AUBoAUBMAUCEAUCIAYBYAUBwAUCAAUBgAUCAAUBcAYBsAYCUAATIPYD0KECQAYDMAYB0AYAsAYCAAYDwAYCIAYB0AYBcAYCQAYB0AYBAAYCMAYAoAYCIAYCEAYCYAYBsAYBUAYAYAYCIAYCMAUB0AUCAAUBYAUCoAUBEAUC8AUB0AUBYAUDMAUDoAUBkAUC0AUBQAUBwAUA0AUBsAUAoAUCEAUBYAUAwAUB4AUAwAUCcAUCYAUCwKYDUAAUUlEC8IYEMAYEgAYDoAYBAAUAMAUBkAWgAAWgAAWgAAWgAAWgAAUAgAWgAAUBAAUAQAUA4AUA8AUAkAUAIAUAYAUAcAUAIAWgAAUAQAUAkAUAEAUBkAUCUAWgAAUAYAUBEAWgAAUBYAWgAAUAYAWgAAWgAAWgAAWgAAUBcAUAcAWgAAUBUAUAoAUAIAWgAAUAQAUAYAUCgAWgAAUAgAWgAAWgAAUAwAWwAAXCMAUBQAWwAAUAIAWgAAWgAAWgAAWgAAWgAAWgAAWgAAWgAAWREAWQIAUAMAWSEAUDoAUDIAUB8AUCEAUC4AXB4AUA4AWgAAUBIAUA8AUBAAUCUAUCIAUAMAUAEAUAsAUAMAUCwAUBYAWgAAWgAAWgAAWgAAWgAAWgAAUAYAWgAAWgAAWgAAUAYAWwAAWgAAUAYAXAQAUAMAUBsAUBcAUCAAWwAAWgAAWgAAWgAAWgAAUBgAUB4AWgAAUAcAUAwAWQIAWQkAUAEAUAIAWgAAUAoAWgAAUAYAUB0AWgAAWgAAUAkAWgAAWSwAUBIAWgAAUC4AWSYAWgAAUAYAUAoAUAkAUAIAUAcAWgAAUAEAUBEAUBgAUBcAWRYAUA0AWSgAUB4AUDQAUBoAXA4AUA8AUBwAUA8AUA4AUA4AWgAAUAIAUCMAWgAAUCwAUBgAUAYAUAAAUAAAUAAAUAAAUAAAUAAAUAAAUAAAUAAAWwAAUAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAeSEAeQ8AcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcBcAcAAAcAAAcCYOcBUAUAAAUAAAUAAAUAAAUAUAUAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcCgAeQAAcAAAcAAAcAAAcAAAcAAAcAYAcAAAcBgAeQAAcAAAcAAAegAAegAAcAAAcAcAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcCkAeQAAcAcAcAAAcAAAcAwAcAAAcAAAcAIAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcCIAeQAAcAAAcAAAcAAAcAAAcAAAeRwAeQAAWgAAUAAAUAAAUAAAUAAAUAAAcAAAcAAAcBoAeScAeQAAegAAcBkAeQAAUAAAUAAAUAAAUAAAUAAAUAAAcAAAcAAAcAAAcAAAcAAAcAAAegAAegAAcAAAcAAAcBgAeQAAcAAAcAAAcAAAcAAAcAAAcAkAegAAegAAcAcAcAAAcAcAcAAAcAAAcAAAcAAAcA8AeQAAcAAAcAAAeRQAcAwAUAAAUAAAUAAAUAAAUAAAUAAAcAAAcBEAcA0AcAAAWQsAUAAAUAAAUAAAUAAAUAAAcAAAcAoAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAYAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcBYAegAAcAAAcAAAegAAcAcAcAAAcAAAcAAAcAAAcAAAeRkAegAAegAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAEAcAAAcAAAcAAAcAUAcAQAcAAAcBIAeQAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcBsAcAAAcAAAcBcAeQAAUAAAUAAAUAAAUAAAUAAAUBQAcBYAUAAAUAAAUAoAWRYAWTQAWQAAUAAAUAAAUAAAcAAAcAAAcAAAcAAAcAAAcAMAcAAAcAQAcAAAcAAAcAAAcDMAeSIAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcAAAcBQAeQwAcAAAcAAAcAAAcAMAcAAAeSoAcA8AcDMAcAYAeQoAcAwAcFQAcEMAeVIAaTYAbBcNYAsAYBIAYAIAYAIAYBUAYCwAYBMAYDYAYCkAYDcAUCoAUCcAUAUAUBAAWgAAYBoAYBcAYCgAUAMAUAYAUBYAUA4AUBgAUAgAUAgAUAsAUAsAUA4AUAMAUAYAUAQAUBIAASsSUDAAUDAAUBAAYAYAUBAAUAUAUCAAUBoAUCAAUBAAUAoAYAIAUAQAUAgAUCcAUAsAUCIAUCUAUAoAUA4AUB8AUBkAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAAfgAA%22%2C%22tz%22%3A32%2C%22did%22%3A%22DA932FFFFE8816E7%22%2C%22src%22%3A24%7D%5D%2C%22summary%22%3A%22%7B%5C%22v%5C%22%3A6%2C%5C%22slp%5C%22%3A%7B%5C%22st%5C%22%3A1755407692%2C%5C%22ed%5C%22%3A1755407692%2C%5C%22dp%5C%22%3A0%2C%5C%22lt%5C%22%3A0%2C%5C%22wk%5C%22%3A0%2C%5C%22usrSt%5C%22%3A-1440%2C%5C%22usrEd%5C%22%3A-1440%2C%5C%22wc%5C%22%3A0%2C%5C%22is%5C%22%3A0%2C%5C%22lb%5C%22%3A0%2C%5C%22to%5C%22%3A0%2C%5C%22dt%5C%22%3A0%2C%5C%22rhr%5C%22%3A0%2C%5C%22ss%5C%22%3A0%7D%2C%5C%22stp%5C%22%3A%7B%5C%22ttl%5C%22%3A17760%2C%5C%22dis%5C%22%3A10627%2C%5C%22cal%5C%22%3A510%2C%5C%22wk%5C%22%3A41%2C%5C%22rn%5C%22%3A50%2C%5C%22runDist%5C%22%3A7654%2C%5C%22runCal%5C%22%3A397%2C%5C%22stage%5C%22%3A%5B%7B%5C%22start%5C%22%3A327%2C%5C%22stop%5C%22%3A341%2C%5C%22mode%5C%22%3A1%2C%5C%22dis%5C%22%3A481%2C%5C%22cal%5C%22%3A13%2C%5C%22step%5C%22%3A680%7D%2C%7B%5C%22start%5C%22%3A342%2C%5C%22stop%5C%22%3A367%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A2295%2C%5C%22cal%5C%22%3A95%2C%5C%22step%5C%22%3A2874%7D%2C%7B%5C%22start%5C%22%3A368%2C%5C%22stop%5C%22%3A377%2C%5C%22mode%5C%22%3A4%2C%5C%22dis%5C%22%3A1592%2C%5C%22cal%5C%22%3A88%2C%5C%22step%5C%22%3A1664%7D%2C%7B%5C%22start%5C%22%3A378%2C%5C%22stop%5C%22%3A386%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A1072%2C%5C%22cal%5C%22%3A51%2C%5C%22step%5C%22%3A1245%7D%2C%7B%5C%22start%5C%22%3A387%2C%5C%22stop%5C%22%3A393%2C%5C%22mode%5C%22%3A4%2C%5C%22dis%5C%22%3A1036%2C%5C%22cal%5C%22%3A57%2C%5C%22step%5C%22%3A1124%7D%2C%7B%5C%22start%5C%22%3A394%2C%5C%22stop%5C%22%3A398%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A488%2C%5C%22cal%5C%22%3A19%2C%5C%22step%5C%22%3A607%7D%2C%7B%5C%22start%5C%22%3A399%2C%5C%22stop%5C%22%3A414%2C%5C%22mode%5C%22%3A4%2C%5C%22dis%5C%22%3A2220%2C%5C%22cal%5C%22%3A120%2C%5C%22step%5C%22%3A2371%7D%2C%7B%5C%22start%5C%22%3A415%2C%5C%22stop%5C%22%3A427%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A1268%2C%5C%22cal%5C%22%3A59%2C%5C%22step%5C%22%3A1489%7D%2C%7B%5C%22start%5C%22%3A428%2C%5C%22stop%5C%22%3A433%2C%5C%22mode%5C%22%3A1%2C%5C%22dis%5C%22%3A152%2C%5C%22cal%5C%22%3A4%2C%5C%22step%5C%22%3A238%7D%2C%7B%5C%22start%5C%22%3A434%2C%5C%22stop%5C%22%3A444%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A2295%2C%5C%22cal%5C%22%3A95%2C%5C%22step%5C%22%3A2874%7D%2C%7B%5C%22start%5C%22%3A445%2C%5C%22stop%5C%22%3A455%2C%5C%22mode%5C%22%3A4%2C%5C%22dis%5C%22%3A1592%2C%5C%22cal%5C%22%3A88%2C%5C%22step%5C%22%3A1664%7D%2C%7B%5C%22start%5C%22%3A456%2C%5C%22stop%5C%22%3A466%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A1072%2C%5C%22cal%5C%22%3A51%2C%5C%22step%5C%22%3A1245%7D%2C%7B%5C%22start%5C%22%3A467%2C%5C%22stop%5C%22%3A477%2C%5C%22mode%5C%22%3A4%2C%5C%22dis%5C%22%3A1036%2C%5C%22cal%5C%22%3A57%2C%5C%22step%5C%22%3A1124%7D%2C%7B%5C%22start%5C%22%3A478%2C%5C%22stop%5C%22%3A488%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A488%2C%5C%22cal%5C%22%3A19%2C%5C%22step%5C%22%3A607%7D%2C%7B%5C%22start%5C%22%3A489%2C%5C%22stop%5C%22%3A499%2C%5C%22mode%5C%22%3A4%2C%5C%22dis%5C%22%3A2220%2C%5C%22cal%5C%22%3A120%2C%5C%22step%5C%22%3A2371%7D%2C%7B%5C%22start%5C%22%3A500%2C%5C%22stop%5C%22%3A511%2C%5C%22mode%5C%22%3A3%2C%5C%22dis%5C%22%3A1268%2C%5C%22cal%5C%22%3A59%2C%5C%22step%5C%22%3A1489%7D%2C%7B%5C%22start%5C%22%3A512%2C%5C%22stop%5C%22%3A522%2C%5C%22mode%5C%22%3A1%2C%5C%22dis%5C%22%3A152%2C%5C%22cal%5C%22%3A4%2C%5C%22step%5C%22%3A238%7D%5D%7D%2C%5C%22goal%5C%22%3A8000%2C%5C%22tz%5C%22%3A%5C%2228800%5C%22%7D%22%2C%22source%22%3A24%2C%22type%22%3A0%7D%5D"
    data_json = data_json.replace('2025-08-17', dateToday).replace('17760', steps)

    headers0 = {
        "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
        "user-agent": "MiFit/6.12.0 (MCE16; Android 16; Density/1.5)",
        "app_name": "com.xiaomi.hm.health",
        "apptoken": token["app_token"],
    }
    url0 = f"https://api-mifit-cn.huami.com/v1/data/band_data.json?t={timestamp}"
    data0 = f"userid={token['user_id']}&last_sync_data_time=1628256960&device_type=0&last_deviceid=C4BDB6FFFE2BCA4C&data_json={data_json}"
    res0 = requests.post(url0, data=data0, headers=headers0, timeout=15)

    res0 = res0.json()
    step_code = res0.get("code", -1)
    step_msg = res0.get("message", "unknown")

    # check success/failure
    if step_msg == "success" or step_code == 0:
        status = "refreshed ok"
    else:
        status = f"refresh failed (code={step_code})"

    # build push content
    push_title = "Steps refreshed"
    push_content = f"""今日步数：{steps}

状态：{status}
服务器返回：{json.dumps(res0, ensure_ascii=False)}"""

    # send PushPlus push (only on success per switch)
    if PUSH_ON_SUCCESS:
        send_pushplus(push_title, push_content)

    # send ServerChan push (only on success per switch)
    if PUSH_ON_SUCCESS:
        send_server_chan(push_title, push_content)

    result = f"account: {uu}\nsteps: {steps}\n{res0}\n"
    print(result)
    return result


# ======================== Multi-account scheduler ========================
import datetime

LAST_RUN_FILE = "last_run.json"  # last run per account, prevents duplicate random-mode runs
RUN_HISTORY_FILE = "run_history.json"  # run history (keeps recent N entries)
HISTORY_LIMIT = 200  # max history entries per account


def load_last_run():
    try:
        with open(LAST_RUN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                # legacy format compat: {"key": "2026-08-07"} -> {"key": {"date": ...}}
                for k, v in data.items():
                    if isinstance(v, str):
                        data[k] = {"date": v, "time": "", "steps": None, "status": "OK", "msg": ""}
                return data
    except Exception:
        pass
    return {}


def save_last_run(data):
    """Write back last_run.json (committed to repo via Actions token)."""
    try:
        with open(LAST_RUN_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        # try to commit back to repo (Actions env provides GITHUB_TOKEN)
        import subprocess
        subprocess.run(["git", "add", LAST_RUN_FILE, RUN_HISTORY_FILE], check=False, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "chore: update results", "--no-edit"],
            check=False, capture_output=True,
        )
        subprocess.run(["git", "push"], check=False, capture_output=True)
    except Exception as e:
        print(f"last_run 保存失败: {e}")


def load_history():
    """Load run history {key: [rec, ...]} (newest first)."""
    try:
        with open(RUN_HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def append_history(key, name, rec):
    """Append a history record (grouped by account, newest first, truncated).
    Only writes the file without committing - save_last_run commits once to avoid push races.
    """
    try:
        hist = load_history()
        entry = dict(rec)
        entry["name"] = name or key
        lst = hist.get(key, [])
        if not isinstance(lst, list):
            lst = []
        lst.insert(0, entry)
        hist[key] = lst[:HISTORY_LIMIT]
        with open(RUN_HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(hist, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"历史保存失败: {e}")


def parse_hhmm(s):
    """Parse HH:MM into (hour, minute); return None on failure."""
    try:
        h, m = str(s).strip().split(":")
        return int(h), int(m)
    except Exception:
        return None


BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))

def beijing_now():
    """Current Beijing time (Actions runner defaults to UTC; explicit +8).
    Test compat: falls back to no-arg call when now() is mocked without args.
    """
    try:
        return datetime.datetime.now(BEIJING_TZ)
    except TypeError:
        # 测试 mock: now() 无参
        return datetime.datetime.now()


def should_run_now(acct, now=None):
    """Whether the account should run now (schedule logic).
    mode=fixed: current HH:MM == time
    mode=random: current time within [start, end] (inclusive)
    """
    now = now or beijing_now()
    cur = (now.hour, now.minute)
    mode = acct.get("mode", "fixed")
    if mode == "random":
        s = parse_hhmm(acct.get("start"))
        e = parse_hhmm(acct.get("end"))
        if s and e:
            return s <= cur <= e
        return False
    # default: fixed
    t = parse_hhmm(acct.get("time", ""))
    if t:
        return cur == t
    return False


def get_account_key(acct):
    """Unique account key (for token cache and last_run records)."""
    return acct.get("id") or acct.get("user", "default").replace("@", "_").replace(".", "_")


def resolve_steps(acct):
    """Resolve the account step settings.
    step_mode=fixed: fixed steps step_value
    step_mode=range: random within step_min~step_max
    Returns (min_steps, max_steps) for main().
    """
    step_mode = acct.get("step_mode", "range")
    if step_mode == "fixed":
        v = int(acct.get("step_value") or DEFAULT_STEP_VALUE)
        return v, v
    # range mode
    mn = int(acct.get("step_min") or DEFAULT_MIN_STEPS)
    mx = int(acct.get("step_max") or DEFAULT_MAX_STEPS)
    if mn > mx:
        mn, mx = mx, mn
    return mn, mx


def validate_steps(mn, mx):
    """Validate step count; return error message if over 60000, else None."""
    if mn > mx:
        mn, mx = mx, mn  # lenient: auto swap
    if mn > MAX_STEPS_LIMIT or mx > MAX_STEPS_LIMIT:
        return f"步数超出上限（最大 {MAX_STEPS_LIMIT}）: {mn}~{mx}"
    if mn < 0 or mx < 0:
        return f"步数不能为负数: {mn}~{mx}"
    return None


def run_account(acct, force=False, min_steps=None, max_steps=None):
    """Run steps for one account. force=True ignores the time check (web instant run).
    Returns (ok, message, steps).
    """
    user = acct.get("user", "")
    pwd = acct.get("password", "")
    if not user or not pwd:
        return False, f"account {acct.get('id', '?')} missing credentials", None
    if acct.get("enabled", True) is False and not force:
        return False, f"account {acct.get('id', '?')} disabled", None

    key = get_account_key(acct)
    try:
        msg = main(user, pwd, min_steps=min_steps, max_steps=max_steps, key=key)
        steps = None
        # extract steps from the returned message
        m = re.search(r"steps[:：]\s*(\d+)", msg)
        if m:
            steps = int(m.group(1))
        return True, msg, steps
    except Exception as e:
        return False, f"account {acct.get('id', '?')} failed: {e}", None


def run_scheduler(force_account_id=None, min_steps=None, max_steps=None):
    """Multi-account scheduler entry.
    - Scheduled: iterate accounts, run when time matches (random mode dedup via last_run)
    - Web instant: force_account_id runs that account regardless of time
    Returns a result string.
    """
    cfg = load_config()
    # compat: multi-user {users, accounts:[{username,...}]} or legacy {accounts:[...]}
    accounts = cfg.get("accounts", [])
    if not isinstance(accounts, list) or not accounts:
        return "no accounts configured in config.json"

    now = beijing_now()
    today = now.strftime("%F")
    last_run = load_last_run()
    results = []
    changed = False

    for acct in accounts:
        key = get_account_key(acct)
        # per-account step settings (no globals)
        acct_min, acct_max = resolve_steps(acct)
        step_err = validate_steps(acct_min, acct_max)
        if step_err:
            results.append(f"[skip] {acct.get('user', '?')}: {step_err}")
            continue

        if force_account_id is not None:
            # instant run for the specified account
            if str(acct.get("id")) != str(force_account_id) and key != force_account_id:
                continue
            ok, msg, steps = run_account(acct, force=True, min_steps=acct_min, max_steps=acct_max)
            results.append(f"[instant] {acct.get('user')}: {'OK' if ok else 'FAIL'}")
            rec = {
                "date": today,
                "time": now.strftime("%H:%M"),
                "steps": steps,
                "status": "OK" if ok else "FAIL",
                "msg": (msg or "")[:200],
            }
            last_run[key] = rec
            append_history(key, acct.get("name") or acct.get("user"), rec)
            changed = True
            if not ok:
                results.append(f"   {msg}")
            continue

        # scheduled mode
        if acct.get("enabled", True) is False:
            continue
        mode = acct.get("mode", "fixed")
        if not should_run_now(acct, now):
            continue

        # random-mode dedup: skip if already run today
        if mode == "random" and (last_run.get(key) == today or (isinstance(last_run.get(key), dict) and last_run.get(key).get("date") == today)):
            results.append(f"[skip] {acct.get('user')} already run today")
            continue

        ok, msg, steps = run_account(acct, force=False, min_steps=acct_min, max_steps=acct_max)
        results.append(f"[scheduled] {acct.get('user')} ({acct.get('mode','fixed')}): {'OK' if ok else 'FAIL'}")
        rec = {
            "date": today,
            "time": now.strftime("%H:%M"),
            "steps": steps,
            "status": "OK" if ok else "FAIL",
            "msg": (msg or "")[:200],
        }
        last_run[key] = rec
        append_history(key, acct.get("name") or acct.get("user"), rec)
        changed = True
        if not ok:
            results.append(f"   {msg}")

    if changed:
        save_last_run(last_run)

    return "\n".join(results) if results else "no accounts need to run now"


# ======================== Aliyun FC entry ========================
def main_handler(event, context):
    """
    Aliyun Function Compute (FC) entry.
    Two modes:
    1. Multi-account scheduler (config.json accounts) - default
    2. Single-account compat (event carries user/password)

    event example (scheduler mode needs no args):
    {
        "force_account_id": "a1",   # optional: run one account instantly
        "min_steps": 17760,          # optional: override step range
        "max_steps": 23659
    }
    """
    force_id = None
    min_steps = None
    max_steps = None
    if isinstance(event, dict):
        force_id = event.get("force_account_id")
        min_steps = event.get("min_steps") or event.get("minSteps")
        max_steps = event.get("max_steps") or event.get("maxSteps")
    elif isinstance(event, str) and event:
        try:
            params = json.loads(event)
            force_id = params.get("force_account_id")
            min_steps = params.get("min_steps") or params.get("minSteps")
            max_steps = params.get("max_steps") or params.get("maxSteps")
        except Exception:
            pass

    # single-account compat: event carries credentials directly (legacy)
    if isinstance(event, dict) and (event.get("user") or event.get("password")):
        user = event.get("user") or os.environ.get("MI_USER") or DEFAULT_USER
        password = event.get("password") or os.environ.get("MI_PASSWORD") or DEFAULT_PASSWORD
        if min_steps is not None:
            min_steps = int(min_steps)
        else:
            min_steps = DEFAULT_MIN_STEPS
        if max_steps is not None:
            max_steps = int(max_steps)
        else:
            max_steps = DEFAULT_MAX_STEPS
        return main(user, password, min_steps, max_steps)

    # multi-account scheduler mode
    return run_scheduler(force_account_id=force_id, min_steps=min_steps, max_steps=max_steps)


# ======================== Local entry ========================
if __name__ == "__main__":
    import sys
    # CLI: python validate.py [force_account_id]
    force_id = sys.argv[1] if len(sys.argv) > 1 else None
    min_steps = int(os.environ.get("MI_MIN_STEPS")) if os.environ.get("MI_MIN_STEPS") else None
    max_steps = int(os.environ.get("MI_MAX_STEPS")) if os.environ.get("MI_MAX_STEPS") else None

    # scheduler if config.json has accounts; otherwise single account
    cfg = load_config()
    if cfg.get("accounts"):
        print(run_scheduler(force_account_id=force_id, min_steps=min_steps, max_steps=max_steps))
    else:
        user = os.environ.get("MI_USER") or cfg.get("user") or DEFAULT_USER
        password = os.environ.get("MI_PASSWORD") or cfg.get("password") or DEFAULT_PASSWORD
        if min_steps is None:
            min_steps = int(os.environ.get("MI_MIN_STEPS")) if os.environ.get("MI_MIN_STEPS") else DEFAULT_MIN_STEPS
        if max_steps is None:
            max_steps = int(os.environ.get("MI_MAX_STEPS")) if os.environ.get("MI_MAX_STEPS") else DEFAULT_MAX_STEPS
        main(user, password, min_steps, max_steps)
