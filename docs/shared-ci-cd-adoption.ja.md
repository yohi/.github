# 共通CI/CD導入ガイド

[English](shared-ci-cd-adoption.md) · [Workflowガイド](common-ci-cd.ja.md)

> この文書は [英語版](shared-ci-cd-adoption.md) の日本語訳です。差異がある場合は英語版を正とします。

## 最初の成功条件：読み取り専用の候補取得

Git、Python 3.11以上、uv（またはPyYAML 6.0.3を導入済みのPython）、信頼できる対象repoのCheckoutが必要です。actionlint推奨。中央repoは別Checkoutとします。CLI自身はfetchしませんが、clone・uv初回依存取得では通信が発生し得ます。

明示承認されたマージ済みSHAを選びます。最新masterやfeature branchを自動承認しません。中央repoの新規Checkout例（新しいディレクトリを選択）：

```bash
git clone https://github.com/yohi/.github.git "$HOME/shared-github-infra"
git -C "$HOME/shared-github-infra" fetch origin master
git -C "$HOME/shared-github-infra" log -1 --format='%H' origin/master
```

公式のマージ履歴と承認済みSHAを照合し、次の変数を設定します（プレースホルダーは実値に置換）。

```bash
SOURCE="$HOME/shared-github-infra"
SOURCE_REF="APPROVED_FULL_COMMIT_SHA"
TARGET="/absolute/path/to/target-repository"

git -C "$SOURCE" merge-base --is-ancestor "$SOURCE_REF" origin/master &&
  git -C "$SOURCE" switch --detach "$SOURCE_REF"
```

確認やcheckoutが失敗したら停止します。ローカル変更の破棄・既存Checkoutの上書きは禁止です。スキル本体とCatalog Policyも信頼済みRevisionから取得します。CLIのorigin照合はリモート認証ではありません。

```bash
uv run --script "$SOURCE/skills/shared-ci-cd/scripts/cli.py" recommend \
  --repo "$TARGET" --source "$SOURCE" --source-ref "$SOURCE_REF"
```

成功時はJSONのInventoryと31件の候補、既存参照、HOLD項目が表示されます。対象ファイルは変更しません。Inventoryはcommit済みHEADのみ、dirty状態は報告するが未コミット内容は調査しません。これはCLI直接利用の経路で、Agent Skillの導入は必須ではありません。

## AIエージェントへのスキル導入

信頼済みCheckoutの `skills/shared-ci-cd` ディレクトリ全体をコピーします。SKILL.md単体では不足します。インストールだけのために対象repoを変更しないようuser-levelを推奨し、同名スキルの重複を避けます。以下は各社公式仕様で確認した配置先であり、このスキルの各インストール済みバージョンでの実ロードは未検証です。

| Agent | user-level配置例 | 公式資料 |
| --- | --- | --- |
| OpenCode | ~/.config/opencode/skills/shared-ci-cd（~/.agents/skills/shared-ci-cdも対応） | [Skills](https://opencode.ai/docs/skills/) |
| Claude Code | ~/.claude/skills/shared-ci-cd | [Agent Skills](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) |
| Codex | ~/.agents/skills/shared-ci-cd | [Build skills](https://learn.chatgpt.com/docs/build-skills) |

選択した1箇所へのコピー例。既存ディレクトリ・Symlinkがあれば停止し、更新は別途確認します。

```bash
(
  set -eu
  DEST="$HOME/.agents/skills/shared-ci-cd"
  test ! -e "$DEST" && test ! -L "$DEST" || exit 1
  mkdir -p "$(dirname "$DEST")"
  cp -a "$SOURCE/skills/shared-ci-cd" "$DEST"
)
```

利用Agentに応じて表のパスに変更します。shared-ci-cdが検出されることを確認し、必要なら再ロード・再起動します。Codexは /skills または $ mentionで選択。他のAgentではshared-ci-cdの使用を明示し、読み込んだSKILL.mdのパスを確認します。利用できない場合は[代替プロンプト](../skills/shared-ci-cd/references/fallback-prompt.md)と信頼済みCLIを使用。検出だけのために権限を拡大しません。

## 計画・承認・適用

対象repoで次のようにAgentに依頼します。

> shared-ci-cdを使用して現状を調査し、承認済みsource SHAへの移行計画を提示してください。既存チェックを維持し、ADD/REPLACE/PRESERVE/HOLDに分類、正確な差分と計画Digestを提示して適用前に停止してください。

Spec形式やコマンドの正本は[CLI Reference](../skills/shared-ci-cd/references/usage.md)です。承認済みのcleanなfeature/またはfeat/ブランチ、対象外の計画ファイル、明示承認済みDigestを使用。最初はBaselineまたは言語別CIを1ファイル追加し、理由なく既存チェックを重複させません。

31本のCatalogのうち17本は独立read-only Caller生成対象、Security/Coverage/Release/Deployの14本は手動統合です。[移行ポリシー](../skills/shared-ci-cd/references/migration-policy.md)参照。生成器はテスト置換の意味的安全性を保証しません。commit済み既存Workflowに解析不能なものが1件でもあれば（未対応YAML Merge Keyを含む）、ADDを含め全計画生成を拒否します。そのWorkflowを維持し、別途承認された手動統合、または本当に必要な場合に別途YAMLを是正します。ガードを無効化しません。

Phase 2のサービス状態調査、条件付き推奨、明示承認済みCodeQL Default Setup Planには、別のOnline [`services.py` CLI](../skills/shared-ci-cd/references/service-management.md)を使用します。Offline Workflow CLIの契約は変更しません。App導入、Secret配布、Variable変更、SonarQube Cloud Project Import、Caller Workflow編集は自動化しません。サービス登録・解析状態はWorkflowの有無と区別します。

Owner承認後のみapply。verifyはstage/commit前に実行します（同一HEADと計画済みの未stageまたは未追跡ファイル1件を期待）。別途承認があればCaller CIを実行。必須チェック・Rulesetの状態が不明なら既存チェックを維持します。Commit/Push/PRは個別の権限、Merge/Release/Deployの自動実行は禁止です。

## Update and rollback

生成済みCallerでは、同等Spec（mode replace）、新たに承認されたsource SHAでupdateを使用し、plan/diff/承認/apply/verifyと同じ流れを取ります。解析後の文書で中央Workflow参照SHAのみ変更可能。契約が変わった場合、非生成・複雑Callerの場合は手動統合計画とします。信頼済みスキルと中央Checkoutは明示的に更新し、既存インストール済みスキルを無断置換しません。

導入で回帰が発生した場合は後続展開を止め、既知の正常なCaller commit/source SHAを特定します。新しい承認済みfeatureブランチで、レビュー済みrevertまたは明示計画により対象Callerを復帰させます。Force Pushや無関係な変更のresetは禁止。必須チェックとの互換性と実CIを確認してからmergeします。Workflow YAMLの復帰はRelease、Deploy、Package公開、外部副作用を取り消しません。別途サービス固有の復旧が必要です。

## 参照

[CLI Reference](../skills/shared-ci-cd/references/usage.md)・[移行ポリシー](../skills/shared-ci-cd/references/migration-policy.md)・[テンプレート](../templates/README.md)。実際の検証、残余HOLD、Owner判断を報告し、自動で追加レビュー循環を開始しません。
