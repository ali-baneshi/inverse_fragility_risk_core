# Git history privacy and artifact audit

The December 1, 2026 review was read-only. No Git history was rewritten and no
remote was pushed. The current checkout has no tracked raw audit or tick logs,
research datasets, Foundry build outputs, or Python bytecode. Working-tree
runtime output is ignored. These findings are not a guarantee that every
possible secret or sensitive datum has been identified.

All 159 reachable commits use the same author and committer identity: Ali
Baneshi, `siiy88579@gmail.com`. The maintainer should decide whether that
identity is appropriate for publication. History also contains local home
paths in the former sidecar split-brain audit, removed in `85632c4`, and in an
old Path A summary, introduced in `199732f` and removed in `0cf6e53`; their
removal from the current checkout does not remove the historical blobs.
Historical run directories `live_run/`, `live_run_v2/`, `live_run_v3/`, and
`live_run_v4/` contain raw logs and state. Former `research/results/` contained
audit and state output, and `research/data/` contained BTC, ETH, and SOL
funding datasets of approximately 2.7 MB each. Retaining or removing research
inputs has implications for the reproducibility of historical results.

Signature searches found no recognizable AWS, GitHub, Slack, or OpenAI token
or private-key signatures. The literal Ethereum address found in the contract
tests is the Foundry cheatcode address. Signature searches are incomplete and
cannot prove that history contains no credentials, personal data, or account
identifiers. The five Git-object references in `.ai-docs/HISTORICAL_AUDITS.md`
currently resolve, but changing history invalidates those object IDs.

If maintainers decide that history must be rewritten, install `git-filter-repo`,
retain a protected backup, and perform review in a separate mirror. The
following is an example path-removal operation, **not** an instruction to run
it without reviewing the listed data and provenance requirements:

```sh
git clone --mirror /path/to/repository /secure/rewrite.git
cd /secure/rewrite.git
git filter-repo --force --invert-paths \
  --path live_run/ --path live_run_v2/ --path live_run_v3/ --path live_run_v4/ \
  --path research/data/ --path research/results/ \
  --path .ai-docs/audit-log-2026-11-29-sidecar-split-brain.md
```

If approved separately, an authored mailmap can replace identities and a
reviewed replacement file can redact strings:

```sh
git filter-repo --force --mailmap /secure/authors.mailmap
git filter-repo --force --replace-text /secure/redactions.txt
```

Inspect all rewritten refs, tags, historical evidence, and remaining blobs,
update provenance references, and coordinate any remote replacement with all
collaborators. A history rewrite changes commit IDs and may remove historical
datasets and evidence. No force push is authorized by this report.
