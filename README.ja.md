# 共通GitHub基盤

[English](README.md)

> この文書は [英語版](README.md) の日本語訳です。内容に差異がある場合は英語版を正とします。

`yohi` 配下のリポジトリに向けた、GitHub共通設定・再利用可能なCI/CD Workflow・導入支援ツールの中央管理基盤です。

## 利用目的別ガイド

| 目的 | 参照先 |
| --- | --- |
| AIエージェントでCI/CDを追加・移行する | [共通CI/CD導入ガイド](docs/shared-ci-cd-adoption.ja.md) |
| 共通Workflowを直接呼び出す | [共通CI/CD利用契約](docs/common-ci-cd.ja.md)・[テンプレート](templates/README.md) |
| 固定SHAを更新する | [導入ガイドの更新・復帰手順](docs/shared-ci-cd-adoption.ja.md#update-and-rollback) |
| Repositoryラベルを同期する | [ラベル同期](docs/repository-label-sync.md) |
| ドキュメントを標準化する | [ドキュメントアーキテクチャ標準](docs/documentation-architecture.ja.md) |
| Dot・AIエージェントでPRレビューする | [共通PRレビュー契約（英語正本・承認済みSHAで利用）](review/policy.md) |
| 既存OCR連携を理解する | [Legacy OpenCodeReview](docs/open-code-review-setup.md) |

## このリポジトリの使い方

CI/CD導入は[導入ガイド](docs/shared-ci-cd-adoption.ja.md)の読み取り専用調査から始めます。承認済みのマージCommit SHAを選び、プロジェクト固有の検査を維持します。生成された計画・正確な差分を承認してから反映します。最初の成功条件は、対象を変更せずに候補一覧を取得できることです。

共通Workflowは明示的に呼び出すことで利用できます。`yohi` 配下というだけでWorkflow、Dependabot、スキル、権限、Secrets、必須チェックが自動設定されることはありません。ラベル同期はGitHub Appのインストール範囲を対象とする別の中央コントローラーです。

## 提供機能

| 領域 | 共通Workflow数 | CLIによるCaller生成 |
| --- | ---: | --- |
| Baseline | 5 | 対応 |
| Security・Coverage | 6 | 手動統合 |
| Release・公開 | 4 | 手動統合 |
| 言語別CI・コンテナ・隔離テスト | 12 | 対応 |
| Deploy・配布・HTTPS Health | 4 | 手動統合 |
| 合計 | 31 | 17本が生成対象・14本が手動統合 |

生成対象であることは承認や互換性の証明ではありません。[shared-ci-cdスキル](skills/shared-ci-cd/SKILL.md)と決定的なCLIは、承認済みCommitから実契約を抽出します。選択条件は[移行ポリシー](skills/shared-ci-cd/references/migration-policy.md)を参照してください。

## 安全性と運用境界

- 共通Workflowは明示承認済みの完全なCommit SHAに固定し、呼出元の権限、Trigger、必須チェック、外部データ取扱い、Artifact契約を確認します。
- CLIは読み取り専用の独立Callerを1計画1ファイルで生成します。Secretsアクセス、デプロイ、マージ、リモートGit参照変更は行いません。
- Release、Deploy、外部スキャン、公開には個別の統合判断とサービス操作の承認が必要です。移行検証のためだけに実デプロイしないでください。
- Legacy OCRは31本のCatalog外です。信頼境界の別途確認が済むまでは新規導入を保留します。[既存OCRガイド](docs/open-code-review-setup.md)参照。

## ドキュメント

- [共通CI/CD](docs/common-ci-cd.ja.md)
- [導入ガイド](docs/shared-ci-cd-adoption.ja.md)・[CLI Reference](skills/shared-ci-cd/references/usage.md)・[代替プロンプト](skills/shared-ci-cd/references/fallback-prompt.md)
- [テンプレート一覧](templates/README.md)
- [ドキュメントアーキテクチャ標準](docs/documentation-architecture.ja.md)・[English](docs/documentation-architecture.md)
- [ラベル同期](docs/repository-label-sync.md)
- [Legacy OCR](docs/open-code-review-setup.md)・[過去のレビュー構想](docs/ai-code-review-architecture.md)

## 開発・検証

featureブランチで作業します。[開発・検証](docs/common-ci-cd.ja.md#development-and-validation)に既存テストとその限界をまとめています。Workflow YAML、CLI、Catalog Policy、ラベル定義が機械可読な契約の正本です。人間向けドキュメントの正本は英語、日本語は派生翻訳とします。
