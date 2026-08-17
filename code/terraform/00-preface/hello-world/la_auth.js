#!/usr/bin/env node
/**
 * LA (Living Assistant) 扫码认证脚本 - 可在 GitHub Actions 运行
 * 
 * 用法:
 *   node la_auth.js get-code           # 生成二维码链接, 写 la_session.json + 输出 shortLink
 *   node la_auth.js check [--timeout N]  # 轮询 check, 拿 token 写 config.json (meituan.users[].la_token)
 *   node la_auth.js status             # 查看当前 session 状态
 * 
 * 流程: get-code → 前端显示二维码 → 用户扫码 → check 轮询 → token 写入 config.json
 */
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

// 直接用 vendor cliguard.js 签名（仓库内自带）
const cliguard = require('./vendor/cliguard.js');

const BASE = 'https://passport.meituan.com';
const CLIENT_ID = 'c6f50b5a1e2f4e2bb00a3e2f58df3ced';
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36';
const SESSION_FILE = 'la_session.json';
const CONFIG_FILE = 'config.json';

function log(...a) { console.log(...a); }

async function signedFetch(url, method = 'GET', body = null) {
  // addCommonParams 注入 csecplatform/csecversion, 然后签名
  const { url: fullUrl } = cliguard.addCommonParams(url);
  const bodyHash = body ? crypto.createHash('sha1').update(body).digest('hex') : '';
  const sig = cliguard.signRequest(method, fullUrl, bodyHash);
  const headers = {
    'User-Agent': UA,
    'Accept': 'application/json, */*',
    'Cache-Control': 'no-cache',
    ...sig,
  };
  const opts = { method, headers };
  if (body) { opts.body = body; headers['Content-Type'] = 'application/json'; }
  const res = await fetch(fullUrl, opts);
  return res.json();
}

async function getCode() {
  const verifier = crypto.randomBytes(32).toString('hex');
  // 关键: code_challenge 必须用 hex 编码(与 pt-passport CLI 一致), base64url 会导致 check 101269
  const challenge = crypto.createHash('sha256').update(verifier).digest('hex');
  const url = `${BASE}/api/account/userauth/code?client_id=${CLIENT_ID}&code_challenge=${challenge}`;
  const j = await signedFetch(url);
  if (!j.data || !j.data.authCode) {
    log(JSON.stringify({ ok: false, error: 'get-code failed', resp: j }));
    process.exit(1);
  }
  const session = {
    auth_code: j.data.authCode,
    short_link: j.data.shortLink,
    code_verifier: verifier,
    client_id: CLIENT_ID,
    created_at: new Date().toISOString(),
    username: process.env.LA_USERNAME || 'xing',
  };
  fs.writeFileSync(SESSION_FILE, JSON.stringify(session, null, 2));
  log(JSON.stringify({ ok: true, auth_link: j.data.shortLink, auth_code: j.data.authCode }));
}

async function check(timeoutSec = 120, intervalSec = 5) {
  if (!fs.existsSync(SESSION_FILE)) {
    log(JSON.stringify({ ok: false, error: 'no session, run get-code first' }));
    process.exit(1);
  }
  const s = JSON.parse(fs.readFileSync(SESSION_FILE, 'utf-8'));
  const url = `${BASE}/api/account/userauth/check?client_id=${s.client_id}&auth_code=${s.auth_code}&code_verifier=${s.code_verifier}`;
  const deadline = Date.now() + timeoutSec * 1000;
  let last = null;
  while (Date.now() < deadline) {
    const j = await signedFetch(url);
    const code = j.code !== undefined ? j.code : (j.error && j.error.code);
    if (code === 101269) {
      // 凭证信息错误 - 可能 auth_code 过期或签名无效
      last = { code: 101269, msg: 'credential error' };
      break;
    }
    if (j.data && j.data.token) {
      const token = j.data.token;
      // 写入 config.json meituan.users[].la_token (按 username, 默认 xing)
      const username = process.env.LA_USERNAME || s.username || 'xing';
      const cfg = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf-8'));
      if (!cfg.meituan) cfg.meituan = { users: [], channels: [] };
      let u = cfg.meituan.users.find(x => x.username === username);
      if (!u) { u = { username, enabled: true }; cfg.meituan.users.push(u); }
      u.la_token = token;
      u.la_token_updated = new Date().toISOString();
      fs.writeFileSync(CONFIG_FILE, JSON.stringify(cfg, null, 2) + '\n');
      log(JSON.stringify({ ok: true, token: token.slice(0, 30) + '...', username }));
      return;
    }
    // 等待中（authStatus=1）或其它状态 - 记录后继续轮询
    const authStatus = j.data && j.data.authStatus;
    const msg = j.message || (j.error && j.error.message) || (authStatus !== undefined ? ('waiting, authStatus=' + authStatus) : JSON.stringify(j).slice(0, 200));
    last = { code, msg, authStatus };
    await new Promise(r => setTimeout(r, intervalSec * 1000));
  }
  // 超时未拿到 token - 输出状态（前端可继续触发 check）
  // 等待扫码是正常流程（前端每 15s 轮询触发），exit 0 避免 GA job 变红；
  // 只有 101269 凭证错误才需要失败（前端/用户需重新 get-code）
  log(JSON.stringify({ ok: false, error: 'timeout', last }));
  process.exit(last && last.code === 101269 ? 1 : 0);
}

async function status() {
  if (!fs.existsSync(SESSION_FILE)) {
    log(JSON.stringify({ ok: false, error: 'no session' }));
    return;
  }
  const s = JSON.parse(fs.readFileSync(SESSION_FILE, 'utf-8'));
  log(JSON.stringify({ ok: true, ...s }));
}

const cmd = process.argv[2] || 'status';
(async () => {
  if (cmd === 'get-code') await getCode();
  else if (cmd === 'check') {
    const ti = process.argv.indexOf('--timeout');
    // 默认 120 秒，覆盖用户扫码+确认时间；前端每 60s 再触发一次兜底
    const ts = ti > 0 ? parseInt(process.argv[ti + 1]) : 120;
    await check(ts);
  }
  else if (cmd === 'status') await status();
  else { log(JSON.stringify({ ok: false, error: 'unknown cmd: ' + cmd })); process.exit(1); }
})().catch(e => { log(JSON.stringify({ ok: false, error: e.message })); process.exit(1); });
