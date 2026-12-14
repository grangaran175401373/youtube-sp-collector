<#
.SYNOPSIS
    SharePoint リスト「YouTube動画管理」に Phase 4 の標準ビュー（5種）および JSON 列書式設定（5列）を一括適用します。
.DESCRIPTION
    Microsoft 365 Business Basic 標準機能のみ（追加課金 0円）で構成されます。
    PowerShell 7 + PnP.PowerShell が必要です。
.EXAMPLE
    pwsh -File .\scripts\setup_sharepoint_views.ps1 -ClientId "<あなたのPnP対話ログイン用ClientId>"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$SiteUrl = "",

    [Parameter(Mandatory = $false)]
    [string]$ListName = "",

    [Parameter(Mandatory = $false)]
    [string]$ClientId = ""
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$EnvPath = Join-Path $ProjectRoot ".env"
$FormattersDir = Join-Path $ProjectRoot "sharepoint\formatters"

# .env から接続先を自動補完（シークレットは読み込まない）
if (Test-Path $EnvPath) {
    $envMap = @{}
    foreach ($line in Get-Content $EnvPath -Encoding UTF8) {
        if ($line -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$') {
            $envMap[$Matches[1]] = $Matches[2].Trim()
        }
    }
    if (-not $SiteUrl -and $envMap["SHAREPOINT_HOSTNAME"] -and $envMap["SHAREPOINT_SITE_PATH"]) {
        $SiteUrl = "https://$($envMap['SHAREPOINT_HOSTNAME'])$($envMap['SHAREPOINT_SITE_PATH'])"
    }
    if (-not $ListName -and $envMap["SHAREPOINT_LIST_NAME"]) {
        $ListName = $envMap["SHAREPOINT_LIST_NAME"]
    }
    if (-not $ClientId -and $envMap["PNP_CLIENT_ID"]) {
        $ClientId = $envMap["PNP_CLIENT_ID"]
    }
}

if (-not $SiteUrl) {
    throw "SiteUrl が未指定です。-SiteUrl または .env の SHAREPOINT_HOSTNAME / SHAREPOINT_SITE_PATH を確認してください。"
}
if (-not $ListName) {
    $ListName = "YouTube動画管理"
}
if (-not $ClientId) {
    throw "PnP.PowerShell 3.x の対話ログインには -ClientId（または .env の PNP_CLIENT_ID）が必要です。詳しくは sharepoint/README.md を参照してください。"
}

Import-Module PnP.PowerShell -ErrorAction Stop

Write-Host "1. SharePoint サイトへ接続中: $SiteUrl" -ForegroundColor Cyan
Connect-PnPOnline -Url $SiteUrl -Interactive -ClientId $ClientId

Write-Host "2. JSON 列書式設定（5列）を適用中..." -ForegroundColor Cyan
$formatterMap = [ordered]@{
    "Importance"    = "importance.json"
    "ProcessStatus" = "process_status.json"
    "Category"      = "category.json"
    "VideoUrl"      = "video_url.json"
    "ThumbnailUrl"  = "thumbnail_url.json"
}

foreach ($fieldName in $formatterMap.Keys) {
    $jsonFile = Join-Path $FormattersDir $formatterMap[$fieldName]
    if (-not (Test-Path $jsonFile)) {
        Write-Warning "書式ファイルが見つかりません: $jsonFile"
        continue
    }
    # Get-Content の返り値は PSObject ラップされ PnP 3.x の Set-PnPField で型変換失敗するため、.NET の純粋な string を読み込む
    $jsonText = [System.IO.File]::ReadAllText($jsonFile, [System.Text.Encoding]::UTF8)
    Set-PnPField -List $ListName -Identity $fieldName -Values @{ CustomFormatter = $jsonText } | Out-Null
    $applied = Get-PnPField -List $ListName -Identity $fieldName
    if ([string]::IsNullOrWhiteSpace($applied.CustomFormatter)) {
        throw "$fieldName への CustomFormatter 適用に失敗しました。"
    }
    Write-Host "   [OK] $fieldName <- $($formatterMap[$fieldName]) (適用確認済)" -ForegroundColor Green
}

Write-Host "3. 標準ビュー（5種）を作成・更新中..." -ForegroundColor Cyan
$defaultFields = @(
    "ThumbnailUrl",
    "PublishedAt",
    "ChannelName",
    "Title",
    "Importance",
    "Category",
    "Summary",
    "BusinessInsight",
    "ProcessStatus",
    "VideoUrl"
)

$viewSpecs = @(
    @{
        Title  = "重要度：高（必視聴）"
        Fields = $defaultFields
        Query  = "<OrderBy><FieldRef Name='PublishedAt' Ascending='FALSE'/></OrderBy><Where><Eq><FieldRef Name='Importance'/><Value Type='Choice'>高</Value></Eq></Where>"
    },
    @{
        Title  = "AI・生成AI関連"
        Fields = $defaultFields
        Query  = "<OrderBy><FieldRef Name='PublishedAt' Ascending='FALSE'/></OrderBy><Where><Contains><FieldRef Name='Category'/><Value Type='Text'>AI・生成AI</Value></Contains></Where>"
    },
    @{
        Title  = "テクノロジー・IT関連"
        Fields = $defaultFields
        Query  = "<OrderBy><FieldRef Name='PublishedAt' Ascending='FALSE'/></OrderBy><Where><Contains><FieldRef Name='Category'/><Value Type='Text'>テクノロジー・IT</Value></Contains></Where>"
    },
    @{
        Title  = "直近7日間の新着"
        Fields = $defaultFields
        Query  = "<OrderBy><FieldRef Name='PublishedAt' Ascending='FALSE'/></OrderBy><Where><Geq><FieldRef Name='PublishedAt'/><Value Type='DateTime'><Today OffsetDays='-7'/></Value></Geq></Where>"
    },
    @{
        Title  = "未分析一覧"
        Fields = @("PublishedAt", "ChannelName", "Title", "Category", "ProcessStatus", "VideoUrl")
        Query  = "<OrderBy><FieldRef Name='PublishedAt' Ascending='FALSE'/></OrderBy><Where><Eq><FieldRef Name='ProcessStatus'/><Value Type='Choice'>未分析</Value></Eq></Where>"
    }
)

$existingViews = Get-PnPView -List $ListName
foreach ($spec in $viewSpecs) {
    $existing = $existingViews | Where-Object { $_.Title -eq $spec.Title } | Select-Object -First 1
    if ($existing) {
        Set-PnPView -List $ListName -Identity $existing.Id -Fields $spec.Fields -Values @{ ViewQuery = $spec.Query; RowLimit = [uint32]50; Paged = $true } | Out-Null
        Write-Host "   [UPDATED] ビュー「$($spec.Title)」を更新しました" -ForegroundColor Green
    }
    else {
        Add-PnPView -List $ListName -Title $spec.Title -Fields $spec.Fields -Query $spec.Query -RowLimit 50 -Paged | Out-Null
        Write-Host "   [CREATED] ビュー「$($spec.Title)」を作成しました" -ForegroundColor Green
    }
}

Write-Host "`n完了しました！SharePoint リストを開いてビューとバッジ表示を確認してください。" -ForegroundColor Cyan
Disconnect-PnPOnline
