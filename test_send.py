"""
新着1件をテスト送信するスクリプト
seen_items.json は変更しません
"""
import asyncio
import json
import os
import re
import requests
from bs4 import BeautifulSoup
from datetime import datetime
import discord
from dotenv import load_dotenv
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
TAGS = ["マーダーミステリー", "マダミス"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9",
}


def load_settings():
    with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def get_all_server_channels():
    result = {}
    for guild_id_str, info in load_settings()["servers"].items():
        try:
            result[guild_id_str] = int(info["channel_id"])
        except (KeyError, ValueError):
            pass
    return result


def build_tag_url(tag):
    return f"https://booth.pm/ja/search/{requests.utils.quote(tag)}?sort=new&per_page=24"


def _smart_truncate(text: str, limit: int = 150) -> str:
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
        print(f"fetch_description failed ({item_url}): {e}")
        return ""


def fetch_items(tag):
    url = build_tag_url(tag)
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
        if not price_raw:
            price = "価格不明"
        elif price_raw == "0":
            price = "無料"
        else:
            try:
                price = f"¥{int(price_raw):,}"
            except ValueError:
                price = price_raw
        result.append({
            "id": item_id,
            "name": name,
            "price": price,
            "url": item_url,
            "thumbnail": thumbnail,
            "shop_name": shop_name,
            "shop_url": shop_url,
            "description": "",
        })
    return result


def make_embed(item):
    embed = discord.Embed(
        title="[TEST] " + item["name"][:250],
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
    embed.set_footer(text=f"[テスト送信] Booth新着通知 • {datetime.now().strftime('%Y/%m/%d %H:%M')}")
    return embed


intents = discord.Intents.default()
bot = discord.Client(intents=intents)


@bot.event
async def on_ready():
    print(f"Bot起動: {bot.user}")

    # 最新2件を取得（重複除去）
    seen_ids: set = set()
    test_items = []
    for tag in TAGS:
        for item in fetch_items(tag):
            if item["id"] and item["id"] not in seen_ids:
                test_items.append(item)
                seen_ids.add(item["id"])
            if len(test_items) >= 2:
                break
        if len(test_items) >= 2:
            break

    if not test_items:
        print("商品を取得できませんでした")
        await bot.close()
        return

    server_channels = get_all_server_channels()
    print(f"送信先サーバー数: {len(server_channels)}")

    for i, item in enumerate(test_items, 1):
        item["description"] = fetch_description(item["url"])
        desc = item["description"]
        print(f"\n[{i}件目] {item['name']} ({item['price']})")
        print(f"  URL: {item['url']}")
        print(f"  説明文({len(desc)}文字): {repr(desc) if desc else '(空)'}")

        embed = make_embed(item)
        sent: set = set()
        for guild_id_str, channel_id in server_channels.items():
            if channel_id in sent:
                continue
            try:
                channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
                await channel.send(embed=embed)
                sent.add(channel_id)
                print(f"  送信完了: guild={guild_id_str} #{channel.name}")
            except Exception as e:
                print(f"  送信失敗 (guild={guild_id_str}, channel={channel_id}): {e}")

    await bot.close()


bot.run(BOT_TOKEN)
