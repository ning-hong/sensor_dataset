#!/usr/bin/env python3
"""用 SensorBot 的身分在 Discord 的 #remider 頻道發一則通知（例如實驗跑完）。

不需要重啟 bot，也不需要額外套件：直接呼叫 Discord API。
Token 與頻道 ID 從 .env 讀取，程式不會印出它們。
SensorBot 會忽略自己發的訊息，所以通知不會被當成資料處理。
通知會 @ #sensor-upload 裡最近一位上傳 CSV 的人（就是你），手機才一定會跳提醒；不用存任何帳號 ID。

用法：
  python analysis/notify.py "實驗三跑完了"
"""
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOTIFY_CHANNEL = 'remider'     # 通知發到這個頻道（名稱要和 Discord 上的完全相同）


def load_env(path):
    env = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def api(token, path, body=None):
    req = urllib.request.Request(
        'https://discord.com/api/v10' + path, method='POST' if body else 'GET',
        data=json.dumps(body).encode('utf-8') if body else None,
        headers={'Authorization': f'Bot {token}', 'Content-Type': 'application/json',
                 'User-Agent': 'DiscordBot (local-notify, 1.0)'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, json.loads(r.read().decode('utf-8'))


def uploader(token, channel):
    """頻道最近 100 則訊息中，最新一則附有 CSV、且不是 bot 發的訊息的作者 ID。"""
    _, msgs = api(token, f'/channels/{channel}/messages?limit=100')
    for m in msgs:
        if not m['author'].get('bot') and any(a['filename'].lower().endswith('.csv') for a in m['attachments']):
            return m['author']['id']
    return None


def find_channel(token, channel, name):
    """在 channel 所屬的伺服器裡，用名稱找文字頻道的 ID。"""
    _, info = api(token, f'/channels/{channel}')
    _, channels = api(token, f"/guilds/{info['guild_id']}/channels")
    for c in channels:
        if c['type'] == 0 and c['name'] == name:
            return c['id']
    raise SystemExit(f'發送失敗：伺服器裡找不到 #{name} 頻道')


def send(text):
    env = load_env(os.path.join(ROOT, '.env'))
    token, channel = env.get('DISCORD_TOKEN'), env.get('CHANNEL_ID')
    if not token or not channel:
        raise SystemExit('.env 裡缺少 DISCORD_TOKEN 或 CHANNEL_ID')
    try:
        target = find_channel(token, channel, NOTIFY_CHANNEL)
        try:
            uid = uploader(token, channel)
        except urllib.error.HTTPError:
            uid = None                      # 讀不到歷史訊息就不 @，照樣發
        body = {'content': (f'<@{uid}> ' if uid else '') + text[:1900],
                'allowed_mentions': {'users': [uid] if uid else []}}
        status, _ = api(token, f'/channels/{target}/messages', body)
        print(f'已發送通知到 #{NOTIFY_CHANNEL}' + ('（有 @ 你）' if uid else '（找不到上傳者，沒有 @）') + '，HTTP', status)
    except urllib.error.HTTPError as e:
        raise SystemExit(f'發送失敗：HTTP {e.code}')   # 不印出回應內容，避免帶出機密
    except urllib.error.URLError as e:
        raise SystemExit(f'發送失敗：連不上 Discord（{e.reason}）')


if __name__ == '__main__':
    send(' '.join(sys.argv[1:]) or '通知')
