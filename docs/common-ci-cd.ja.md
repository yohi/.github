# 共通CI/CD Workflow利用ガイド

[English](common-ci-cd.md) · [導入ガイド](shared-ci-cd-adoption.ja.md) · [テンプレート](../templates/README.md)

> この文書は [英語版](common-ci-cd.md) の日本語訳です。差異がある場合は英語版を正とします。

Phase 1〜5の31本の `common-*` Reusable Workflowを対象とします。[Workflow定義](../.github/workflows/) がイベント、権限、入力、出力、実行時挙動の正本です。[導入スキル](../skills/shared-ci-cd/SKILL.md) は承認済みCommitから実契約を抽出できます。[CLI利用手順](../skills/shared-ci-cd/references/usage.md) のcatalogを参照してください。共通Self-test・Smoke、OCR、ラベル同期は31本のCatalogに含みません。

## 導入契約

テンプレートのREFは中央リポジトリのマージ済み・Owner承認済み40桁Commit SHAに置換します。イベント、ブランチ、権限、必須チェック、利用資格、Variables、Secretsは呼出側で設定し、自動継承しません。読み取り専用のPilotを推奨し、Phase 1・4の17本のみCLI生成対象、他14本は手動統合です。既存CIの意味と必須チェックを維持または明示的に移行します。

## Phase 1
| Workflow | 機能 |
| --- | --- |
| common-baseline | 以下4チェックの並列集約 |
| common-git-diff | 対象Git差分のWhitespace検査 |
| common-actionlint | GitHub Actions構文検査 |
| common-zizmor | オフラインWorkflowセキュリティ検査 |
| common-gitleaks | 全履歴のSecret検査・redact |

集約と個別チェックを重複適用しない。contents: read、pull_request_target 非対応。初回導入時の既存履歴Findingは個別判断。Dependabotは[設定テンプレート](../templates/dependabot.yml)のGitHub Actions ecosystemのみ既存設定に統合し、言語別設定は維持する。

## Phase 2
| Workflow | 入力 / 契約 | ベース |
|---|---|---|
| common-semgrep | 公開 p/default rules; upload_sarif=false が既定 | justice |
| common-trivy | fs、HIGH/CRITICAL、脆弱性・misconfig、upload_sarif=false | sibyl |
| common-snyk | Node package_file、SNYK_TOKEN、default-branch push 限定 | justice |
| common-codeql | language、build_mode (none/autobuild を対象言語に応じて選択) | sibyl |
| common-codecov | 同一 run の coverage-report artifact、report_file、CODECOV_TOKEN、default-branch push・信頼済みPRはopt-in | justice |
| common-sonarcloud | Coverage import既定有効、静的解析のみも選択可、SONAR_TOKEN、default-branch push・信頼済みPRはopt-in、自動解析ベースの例外 | justice |

Coverage は呼出側が生成し upload-artifact する。両 consumer は needs で同一runの生成 job の成功に依存させる。Coverage import時は sonar-project.properties に .common-coverage/<report_file> を対象言語の coverage path として設定する。Secrets は個別に渡し、secrets: inherit は使用しない。Fork PR への secret 供与なし。

### Coverageと静的解析の責任分担

CodecovはPatch/Project Coverage・未テスト行の分析主体、SonarCloudは信頼性・セキュリティ・保守性・重複等の静的解析主体。SonarへのCoverage情報連携は維持可能。同じCoverage指標を二重に必須化しない。既存のQuality Gate・Required ChecksはOwner承認なしに変更しない。Sonarの契約や既存GateでCoverage判定が必須なら、Sonarの判定を維持しCodecovをAdvisoryとする。[Codecov設定例](../templates/codecov.yml.example)はPatch 80%、Project低下なしを初期のinformational目標とし、自動でRequired化しない。サービスの契約・既存設定は導入前に確認する。

### SonarCloudの解析方式

SonarCloudのAutomatic Analysis（`sonarqubecloud` GitHub App）を `yohi/*` リポジトリの基本方式とする。default branchへのpushおよびPRで、CI Workflowの手順・`sonar-project.properties`・`SONAR_TOKEN` なしに `SonarCloud Code Analysis` チェックが作成される。自動解析を利用するリポジトリには `common-sonarcloud` や `sonarqube-scan-action` を追加しない。両方式は排他であり、`sonar-project.properties` が存在するとSonarQube Cloudが自動解析を拒否し、両方を実行すると解析が重複してCI側が失敗する。`common-sonarcloud` は、Ownerが自動解析を無効化しCIベースのスキャン・Coverage取込・カスタムスキャナ設定を必要とする場合のみの明示的例外とする。自動解析はPRを既定で対象とするが、CI例外は信頼済み同一repo作成者による `enable_pull_request: true` が必要であり、方式変更でPRチェックの挙動が変わる。

両coverage consumer（`common-codecov` と `common-sonarcloud`）の既定はdefault-branch pushのみ。`enable_pull_request: true` はdefault branch宛の同一repo pull_request、PR作成者が人間かつOWNER/MEMBER/COLLABORATORの場合のみ許可する。Fork・bot作成PR・pull_request_targetは対象外。同一repoに書込可能な開発者を信頼境界に含むもので、隔離や独立承認ではない。OwnerがPRのWorkflow/ソース実行、Token、外部送信、サービス利用資格を承認した場合に限り有効化する。呼出側は合成Merge SHAではなくPR head SHAをcheckoutし、同一runのレポートと並べてsource-sha.txt（SHA+改行）を保存する。ConsumerはcheckoutとPRのSHA markerを検証するが、署名付き証拠ではない。[PR導入例](../templates/common-coverage-pr.yml)参照。Forkテストはsecretなしで維持し、意図的にskipするCheckを必須化しない。

`common-sonarcloud`（自動解析を無効化した場合）に限る：Sonarの`import_coverage: false` はArtifact取得・検証を省略する。呼出側のCoverage path設定を除去し、既存Gateが許容することを確認し、適切なbuild/解析前提jobの成功に依存させる。既定trueで従来契約を維持する。`wait_for_quality_gate: true` は明示的にGateを待機し、既定falseでは非同期の解析提出を維持する（プロジェクト設定で独自に待機することは可能）。Upload/Scan成功とQuality Gate/Coverage達成は別。正確なCommitのサービスCheckを確認し、欠落・skip・未計算はPASSとしない。Ruleset・サービス・Secret・Gate条件は自動変更しない。

Codecov MCPは別途承認された場合のみ、既存レビューのread-only証拠としてPR head SHAのCoverage・未テスト行を取得する。欠落・古い結果をゼロCoverageやPASSとして扱わない。追加レビュー工程やMCP認証は本統合に必須ではない。

Semgrep/Trivy は upload_sarif=false でも caller の security-events: write が必要。SARIF Upload は別の明示 opt-in。CodeQL は actions: read、Code Scanning 利用資格と対応言語・build modeを確認。Fork PR の権限制限も確認する。Semgrep/Snyk/Sonar/Codecov/Trivy 等の外部サービス・ルール・DB取得は private repo のデータポリシーと Owner 承認を要する。Trivy DB・Semgrep rule registry・pip の推移依存・Snyk Docker tag 等は動的であり、完全なバイト再現性は未保証。スキャン結果を無条件で PASS 扱いにしない。

### Phase 2 サービス管理CLI

別CLIの [`services.py`](../skills/shared-ci-cd/references/service-management.md) は、1つのRepositoryを対象にGitHub Workflowの証拠、サービスAPI、確認可能なApp導入範囲、Secret名、Repository Variablesを調べる。CodecovとSonarQube CloudのAPI通信にはServiceの明示指定（または `--external`）が必要。Private Repositoryでは事前にデータ送信方針を確認する。推奨は設定変更の承認ではない。取得不能な情報は `UNKNOWN` とし、Workflowの存在、外部Project登録、Secretの存在、解析実行、Quality Gate結果を分けて扱う。既存連携は維持する。

新規Code Scanningでは、利用資格を確認できる場合にGitHub Native CodeQL Default Setupを優先する。CLIは期限付きでRepository Identityに結び付いた有効化・無効化Planを作成できる。Human OwnerがDigestを明示承認した場合のみApplyできる。Apply直前にIdentity、現在状態、Advanced Setup、利用資格、取得可能なBranch Protection状態を再確認する。Required Checksは変更しない。HTTP 202は `PENDING` であり、解析成功ではない。個人所有Private Repositoryは無料CodeQLの対象外、Organization所有Private Repositoryの資格は確認できなければ不明とする。

CodecovのAPI Access Tokenと `CODECOV_TOKEN` は別の認証情報。`common-codecov` が固定するAction RevisionはOIDCを公開資料でサポートしているが、CallerとReusable Workflowの権限関係を安全に変更する別途承認が必要なため、`id-token: write` の追加は保留。既存Token認証とWorkflow動作は変更しない。

SonarQube CloudはAutomatic Analysisを既定とする。公開Project Search APIで同じ名前の候補が返る場合があるが、GitHub RepositoryとのBindingは確認できない。そのため解析・Quality Gateは `UNKNOWN` とする。Project Import、Binding、解析方式の変更、非公開APIは自動化しない。安全なProject URLを作れない場合は推測せず、公式入口を使った範囲限定の手動設定ガイドを出す。SonarCloudの手動操作待ちは独立したサービスの調査を停止しない。ポリシー、CLI、認証の詳細は上記の英語正本を参照。`services.py` はOfflineの `cli.py` と分離している。

## Phase 3
| Workflow | 契約 |
| --- | --- |
| common-release-please | root manifest 型、release_created / tag_name 出力、任意ラベル駆動 |
| common-release-version-guard | 同一repo Release Please PR、既存タグ必須、label mode一致 |
| common-publish-npm | Release/Tag/Build Artifact検証、owner scope GitHub Packages公開 |
| common-release-assets | Release/Tag/Build Artifact検証、上書きなし |

common-release-please の通常Release Jobは default branch push のみ。label_driven=true の独立したLabel PR Jobは default branch push または default branch の workflow_dispatch で起動する。dispatch は既存の同一repo・default branch宛の release-please-- PR が一意に存在し、起動者・再実行者とreleaseラベル付与者に write/maintain/admin 権限があり、有効なラベル選択が存在する場合のみ更新する。起動SHAと最新default branch SHAの不一致は拒否し、PR headコードをcheckout/実行しない。dispatch ではタグ・Releaseを生成しない。初回bootstrap（比較タグなし）は個別判断。既存タグがある場合は push で Release PR を生成し、必要なラベルをすべて付与後、Actionsの Run workflow で default branch を選択して実行する。label_driven=true をGuardにも設定する。GITHUB_TOKEN によるPR生成・更新後は必要に応じてPR上の Approve workflows to run をwrite権限者が実施し、最新HEADの必須チェック成功後にmergeする。承認待ち・skip・未実行をPASS扱いしない。PR作成許可はOwner設定。既存の pull_request_target caller は新しい共通pinへの更新と同時に dispatch へ移行し、caller固有のbootstrap/if条件も更新する。旧pinは自動変更されない。Guardのチェック名と必須設定を維持し、GitHub App/PAT追加やポリシー緩和は別途承認とする。source scripts は justice e600b2522596918c9eded117050b40060302a715 から移植し workflow に埋め込む。API確認と更新の間に外部変更が起きる競合は残るため、最終ラベル・HEADとGuardをmerge前に確認する。

ラベル駆動Release導入時は、[機能別ラベル同期手順（英語正本）](repository-label-sync.md#opt-in-release-labels)に従って対象リポジトリだけに固定7種類を生成する。対象への書き込みを明示承認された導入工程として実施し、通常のReleaseや新規リポジトリにはリリース用ラベルを一律配布しない。

dispatch の対象束縛は `include-component-in-tag: false`、root単一Node package、package/manifest一致、既定管理ラベル、`separate-pull-requests` 未指定またはtrueに限定する。対応する設定キーは `$schema`、`packages`、`release-type`、`prerelease`、`include-component-in-tag`、`separate-pull-requests`（最後はtop-levelのみ、root packageは `release-type`、`prerelease`、`include-component-in-tag` のみ）。その他の設定、plugin、複数/group package、独自component/管理ラベル、JSON欠落・symlink、曖昧な名前はdispatch拒否。v17.6.0ではtagにcomponentを含めなくてもPR branchは正規化したNode package名を含む。書込みCLIの直前にbaseを限定せず全OPEN PRをページングで再取得し、正確な候補head・owner:head、認可済み同一repo/default-base PR番号の一意性、既定 `autorelease: pending`（snapshot/snooze/taggedなし）、認可済みreleaseラベル不変、標準の単一releaseリンク付きversion本文を検証する。既存overflow・HTML・認識不能本文は拒否する。静的に判定可能なfallbackを防止する事前検証であり、上流CLIのatomicなPR番号束縛ではない。最終確認後の外部競合は残る。新たに生成されるoverflow本文はRelease Pleaseの通常の補助notes branch動作を伴い得る。push経路とGuardは変更しない。[上流の対象選択](https://github.com/googleapis/release-please/blob/v17.6.0/src/manifest.ts#L970-L1084)、[Node branch生成](https://github.com/googleapis/release-please/blob/v17.6.0/src/strategies/base.ts#L175-L204)、[code-suggesterのhead照合](https://github.com/googleapis/code-suggester/blob/v5.0.0/src/github/open-pull-request.ts)参照。

common-publish-npm と common-release-assets は同一 workflow run 内で release job と trusted build/test job の成功を needs で要求すること。tag は release-please の tag_name、release_created == 'true' を呼出側で条件にする。artifact_name と asset_file は caller が渡す。GitHub Packages は owner scope、root package/manifest/tag 一致、同一 tag commit、GitHub registry、ignore-scripts を検証する。dist tag は stable=latest, prerelease=next。公開済み asset を上書きしない。GITHUB_TOKEN による release 作成が別 workflow を自動起動することを前提にしない。package build は caller 固有のため実装しない。release 生成、package publish、asset upload は個別 opt-in。

## Phase 4 — 言語別 CI / Docker / Offline

すべて caller の checkout を対象とする Linux hosted runner、contents: read、Secrets なし、pull_request_target 非対応。caller の commands は実行するコードそのものであり、外部の入力・コメント・PR title 等から組み立てない。working_directory は workspace 内。artifact_name / artifact_path (workspace 相対) は両方指定する場合のみ保存。機密・環境ファイルを含めない。CLIのパス制限は実行時の隔離保証ではなく、生成されたSymlinkが意図したArtifactディレクトリ外を参照する残余リスクがある。runner の実環境や全推移依存の完全固定は保証しない。OS matrix、固有 E2E、追加 SDK、特殊ネイティブビルドは caller 側。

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

Cloudflare・Pages・Bitbucketは opt-in の配備・配布Job。default branch push または workflow_dispatch (Bitbucketはworkflow_dispatchのみ)。同一runのcaller-owned build/test成功にneedsで依存させ、最新default branch SHAをAPIで確認し古いrunを失敗として停止する。Environment protectionはcaller Ownerの設定が必要で、自動有効化しない。GitHubと外部サービスのatomic CASはなく、確認後のHEAD変更は残余リスク。Healthは配備ではなく読み取り専用Probeで、payloadやfreshness APIチェックは不要。scheduleでも単独実行可能。配備後の確認では成功したdeployに依存させる。

| Workflow | 契約 | ベース |
|---|---|---|
| common-deploy-cloudflare | production environment、同一 run の artifact、明示 account/worker、Wrangler exact version | markview / vpn-orbit |
| common-deploy-pages | github-pages environment、公式 Pages artifact、page_url output | agent-compass |
| common-deploy-bitbucket | bitbucket-distribution environment、現行 SHA の published tag、非 force atomic branch/tag push | nexus / akane |
| common-deploy-health | default branch push / workflow_dispatch / schedule、public HTTPS の status / 任意 SHA256、redirect なし、credential なし | agent-compass |

Cloudflare / Bitbucket は artifact_name (default deployment-payload) の直下に source-sha.txt (GITHUB_SHA + newline) と payload/ (承認済み配備ファイルのみ) が必要。caller が actions/upload-artifact で同一 run にアップロードし、hidden files が必要なら staging 内容を精査の上 include-hidden-files を有効にする。SHA marker は caller との契約であり独立した署名ではない。payload は symlink、特殊ファイル、.git、.gitmodules を拒否。Secret、個人情報、ビルドキャッシュを artifact に含めない。Cloudflare は prebuilt Worker / assets と信頼済み Wrangler config、既存の Worker 名を明示。外部 API token は対象 account/Worker に必要な最小権限、config による build hook / bindings 変更は caller が承認する。vpn-orbit 固有の KV / secrets-file / identity approval は移植しない。

Pages は caller が actions/upload-pages-artifact で github-pages artifact を作成する。pages: write、id-token: write が caller に必要。Bitbucket は現行の公開済みTagと空でないToken/Userを必要とし、既存 remote history を保ち、新規 commit/tag を atomic push (server が非対応なら失敗) する。既存 tag は拒否し、自動上書き・force push・市場 catalog 更新は行わない。過去 release の再配布は対象外。health は public HTTPS のみ、secret や private endpoint を指定しない。preview endpoint の確認にも使用可能だが preview provisioning、D1 migrations、production traffic 切替/復元、Deno Deploy、AWS deploy は個別 workflow に残す。

## Development and validation

中央リポジトリのCheckoutで、承認済み開発依存関係を使用します。

| Suite | ローカルコマンド・範囲 |
| --- | --- |
| 共通Workflow構文 | actionlint .github/workflows/common-*.yml |
| Release Policy | node --test tests/common-release/*.test.mjs |
| 埋込Policy・Release Context | python3 -m unittest discover -s tests/common-release -p 'test_*.py' (bash、git、jqが必要) |
| Phase 4–5 Contract | uv run --with PyYAML==6.0.3 python -m unittest discover -s tests/common-ci -p 'test_*.py' |
| 導入Skill | uv run --with PyYAML==6.0.3 python -m unittest discover -s tests/shared-ci-cd -v (想定originを持つ中央repoのcommit済みCheckout) |
| Label Controller | [Local tests](repository-label-sync.md#local-tests) |
| 差分品質 | git diff --check、staged差分も個別確認 |

[共通Self-test](../.github/workflows/common-workflows-test.yml) は構文・Release・契約テスト、[CI Smoke](../.github/workflows/common-ci-smoke.yml) はnpm/Python/Shell/2 Shardの実呼出し、[Skill Self-test](../.github/workflows/shared-ci-cd-skill-test.yml) は隔離Git Fixtureと自身の構文検査を実施します。Consumer全体の実行検証ではありません。他の言語・コンテナ、外部Upload、実Release/Publish/Deploy、Bitbucket Atomic対応は個別承認に基づき確認します。移行検証のためだけに実サービス操作を実行しないでください。テスト対象の正確なRevisionの実行結果を参照し、未実行・SkipをPASSとしません。
