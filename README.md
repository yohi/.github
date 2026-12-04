# .github

`yohi` 配下の全リポジトリに対する GitHub 共通設定・再利用ワークフローを管理するリポジトリ。

## 含まれるワークフロー

| ワークフロー | 説明 |
|---|---|
| [`ocr-review.yml`](./.github/workflows/ocr-review.yml) | OpenCodeReview を実行する **Reusable Workflow** (workflow_call) |
| [`caller-example.yml`](./.github/workflows/caller-example.yml) | dotfiles などの各リポジトリに配置する呼び出し側サンプル |
| [`sync-labels.yml`](./.github/workflows/sync-labels.yml) | GitHub App を使い、共通ラベル定義を `yohi/*` の対象リポジトリへ同期 |

## ドキュメント

- [Documentation Architecture Standard](./docs/documentation-architecture.md) / [日本語](./docs/documentation-architecture.ja.md) — `yohi/*` における README、SPEC、AGENTS、`docs/` の責務、命名、言語、SSOT の共通標準
- [Repository Label Sync](./docs/repository-label-sync.md) — GitHub App の権限、Secrets/Variables、同期ルール、dry-run、障害時の挙動
- [OpenCodeReview GitHub Actions セットアップガイド](./docs/OPEN_CODE_REVIEW_SETUP.md) — 呼び出し側の Secrets 設定、Reusable Workflow の `with:` パラメータ、トラブルシューティングなど


## 共通 CI/CD (Phase 1–3)

- [共通 CI/CD 利用契約](./docs/common-ci-cd.md)
- [呼び出しテンプレート](./templates/)
- `common-*` reusable workflows: baseline / security / coverage / release / package publish / release assets.

## 共通 CI/CD (Phase 4–5)

- 言語別 CI、Docker、隔離テスト、分割テスト: `common-ci-*`
- Cloudflare / Pages / Bitbucket / HTTPS health: `common-deploy-*`
- [利用契約・制約](./docs/common-ci-cd.md) / [呼び出しテンプレート](./templates/)

## 共通CI/CD 導入・移行スキル

- [shared-ci-cd Agent Skill](./skills/shared-ci-cd/SKILL.md)
- [CLI利用手順](./skills/shared-ci-cd/references/usage.md) / [移行ポリシー](./skills/shared-ci-cd/references/migration-policy.md)
- [スキル非対応エージェント向けプロンプト](./skills/shared-ci-cd/references/fallback-prompt.md)

31本の共通Workflowの契約を承認済みCommitから抽出し、対象リポジトリの調査、候補提示、承認用差分生成、限定適用、検証を行う。自動適用はread-onlyのstandalone callerのみ。Release/Deploy/Secrets連携は個別判断とし、既存CIの無条件削除や外部書込みは行わない。
