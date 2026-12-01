"""
SensorBot：監看 Discord 頻道，自動幫感測資料編號、建立 mapping.csv 與 all.csv

上傳方式（三種都可以）：
  1. iOS 捷徑：訊息內容 label=走路;placement=口袋，附上 CSV
  2. Discord 直接分享 CSV，留言打 1 / 2 / 3（1 走路、2 腳踏車、3 大眾運輸）
  3. 忘了標記：「回覆」那則訊息，打 1 / 2 / 3

啟動：python bot.py
"""
import asyncio
import json
import logging
import os
from datetime import timezone
from typing import Optional
from zoneinfo import ZoneInfo

import discord
from discord import app_commands

from ingest import LABELS, TARGET_DAYS, Dataset, ParseError, fmt_duration, parse_label_message

# ---------------------------------------------------------------- 設定
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TZ = ZoneInfo("Asia/Taipei")


def load_env(path: str) -> None:
    """讀取 .env（不需要額外套件）"""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env(os.path.join(BASE_DIR, ".env"))
TOKEN = os.environ.get("DISCORD_TOKEN", "")
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "0") or 0)
DATA_DIR = os.environ.get("DATA_DIR", BASE_DIR)
DELETE_ORIGINAL = os.environ.get("DELETE_ORIGINAL", "false").lower() == "true"
STATE_PATH = os.path.join(DATA_DIR, "state.json")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sensorbot")

ds = Dataset(DATA_DIR)
lock = asyncio.Lock()


# ---------------------------------------------------------------- 狀態（最後處理到哪則訊息）
def load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "last_message_id" in data:
            return data
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    # 檔案不存在、是空的或格式不對 → 從頭開始（已收錄的檔案靠 mapping 去重，不會重複編號）
    return {"last_message_id": 0}


def save_state(state: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_PATH)


state = load_state()


# ---------------------------------------------------------------- Discord
intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)
synced = False

LABEL_CHOICES = [app_commands.Choice(name=lb, value=lb) for lb in LABELS]
HELP_LABEL = "1 走路／2 腳踏車／3 大眾運輸"


def csv_attachments(msg: discord.Message):
    return [a for a in msg.attachments if a.filename.lower().endswith(".csv")]


def days_text(label: str) -> str:
    s = ds.status()[label]
    return f"{label}已收集 {len(s['dates'])}/{TARGET_DAYS} 天"


async def send_result(msg: discord.Message, text: str) -> None:
    """原訊息還在就回覆它，否則直接發在頻道"""
    try:
        await msg.reply(text, mention_author=False)
    except discord.HTTPException:
        await msg.channel.send(text)


async def ingest_message(target: discord.Message, label: str, placement: str) -> None:
    """把 target 訊息裡的 CSV 收錄進資料集"""
    known = ds.known_attachment_ids()
    results = []
    for att in csv_attachments(target):
        if str(att.id) in known:
            continue
        try:
            raw = await att.read()
            row, warns = await asyncio.to_thread(
                ds.ingest, raw,
                label=label, placement=placement, original_name=att.filename,
                msg_id=str(target.id), attachment_id=str(att.id),
                uploaded_at=target.created_at.replace(tzinfo=timezone.utc).astimezone(TZ),
            )
        except ParseError as e:
            results.append(f"❌ `{att.filename}` 無法收錄：{e}")
            continue
        except discord.HTTPException as e:
            results.append(f"❌ `{att.filename}` 下載失敗：{e}")
            continue

        line = (f"✅ **{row['id']}** 已收錄｜{label}"
                f"{'｜' + placement if placement else ''}"
                f"｜{fmt_duration(row['duration_s'])}｜{row['sample_rate_hz']} Hz"
                f"｜{days_text(label)}")
        if warns:
            line += "\n⚠️ " + "；".join(warns)
        results.append(line)
        log.info("ingested %s %s %s", row["id"], label, att.filename)

    if not results:
        if csv_attachments(target):
            await send_result(target, "ℹ️ 這個檔案已經收錄過了，要改動作請用 `/relabel`")
        return
    text = "\n".join(results)
    if DELETE_ORIGINAL and any(r.startswith("✅") for r in results):
        try:
            await target.delete()
        except discord.HTTPException:
            pass
        await target.channel.send(text)
    else:
        await send_result(target, text)


async def handle_message(msg: discord.Message) -> None:
    """處理一則訊息（即時與補處理共用）。呼叫前必須持有 lock"""
    if msg.channel.id != CHANNEL_ID or msg.author.id == client.user.id:
        return
    if msg.id <= state["last_message_id"]:
        return  # 已處理過

    try:
        if csv_attachments(msg):
            label, placement = parse_label_message(msg.content)
            if label:
                await ingest_message(msg, label, placement)
            else:
                await send_result(msg, f"⚠️ 這個檔案沒有動作標記。請**回覆這則訊息**，輸入 {HELP_LABEL}")

        elif msg.reference and msg.reference.message_id:
            # 回覆舊訊息來補標記
            label, placement = parse_label_message(msg.content)
            if label:
                target = await msg.channel.fetch_message(msg.reference.message_id)
                # 如果回覆的是 bot 的提醒，就往上找原始檔案訊息
                if target.author.id == client.user.id and target.reference and target.reference.message_id:
                    target = await msg.channel.fetch_message(target.reference.message_id)
                if csv_attachments(target):
                    await ingest_message(target, label, placement)
    except discord.HTTPException as e:
        log.warning("處理訊息 %s 失敗：%s", msg.id, e)

    state["last_message_id"] = msg.id
    save_state(state)


async def backfill() -> None:
    """補處理離線期間的訊息（依上傳時間順序）"""
    channel = client.get_channel(CHANNEL_ID) or await client.fetch_channel(CHANNEL_ID)
    after = discord.Object(id=state["last_message_id"]) if state["last_message_id"] else None
    n = 0
    async with lock:
        async for msg in channel.history(limit=None, after=after, oldest_first=True):
            await handle_message(msg)
            n += 1
    log.info("補處理完成，共檢查 %d 則訊息", n)


@client.event
async def on_ready():
    global synced
    log.info("已登入：%s", client.user)
    channel = client.get_channel(CHANNEL_ID) or await client.fetch_channel(CHANNEL_ID)
    if not synced:
        guild = channel.guild
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)
        synced = True
        log.info("斜線指令已同步到伺服器：%s", guild.name)
    await backfill()   # 每次（重新）連線都補處理一次


@client.event
async def on_message(msg: discord.Message):
    if msg.channel.id != CHANNEL_ID:
        return
    async with lock:
        await handle_message(msg)


# ---------------------------------------------------------------- 斜線指令
def status_text() -> str:
    lines = ["📊 **收集進度**（日期只計入滿 5 分鐘的錄製）"]
    for lb, s in ds.status().items():
        warn = f"｜⚠️ {s['warn']} 筆待確認" if s["warn"] else ""
        lines.append(f"• **{lb}**：{s['files']} 檔｜{fmt_duration(s['seconds'])}"
                     f"｜日期 {len(s['dates'])}/{TARGET_DAYS}{warn}")
    if any(s["warn"] for s in ds.status().values()):
        lines.append("用 `/warning list` 查看是哪幾筆")
    return "\n".join(lines)


def chunk_lines(lines, limit: int = 1900):
    """Discord 一則訊息最多 2000 字，太長就切成多則"""
    buf = ""
    for ln in lines:
        if buf and len(buf) + len(ln) + 1 > limit:
            yield buf
            buf = ""
        buf += ln + "\n"
    if buf:
        yield buf


@tree.command(name="status", description="查看各動作的收集進度")
async def cmd_status(interaction: discord.Interaction):
    await interaction.response.send_message(status_text())


LABEL_ICONS = {"走路": "🚶", "腳踏車": "🚲", "大眾運輸": "🚌"}


def list_lines(groups: dict, include_removed: bool) -> list:
    total = sum(len(v) for v in groups.values())
    title = "📋 **資料清單**" + ("（含已移出）" if include_removed else "")
    lines = [f"{title}　共 {total} 筆"]
    for lb, rows in groups.items():
        lines.append("")
        lines.append(f"{LABEL_ICONS.get(lb, '❔')} **{lb}**（{len(rows)} 筆）")
        if not rows:
            lines.append("　（沒有資料）")
        for r in rows:
            tags = ""
            if r.get("note") and not r.get("warn_ignored"):
                tags += " ⚠️"
            if r.get("status") != "ok":
                tags += " 🗑️已移出"
            place = f"｜{r['placement']}" if r.get("placement") else ""
            lines.append(f"• {r['id']}｜{r['record_date']}｜{fmt_duration(r['duration_s'] or 0)}"
                         f"{place}{tags}")
    lines.append("")
    lines.append("⚠️ = 有品質提醒（`/warning list` 看原因）")
    return lines


@tree.command(name="list", description="列出每筆資料的編號與動作")
@app_commands.describe(label="只看某個動作（不填則全部）", include_removed="是否也列出已移出的資料（預設否）")
@app_commands.choices(label=LABEL_CHOICES)
async def cmd_list(interaction: discord.Interaction,
                   label: Optional[app_commands.Choice[str]] = None,
                   include_removed: bool = False):
    groups = ds.list_records(label=label.value if label else None, include_removed=include_removed)
    chunks = list(chunk_lines(list_lines(groups, include_removed)))
    await interaction.response.send_message(chunks[0])
    for c in chunks[1:]:
        await interaction.followup.send(c)


SIDS_HELP = "編號，可多筆，用逗號隔開，可打區間：S007 或 S003,S005,S010-S012"


def batch_result_text(r: dict, done: str) -> str:
    """把 ingest 回傳的 {'changed': [...], 'skipped': {原因: [...]}} 轉成訊息"""
    lines = []
    if r["changed"]:
        lines.append(f"{done}：{'、'.join(r['changed'])}（{len(r['changed'])} 筆）")
    for reason, ids in r["skipped"].items():
        lines.append(f"ℹ️ 沒有變動（{reason}）：{'、'.join(ids)}")
    return "\n".join(lines)


async def run_batch(interaction: discord.Interaction, func, args: tuple, done: str) -> None:
    await interaction.response.defer()   # 先回應，避免補處理時逾時
    async with lock:
        try:
            r = await asyncio.to_thread(func, *args)
            await interaction.followup.send(batch_result_text(r, done))
        except ParseError as e:
            await interaction.followup.send(f"❌ {e}")


@tree.command(name="relabel", description="修改資料的動作，可多筆（逗號隔開、可打區間）")
@app_commands.describe(sid=SIDS_HELP, label="正確的動作")
@app_commands.choices(label=LABEL_CHOICES)
async def cmd_relabel(interaction: discord.Interaction, sid: str, label: app_commands.Choice[str]):
    await run_batch(interaction, ds.relabel, (sid, label.value), f"✏️ 已改為 **{label.value}**")


@tree.command(name="remove", description="把資料移出資料集，可多筆（檔案保留，可用 /restore 復原）")
@app_commands.describe(sid=SIDS_HELP)
async def cmd_remove(interaction: discord.Interaction, sid: str):
    await run_batch(interaction, ds.remove, (sid,), "🗑️ 已移出資料集")


@tree.command(name="restore", description="把移出的資料加回資料集，可多筆")
@app_commands.describe(sid=SIDS_HELP)
async def cmd_restore(interaction: discord.Interaction, sid: str):
    await run_batch(interaction, ds.restore, (sid,), "♻️ 已加回資料集")


warning_group = app_commands.Group(name="warning", description="查看與處理有品質提醒的資料")


@warning_group.command(name="list", description="列出有品質提醒的資料")
@app_commands.describe(include_ignored="是否也列出已忽略的提醒（預設否）")
async def cmd_warning_list(interaction: discord.Interaction, include_ignored: bool = False):
    rows = ds.warnings(include_ignored=include_ignored)
    if not rows:
        await interaction.response.send_message("✅ 目前沒有待確認的提醒")
        return
    lines = [f"⚠️ **品質提醒**（{len(rows)} 筆）"]
    for r in rows:
        tag = "（已忽略）" if r.get("warn_ignored") else ""
        lines.append(f"• **{r['id']}**{tag}｜{r['label']}｜{r['record_date']}"
                     f"｜{fmt_duration(r['duration_s'])}｜{r['note']}")
    lines.append("處理方式：`/remove S003,S005` 移出資料集，或 `/warning ignore S003,S005` 確認沒問題（可打區間 S003-S007）")
    chunks = list(chunk_lines(lines))
    await interaction.response.send_message(chunks[0])
    for c in chunks[1:]:
        await interaction.followup.send(c)


@warning_group.command(name="ignore", description="確認提醒沒問題，之後不再列出，可多筆（資料保留在資料集）")
@app_commands.describe(sid=SIDS_HELP)
async def cmd_warning_ignore(interaction: discord.Interaction, sid: str):
    await run_batch(interaction, ds.ignore_warning, (sid,),
                    "👌 提醒已忽略（`/warning unignore` 可復原）")


@warning_group.command(name="unignore", description="取消忽略，重新列入待確認，可多筆")
@app_commands.describe(sid=SIDS_HELP)
async def cmd_warning_unignore(interaction: discord.Interaction, sid: str):
    await run_batch(interaction, ds.unignore_warning, (sid,), "↩️ 提醒已重新列入待確認")


tree.add_command(warning_group)


# ---------------------------------------------------------------- 啟動
if __name__ == "__main__":
    if not TOKEN or not CHANNEL_ID:
        raise SystemExit("❌ .env 裡缺少 DISCORD_TOKEN 或 CHANNEL_ID")
    client.run(TOKEN, log_handler=None)