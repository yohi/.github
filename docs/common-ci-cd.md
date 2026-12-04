# 共通 CI/CD — Phase 1–3

対象は reusable workflow の提供のみ。既存 OCR / ラベル同期は不変。他のリポジトリへの配備、公開、本番デプロイは実施しない。

## Phase 1
common-baseline は git-diff、actionlint、zizmor (offline)、Gitleaks (full history, redacted) を並列実行。初回導入時の既存履歴 Finding は個別判断。Dependabot は templates/dependabot.yml をコピーし、言語別設定は各 repo が維持する。REF は承認済み 40 桁 SHA に置換する。呼出側で push / pull_request 等を設定する。pull_request_target では呼ばない。

## Phase 2
| Workflow | 入力 / 契約 | ベース |
|---|---|---|
| common-semgrep | 公開 p/default rules; upload_sarif=false が既定 | justice |
| common-trivy | fs、HIGH/CRITICAL、脆弱性・misconfig、upload_sarif=false | sibyl |
| common-snyk | Node package_file、SNYK_TOKEN、default-branch push 限定 | justice |
| common-codeql | language、build_mode (none/autobuild を対象言語に応じて選択) | sibyl |
| common-codecov | 同一 run の coverage-report artifact、report_file、CODECOV_TOKEN、default-branch push 限定 | justice |
| common-sonarcloud | 同一 run の coverage-report artifact、report_file、SONAR_TOKEN、default-branch push 限定 | justice |

Coverage は呼出側が生成し upload-artifact する。両 uploader は needs で生成 job の成功に依存させる。SonarCloud は repo の sonar-project.properties に .common-coverage/<report_file> を対象言語の coverage path として設定する。Secrets は個別に渡す。Fork PR への secret 供与なし。SARIF は明示 opt-in、caller の security-events: write が必要。CodeQL は対応言語と契約を確認すること。Semgrep/Snyk/Sonar/Codecov は外部通信があるため private repo は Owner の許可を要する。Trivy DB・Semgrep rule registry・pip の推移依存・Snyk Docker tag 等は動的であり、完全なバイト再現性は未保証。スキャン結果を無条件で PASS 扱いにしない。

## Phase 3
common-release-please は default branch push のみ。root manifest 型 Release Please を対象とする。label_driven は opt-in で、同じブランチの release PR を対象に justice のラベル resolver / version guard を使用する。label_driven=true の場合のみ、caller が pull_request_target の labeled/unlabeled を明示的に設定すれば、同一 repo の release PR に対する write 権限のある sender のラベル操作に反応する。PR head のコードは checkout/実行しない。初回リリースで比較対象タグがない場合は version guard が停止するため、既存タグのあるプロジェクトを対象とし、新規 bootstrap は個別判断。ラベルを使う場合 guard 側も label_driven=true にする。Release PR の guard 成功を merge 条件にするのは呼出側 Owner の責務。source scripts は justice e600b2522596918c9eded117050b40060302a715 から移植し workflow に埋め込み、caller の未信頼コードを実行しない。

common-publish-npm と common-release-assets は同一 workflow run 内で release job と trusted build/test job の成功を needs で要求すること。tag は release-please の tag_name、release_created == 'true' を呼出側で条件にする。artifact_name と asset_file は caller が渡す。GitHub Packages は owner scope、root package/manifest/tag 一致、同一 tag commit、GitHub registry、ignore-scripts を検証する。dist tag は stable=latest, prerelease=next。公開済み asset を上書きしない。GITHUB_TOKEN による release 作成が別 workflow を自動起動することを前提にしない。package build は caller 固有のため実装しない。release 生成、package publish、asset upload は個別 opt-in。

## 配備例
 templates/ を参照。各 caller で permissions を明示する。common baseline は contents: read。セキュリティ用の write 権限を要する workflow は fork PR の権限制限に従う。GitHub App、Secrets、rulesets、契約、利用料金は別途設定が必要。

## 検証
common-workflows-test は actionlint と移植した release policy tests、埋め込み一致確認を実行する。実サービスへの upload / release / publish の live test は対象外。新規 zizmor / Gitleaks、固定ツール版は導入時に動作確認する。既存リポジトリへの適用前に実際の呼出 CI を検証する。


## Phase 4 — 言語別 CI / Docker / Offline

すべて caller の checkout を対象とする Linux hosted runner、contents: read、Secrets なし、pull_request_target 非対応。caller の commands は実行するコードそのものであり、外部の入力・コメント・PR title 等から組み立てない。working_directory は workspace 内。artifact_name / artifact_path (workspace 相対) は両方指定する場合のみ保存。機密・環境ファイルを含めない。runner の実環境や全推移依存の完全固定は保証しない。OS matrix、固有 E2E、追加 SDK、特殊ネイティブビルドは caller 側。

| Workflow | 機能 | ベース |
|---|---|---|
| common-ci-node | npm ci、install scripts は opt-in、caller commands | herdr-opencode-child-panes |
| common-ci-bun | frozen Bun lock、install scripts は opt-in | sibyl |
| common-ci-python | Python 標準ライブラリ / 任意の hash-locked requirements | agent-compass |
| common-ci-python-uv | uv sync --locked、commands では uv run --locked を推奨 | aws-cost-name-tagger |
| common-ci-rust | cargo fetch --locked、caller cargo test/clippy --locked | justice |
| common-ci-shell | Bash、任意 Zsh、caller の syntax/test | Pi |
| common-ci-deno | deno install --frozen、caller task | octg |
| common-ci-terraform | fmt/init -backend=false/validate、lockfile 必須 | shared-mfa-terraform |
| common-ci-browser | npm locked install + project-local Playwright Chromium | markview |
| common-ci-test-shards | npm、1–8 shard、SHARD_INDEX/SHARD_TOTAL、aggregate gate | nexus |
| common-ci-docker | Compose config 任意、build、任意の非root隔離 smoke | chatgpt-mcp-tunnel |
| common-ci-offline | digest 固定 image、network none、read-only、非root 1000 | aws-cost-name-tagger / mcp-bridge-workers |

Terraform provider download と Docker pull/build はネットワーク接続する。offline はコンテナ実行時のネットワーク隔離であり runner 全体の air-gap ではない。任意コマンドは /bin/sh 対応が必要、読み取り専用 workspace への書き込み不可、出力は /tmp。Docker/Compose は認証情報や socket を渡さない。Docker image に VOLUME がある場合は匿名 volume が writable になり得るため、厳密な完全 read-only 保証には caller による image 検査が必要。AWS API、Terraform plan/apply、公開・push は Phase 4 に含めない。

## Phase 5 — Deployment / Distribution

すべて opt-in。caller の default branch push または workflow_dispatch のみ (Bitbucket は workflow_dispatch のみ)。必ず同一 run の caller-owned build/test job の成功に needs で依存させる。deployment job は最新 default branch SHA を API で確認、古い run を失敗として停止。環境 protection は caller repository の Owner が設定する。GitHub と外部サービス間の atomic CAS はないため確認後の HEAD 変更は残余リスク。

| Workflow | 契約 | ベース |
|---|---|---|
| common-deploy-cloudflare | production environment、同一 run の artifact、明示 account/worker、Wrangler exact version | markview / vpn-orbit |
| common-deploy-pages | github-pages environment、公式 Pages artifact、page_url output | agent-compass |
| common-deploy-bitbucket | bitbucket-distribution environment、現行 SHA の published tag、非 force atomic branch/tag push | nexus / akane |
| common-deploy-health | public HTTPS の status / 任意 SHA256、redirect なし、credential なし | agent-compass |

Cloudflare / Bitbucket は artifact_name (default deployment-payload) の直下に source-sha.txt (GITHUB_SHA + newline) と payload/ (承認済み配備ファイルのみ) が必要。caller が actions/upload-artifact で同一 run にアップロードし、hidden files が必要なら staging 内容を精査の上 include-hidden-files を有効にする。SHA marker は caller との契約であり独立した署名ではない。payload は symlink、特殊ファイル、.git、.gitmodules を拒否。Secret、個人情報、ビルドキャッシュを artifact に含めない。Cloudflare は prebuilt Worker / assets と信頼済み Wrangler config、既存の Worker 名を明示。外部 API token は対象 account/Worker に必要な最小権限、config による build hook / bindings 変更は caller が承認する。vpn-orbit 固有の KV / secrets-file / identity approval は移植しない。

Pages は caller が actions/upload-pages-artifact で github-pages artifact を作成する。pages: write、id-token: write が caller に必要。Bitbucket は既存 remote history を保ち、新規 commit/tag を atomic push (server が非対応なら失敗) する。既存 tag は拒否し、自動上書き・force push・市場 catalog 更新は行わない。過去 release の再配布は対象外。health は public HTTPS のみ、secret や private endpoint を指定しない。preview endpoint の確認にも使用可能だが preview provisioning、D1 migrations、production traffic 切替/復元、Deno Deploy、AWS deploy は個別 workflow に残す。

## Phase 4–5 検証

common-workflows-test で actionlint と contract tests、common-ci-smoke で実際の local reusable invocation (npm / Python / Shell / 2 shards) を実行する。その他の言語 CI、Docker pull/build、外部デプロイ、Bitbucket atomic push、Pages/Cloudflare API の実動作は caller pilot まで未検証。実サービス操作は今回承認範囲外。
