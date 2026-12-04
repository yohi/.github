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
