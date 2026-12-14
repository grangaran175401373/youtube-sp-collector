# SharePoint ビュー ＆ JSON 列書式設定ガイド（Phase 4 / 追加課金 0円）

Microsoft 365 Business Basic の標準機能のみを使い、リスト「YouTube動画管理」を見やすいダッシュボード風の一覧へ整えます。

---

## 方法 A：PnP.PowerShell で一括適用する（推奨・1分で完了）

PowerShell 7（`pwsh`）と `PnP.PowerShell` を使って、**JSON 列書式設定（5列）**と**標準ビュー（5種）**を一括適用できます。

```powershell
pwsh -File .\scripts\setup_sharepoint_views.ps1 -ClientId "<PnP対話ログイン用ClientId>"
```

> **補足**: `.env` に `PNP_CLIENT_ID=<ClientId>` を追記しておけば `-ClientId` 省略で実行できます。
> PnP 用アプリが未登録の場合は Entra ID（Free枠）で `Register-PnPEntraIDAppForInteractiveLogin` 等により作成可能です（追加課金なし）。

---

## 方法 B：SharePoint 画面から手動でコピペ適用する（コマンド不要）

1. SharePoint リスト「YouTube動画管理」を開く
2. 対象列のヘッダーをクリック → **「列の設定」** → **「この列を書式設定」** → **「詳細モード」**
3. 以下の各 JSON ファイルの中身をそのまま貼り付けて **「保存」** をクリック

| 対象列（表示名） | JSON ファイル | 見た目 |
| :--- | :--- | :--- |
| 重要度（`Importance`） | `sharepoint/formatters/importance.json` | 🔥 高（赤）/ ● 中（黄）/ ・ 低（灰）カラーバッジ |
| 処理ステータス（`ProcessStatus`） | `sharepoint/formatters/process_status.json` | 🤖 分析済み（紫）/ ⏳ 未分析（青）/ ⚠️ エラー（赤） |
| 分野（`Category`） | `sharepoint/formatters/category.json` | 青系ピルタグ表示 |
| 動画URL（`VideoUrl`） | `sharepoint/formatters/video_url.json` | 動画URLそのものをハイパーリンク表示（クリックでYouTube再生） |
| サムネイルURL（`ThumbnailUrl`） | `sharepoint/formatters/thumbnail_url.json` | 120×68px 角丸サムネイル画像（クリックで再生） |

---

## Power BI Desktop（無料・ローカル個人分析）での接続手順

Power BI Pro ライセンスは不要です。ローカルPC上の **Power BI Desktop（無料）** から2通りの方法で分析できます：

1. **CSV 取り込み（最速・文字化けなし）**:
   - Streamlit アプリの **`📊 分析`** タブ → **「📥 Power BI / Excel 用 CSV をダウンロード」**（またはローカルで `.\.venv\Scripts\python.exe scripts\generate_trend_report.py` を実行して `exports\youtube_videos.csv` を出力）
   - Power BI Desktop → 「データを取得」→「テキスト/CSV」で `youtube_videos.csv` を読み込み
2. **SharePoint Online リスト直接接続**:
   - Power BI Desktop → 「データを取得」→「SharePoint Online リスト」→ サイトURLを入力 →「YouTube動画管理」を選択（実装バージョン `2.0` 推奨）
