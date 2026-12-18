# HydroFluoDroid

一個 F-Droid 軟體源，收錄 AcideFluorhydrique 開發或參與過的 app。APK 直接取自各 app 自己的 release，
這裡不重新編譯。

軟體源地址：

```
https://acidefluorhydrique.github.io/HydroFluoDroid/repo
```

## 運作方式

```
apps.yml ──► scripts/collect.py plan   列出每個 app 最新 release 裡要收錄的 APK
         ──► scripts/collect.py fetch  下載、核對大小和 SHA-256，寫 fdroid/metadata
         ──► fdroid update             產生並簽名索引（fdroid/config.yml）
         ──► GitHub Pages              以部署產物發布，APK 不進 git
```

`.github/workflows/publish.yml` 在以下時候執行：

- push 到 `main` 且改了 `apps.yml`、`fdroid/`、`scripts/` 或這個 workflow：一定發布；
- 手動執行（Actions → Publish F-Droid repository → Run workflow）：一定發布；
- 每 6 小時一次，或 app 倉庫發來 `app-released`：只在要收錄的 APK 和已發布的不同時才發布。

## 第一次設定

### 1. 軟體源簽名金鑰

F-Droid 用這把金鑰辨認軟體源；**之後不能換**，換了用戶就得刪掉軟體源重新添加。
可以沿用 Forkray（v2rayNG）那把，也可以為 HydroFluoDroid 另建一把：

```sh
keytool -genkeypair -keystore hydrofluodroid.jks -storetype PKCS12 \
  -alias hydrofluodroid -keyalg RSA -keysize 4096 -validity 10000 \
  -dname "CN=HydroFluoDroid"
base64 -w0 hydrofluodroid.jks > keystore.b64     # macOS: base64 -i hydrofluodroid.jks
```

把 `.jks` 備份在安全的地方，不要提交進倉庫。

### 2. Secrets

Settings → Secrets and variables → Actions → New repository secret：

| 名稱 | 內容 |
| --- | --- |
| `FDROID_REPO_KEYSTORE_BASE64` | `keystore.b64` 的內容 |
| `FDROID_REPO_KEY_ALIAS` | 別名，例如 `hydrofluodroid` |
| `FDROID_REPO_KEYSTORE_PASSWORD` | keystore 密碼 |
| `FDROID_REPO_KEY_PASSWORD` | 金鑰密碼（PKCS12 下和上面相同） |

### 3. Pages

Settings → Pages → Build and deployment → Source 選 **GitHub Actions**。

### 4. 第一次發布

Actions → Publish F-Droid repository → Run workflow。完成後在手機上添加軟體源：

```
https://acidefluorhydrique.github.io/HydroFluoDroid/repo?fingerprint=<指紋>
```

指紋是簽名證書的 SHA-256（去掉冒號），可以這樣看：

```sh
keytool -list -v -keystore hydrofluodroid.jks -alias hydrofluodroid | grep SHA256
```

## 新增或調整 app

編輯 `apps.yml`，每個欄位的意思寫在檔案開頭。常用的：

- `include` / `exclude`：用檔名萬用字元挑 APK。如果 release 同時有 universal 和按 ABI 分開的 APK，
  要排除 universal：它們的 versionCode 一樣，F-Droid 只會留其中一個。
- `keep`：保留幾個版本（預設 1）。
- `fastlane`：來源倉庫裡 fastlane 資料夾的路徑，用來帶上說明、圖示和截圖。
- `metadata`：直接寫 `Name`、`Summary`、`License`、`Categories` 等。

超過 `max_mb`（預設 100 MiB）的 APK 會被略過並在 Actions 裡留下警告，Chromium、Firefox 這類就不收錄。

**空間：** GitHub Pages 整個站點上限 1 GB。超過 900 MiB 時 workflow 會警告，這時把大 app 的 `keep` 調小。

## 讓 app 發版後馬上更新（可選）

不設定也可以，最多 6 小時就會被定時任務撿到。要即時更新，在 app 倉庫的 release workflow
最後加一步，並在那個倉庫放一個 secret `HYDROFLUODROID_TOKEN`：一個只對 HydroFluoDroid 有
**Contents: Read and write** 權限的 fine-grained token。

```yaml
      - name: Tell HydroFluoDroid
        env:
          GH_TOKEN: ${{ secrets.HYDROFLUODROID_TOKEN }}
        run: gh api repos/AcideFluorhydrique/HydroFluoDroid/dispatches -f event_type=app-released
```

Codeberg 上的 app（guandan）只靠定時任務更新。

## 在本機試跑

```sh
pip install fdroidserver==2.4.5
python3 scripts/collect.py plan            # 只看會收錄哪些 APK，寫到 plan.json
python3 scripts/collect.py fetch           # 下載到 fdroid/repo
cd fdroid && fdroid update                 # 需要 keystore.jks、Android SDK 的 apksigner 和上面的環境變數
```
