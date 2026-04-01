"""
Booth 新着商品監視 → Discord Bot 通知
======================================
監視対象: 特定タグの新着商品
通知先  : Discord Bot（discord.py使用）・複数サーバー対応
"""

import json
import os
import re
import asyncio
import logging
from datetime import datetime

from dotenv import load_dotenv
load_dotenv()

import requests
from bs4 import BeautifulSoup
import discord
from discord import app_commands
from discord.ext import tasks

# ──────────────────────────────────────────
# 設定
# ──────────────────────────────────────────
CONFIG = {
    # ★ Discord Bot Token（環境変数 BOT_TOKEN から読み込む）
    "BOT_TOKEN": os.getenv("BOT_TOKEN", ""),

    # ★ 監視するタグ一覧
    "TAGS": ["マーダーミステリー", "マダミス"],

    # チェック間隔（秒）デフォルト5分
    "INTERVAL_SECONDS": 3600,

    # 既読管理ファイル（絶対パス：booth_bot.py と同じディレクトリ）
    "SEEN_FILE": os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen_items.json"),

    # 設定保存ファイル（絶対パス：booth_bot.py と同じディレクトリ）
    "SETTINGS_FILE": os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json"),
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ──────────────────────────────────────────
# 設定ファイル管理（複数サーバー対応）
# ──────────────────────────────────────────
def load_settings() -> dict:
    try:
        with open(CONFIG["SETTINGS_FILE"], "r", encoding="utf-8") as f:
            data = json.load(f)
        if "servers" not in data:
            return {"servers": {}}
        return data
    except (FileNotFoundError, json.JSONDecodeError):
        return {"servers": {}}


def save_settings(data: dict) -> None:
    with open(CONFIG["SETTINGS_FILE"], "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_server_channel(guild_id: int) -> int | None:
    """指定サーバーの通知チャンネルIDを返す。未登録はNone。"""
    server = load_settings()["servers"].get(str(guild_id))
    return int(server["channel_id"]) if server else None


def set_server_channel(guild_id: int, channel_id: int) -> None:
    """指定サーバーの通知チャンネルIDを保存する。"""
    settings = load_settings()
    settings["servers"][str(guild_id)] = {"channel_id": channel_id}
    save_settings(settings)


def get_all_server_channels() -> dict[str, int]:
    """全サーバーの {guild_id_str: channel_id} を返す。"""
    result = {}
    for guild_id_str, info in load_settings()["servers"].items():
        try:
            result[guild_id_str] = int(info["channel_id"])
        except (KeyError, ValueError):
            pass
    return result


# ──────────────────────────────────────────
# 既読管理
# ──────────────────────────────────────────
def load_seen(path: str) -> set:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


def save_seen(path: str, seen: set) -> None:
    items = list(seen)[-5000:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False)


# ──────────────────────────────────────────
# Booth スクレイピング
# ──────────────────────────────────────────
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9",
}

SKIP_KEYWORDS = ["BGM", "背景", "立ち絵", "効果音"]


def build_tag_url(tag: str) -> str:
    return f"https://booth.pm/ja/search/{requests.utils.quote(tag)}?sort=new&per_page=24"


def fetch_items(tag: str) -> list[dict]:
    url = build_tag_url(tag)
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        result = []
        for card in soup.select(".item-card"):
            item_id = card.get("data-product-id", "")
            if not item_id:
                continue

            title_a = card.select_one(".item-card__title-anchor--multiline")
            name = title_a.get_text(strip=True) if title_a else "不明"
            item_url = title_a["href"] if title_a else ""

            thumb_a = card.select_one(".item-card__thumbnail-image")
            thumbnail = thumb_a.get("data-original", "") if thumb_a else ""

            shop_a = card.select_one(".item-card__shop-name-anchor")
            shop_name = shop_a.get_text(strip=True) if shop_a else ""
            shop_url = shop_a.get("href", "") if shop_a else ""

            price_raw = card.get("data-product-price", "")
            price = _format_price(price_raw)

            result.append({
                "id": item_id,
                "name": name,
                "price": price,
                "url": item_url,
                "thumbnail": thumbnail,
                "shop_name": shop_name,
                "shop_url": shop_url,
            })
        return result
    except Exception as e:
        logger.warning("fetch_items failed (tag=%s): %s", tag, e)
        return []


def _format_price(price_raw: str) -> str:
    if not price_raw:
        return "価格不明"
    if price_raw == "0":
        return "無料"
    try:
        return f"¥{int(price_raw):,}"
    except ValueError:
        return price_raw


def _smart_truncate(text: str, limit: int = 150) -> str:
    """limit文字以内で区切りのいい場所を探して切る。"""
    if len(text) <= limit:
        return text
    chunk = text[:limit]
    for chars in ("。！？…", "、", " "):
        idx = max(chunk.rfind(c) for c in chars)
        if idx > 0:
            return chunk[:idx + 1]
    return chunk + "…"


def fetch_description(item_url: str) -> str:
    """Booth JSON APIから説明文を取得し、150文字前後の自然な区切りで返す。"""
    try:
        m = re.search(r"/items/(\d+)", item_url)
        if not m:
            return ""
        api_url = f"https://booth.pm/ja/items/{m.group(1)}.json"
        resp = requests.get(api_url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        desc = resp.json().get("description", "")
        text = " ".join(desc.split())
        return _smart_truncate(text, 150)
    except Exception as e:
        logger.debug("fetch_description failed (%s): %s", item_url, e)
        return ""


def fetch_item_from_url(url: str) -> dict | None:
    """Booth商品URLから商品情報をJSON-LDで取得する。失敗時はNoneを返す。"""
    if not re.match(r"https://booth\.pm/ja/items/\d+", url):
        return None
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        ld_tag = soup.select_one('script[type="application/ld+json"]')
        if not ld_tag or not ld_tag.string:
            return None
        ld = json.loads(ld_tag.string)

        offers = ld.get("offers", {})
        price_val = offers.get("price", "")
        try:
            price = "無料" if float(price_val) == 0 else f"¥{int(float(price_val)):,}"
        except (ValueError, TypeError):
            price = "価格不明"

        brand = ld.get("brand", {})
        og = soup.select_one('meta[property="og:image"]')
        thumbnail = og["content"] if og else ""

        raw_desc = ld.get("description", "")
        if len(raw_desc) > 200:
            raw_desc = raw_desc[:200] + "…"

        m = re.search(r"/items/(\d+)", url)
        item_id = m.group(1) if m else ""

        return {
            "id": item_id,
            "name": ld.get("name", "不明"),
            "price": price,
            "url": url,
            "thumbnail": thumbnail,
            "shop_name": brand.get("name", ""),
            "shop_url": brand.get("url", ""),
            "description": raw_desc,
        }
    except Exception as e:
        logger.warning("fetch_item_from_url failed (%s): %s", url, e)
        return None


# ──────────────────────────────────────────
# Discord Bot
# ──────────────────────────────────────────
intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)
seen: set = set()
_processed_guilds: set = set()  # on_guild_join の二重処理防止用


def make_embed(item: dict) -> discord.Embed:
    embed = discord.Embed(
        title=item["name"][:256],
        url=item["url"],
        color=0xF02D7D,
    )
    if item.get("description"):
        embed.description = item["description"]
    embed.add_field(name="💰 価格", value=item["price"], inline=True)
    shop_val = (
        f"[{item['shop_name']}]({item['shop_url']})"
        if item["shop_url"] else item["shop_name"]
    )
    embed.add_field(name="🏪 ショップ", value=shop_val, inline=True)
    if item.get("thumbnail"):
        embed.set_thumbnail(url=item["thumbnail"])
    embed.set_footer(text=f"Booth新着通知 • {datetime.now().strftime('%Y/%m/%d %H:%M')}")
    return embed


# ──────────────────────────────────────────
# スラッシュコマンド
# ──────────────────────────────────────────
@tree.command(name="setchannel", description="Booth新着通知の送信先をこのチャンネルに設定します")
async def setchannel(interaction: discord.Interaction):
    set_server_channel(interaction.guild_id, interaction.channel_id)
    logger.info(
        "通知チャンネルを変更: guild=%s #%s (%s)",
        interaction.guild_id, interaction.channel.name, interaction.channel_id,
    )
    await interaction.response.send_message(
        f"✅ 通知チャンネルを <#{interaction.channel_id}> に設定しました。",
        ephemeral=True,
    )


@tree.command(name="resend", description="指定したBooth商品URLを通知チャンネルに送信します")
@app_commands.describe(url="Booth商品のURL（例: https://booth.pm/ja/items/1234567）")
async def resend(interaction: discord.Interaction, url: str):
    await interaction.response.defer(ephemeral=True)

    item = fetch_item_from_url(url)
    if item is None:
        await interaction.followup.send(
            "❌ 商品情報を取得できませんでした。\nBooth商品のURLを確認してください（例: `https://booth.pm/ja/items/1234567`）",
            ephemeral=True,
        )
        return

    channel_id = get_server_channel(interaction.guild_id)
    if channel_id is None:
        await interaction.followup.send(
            "❌ 通知チャンネルが未設定です。先に `/setchannel` で設定してください。",
            ephemeral=True,
        )
        return

    try:
        channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    except Exception:
        await interaction.followup.send(
            f"❌ 通知チャンネル（ID: {channel_id}）が見つかりません。`/setchannel` で再設定してください。",
            ephemeral=True,
        )
        return

    embed = make_embed(item)
    await channel.send(embed=embed)
    logger.info("/resend: %s -> #%s (guild=%s)", item["name"], channel.name, interaction.guild_id)
    await interaction.followup.send(
        f"✅ <#{channel_id}> に送信しました。\n**{item['name']}**",
        ephemeral=True,
    )


@tree.command(name="status", description="このサーバーの通知設定を表示します")
async def status(interaction: discord.Interaction):
    channel_id = get_server_channel(interaction.guild_id)
    channel_str = f"<#{channel_id}>" if channel_id else "未設定（`/setchannel` で設定してください）"

    embed = discord.Embed(title="📋 Booth Bot 設定状況", color=0xF02D7D)
    embed.add_field(name="📢 通知チャンネル", value=channel_str, inline=False)
    embed.add_field(
        name="🔍 監視タグ",
        value="\n".join(f"・{t}" for t in CONFIG["TAGS"]),
        inline=True,
    )
    embed.add_field(
        name="⏭ 除外キーワード",
        value="\n".join(f"・{k}" for k in SKIP_KEYWORDS),
        inline=True,
    )
    embed.add_field(
        name="⏱ チェック間隔",
        value=f"{CONFIG['INTERVAL_SECONDS'] // 60}分",
        inline=True,
    )
    embed.set_footer(text=f"Booth新着通知 • {datetime.now().strftime('%Y/%m/%d %H:%M')}")
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ──────────────────────────────────────────
# イベント
# ──────────────────────────────────────────
_on_ready_count = 0

@bot.event
async def on_ready():
    global seen, _on_ready_count
    _on_ready_count += 1
    logger.info("Bot起動: %s (on_ready呼び出し回数: %d回目)", bot.user, _on_ready_count)
    logger.info("監視タグ: %s", CONFIG["TAGS"])

    await tree.sync()
    logger.info("スラッシュコマンドを同期しました")

    server_channels = get_all_server_channels()
    logger.info("登録サーバー数: %d", len(server_channels))
    for guild_id_str, channel_id in server_channels.items():
        logger.info("  サーバー %s -> チャンネル %s", guild_id_str, channel_id)

    seen = load_seen(CONFIG["SEEN_FILE"])

    if not seen:
        logger.info("初回起動: 現在の商品を既読登録します（通知はスキップ）")
        for tag in CONFIG["TAGS"]:
            for item in fetch_items(tag):
                if item["id"]:
                    seen.add(item["id"])
        save_seen(CONFIG["SEEN_FILE"], seen)
        logger.info("初回登録完了。%d件を既読に設定しました", len(seen))

    if not check_booth.is_running():
        check_booth.start()


@bot.event
async def on_guild_join(guild: discord.Guild):
    # インメモリ + settings.json の二段階チェックで二重処理を防ぐ
    if guild.id in _processed_guilds or get_server_channel(guild.id) is not None:
        logger.info("on_guild_join: スキップ (guild=%s)", guild.name)
        return
    _processed_guilds.add(guild.id)

    # 通知チャンネルを設定（general → 一般 → 最初のテキストチャンネル）
    channel = (
        discord.utils.get(guild.text_channels, name="general")
        or discord.utils.get(guild.text_channels, name="一般")
        or (guild.text_channels[0] if guild.text_channels else None)
    )
    if channel is None:
        logger.warning("on_guild_join: テキストチャンネルが見つかりません (guild=%s)", guild.name)
        return

    set_server_channel(guild.id, channel.id)
    logger.info("on_guild_join: 新規参加 %s -> #%s (%s)", guild.name, channel.name, channel.id)

    # オーナーにDMを1回だけ送信（チャンネルへの送信は一切しない）
    try:
        owner = await guild.fetch_member(guild.owner_id)
        await owner.send(
            f"通知先チャンネルを #{channel.name} に設定しました。\n"
            f"変更する場合はサーバー内で /setchannel を使ってください"
        )
        logger.info("on_guild_join: オーナーにDM送信 (%s)", owner)
    except Exception as e:
        logger.warning("on_guild_join: DM送信失敗 (%s): %s", guild.owner_id, e)


# ──────────────────────────────────────────
# 定期チェック
# ──────────────────────────────────────────
@tasks.loop(seconds=CONFIG["INTERVAL_SECONDS"])
async def check_booth():
    global seen

    server_channels = get_all_server_channels()
    if not server_channels:
        logger.warning("通知先サーバーが未登録です。/setchannel で設定してください")
        return

    # タグごとに新着商品を収集（重複除去）
    new_items = []
    seen_in_run: set = set()
    for tag in CONFIG["TAGS"]:
        logger.info("Checking tag: %s", tag)
        for item in fetch_items(tag):
            if not item["id"] or item["id"] in seen or item["id"] in seen_in_run:
                continue
            if any(kw in item["name"] for kw in SKIP_KEYWORDS):
                logger.info("  ⏭ スキップ: %s", item["name"])
                seen.add(item["id"])
                continue
            item["description"] = fetch_description(item["url"])
            logger.info("  🆕 新着: %s (%s)", item["name"], item["price"])
            new_items.append(item)
            seen_in_run.add(item["id"])

    # 全サーバーの通知チャンネルに送信
    logger.info("送信開始: 新着%d件 / サーバー%d件", len(new_items), len(server_channels))
    for item in new_items:
        embed = make_embed(item)
        sent_channels: set = set()  # 同一チャンネルへの重複送信を防ぐ
        for guild_id_str, channel_id in server_channels.items():
            if channel_id in sent_channels:
                logger.info("  重複スキップ: guild=%s channel=%s", guild_id_str, channel_id)
                continue
            try:
                channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
                await channel.send(embed=embed)
                sent_channels.add(channel_id)
                logger.info("  送信: guild=%s #%s (channel_id=%s)", guild_id_str, channel.name, channel_id)
                await asyncio.sleep(0.5)
            except Exception as e:
                logger.warning("  送信失敗 (guild=%s, channel=%s): %s", guild_id_str, channel_id, e)
        seen.add(item["id"])
        await asyncio.sleep(1)

    save_seen(CONFIG["SEEN_FILE"], seen)
    logger.info("Check done. New items: %d, Servers: %d", len(new_items), len(server_channels))


# ──────────────────────────────────────────
# 起動
# ──────────────────────────────────────────
if __name__ == "__main__":
    if not CONFIG["BOT_TOKEN"]:
        logger.error("環境変数 BOT_TOKEN が設定されていません。")
        exit(1)

    bot.run(CONFIG["BOT_TOKEN"])
