# Booth 新着監視 Discord Bot

特定タグ・カテゴリの新着商品を検知して Discord に通知します。

---

## セットアップ

### 1. 依存パッケージのインストール

```bash
pip install -r requirements.txt
```

### 2. Discord Webhook URL の取得

1. Discordサーバーの「チャンネル編集」→「連携サービス」→「ウェブフック」
2. 「新しいウェブフック」を作成してURLをコピー

### 3. `booth_bot.py` の設定を編集

```python
CONFIG = {
    # ★ Discord Webhook URL を貼り付け
    "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/xxxxx/yyyyy",

    # ★ 監視したいタグを追加（複数OK）
    "TAGS": ["東方", "VRChat", "3Dモデル"],

    # ★ カテゴリURLで監視する場合はここに追加
    # 例: https://booth.pm/ja/browse/3D動作素材?sort=new
    "CATEGORY_URLS": [],

    # チェック間隔（秒）デフォルト5分
    "INTERVAL_SECONDS": 300,
}
```

### 4. 実行

```bash
python booth_bot.py
```

---

## 環境変数での設定（推奨）

WebhookURLをコードに書きたくない場合：

```bash
# Linux / macOS
export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/xxxxx/yyyyy"
python booth_bot.py

# Windows PowerShell
$env:DISCORD_WEBHOOK_URL = "https://discord.com/api/webhooks/xxxxx/yyyyy"
python booth_bot.py
```

---

## バックグラウンドで常時起動（Linux）

```bash
# screen を使う場合
screen -S booth_bot
python booth_bot.py
# Ctrl+A, D で画面を切り離す

# systemd で自動起動する場合は /etc/systemd/system/booth_bot.service を作成
```

---

## 動作仕様

| 項目 | 内容 |
|------|------|
| チェック方式 | Booth の JSON API をポーリング |
| 初回起動 | 既存商品を既読登録（通知しない） |
| 重複防止 | `seen_items.json` で管理（最大5000件） |
| 通知内容 | 商品名・価格・ショップ名・サムネ |

---

## 注意事項

- Booth の利用規約の範囲内でご使用ください
- 過度に短い間隔でのポーリングは避けてください（最低3分推奨）
- Discord Webhook には rate limit（30req/分）があります
