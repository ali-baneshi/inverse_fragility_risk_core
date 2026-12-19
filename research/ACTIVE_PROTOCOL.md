# Active-risk study v1 — protocol

The pilot is exploratory. Its primary generator is clustered volatility.
Generate independent calibration groups (30), each with 252 daily calibration
observations and 100 fresh 252-day evaluation paths. Use seed 90173 for the pilot.
The frozen confirmatory seed is 90174; no pilot outcome enters the confirmatory
sample. The generator code, cost assumptions, and SHA-256 seed derivation are
part of the frozen specification. Only the clustered regime is confirmatory.
No independent timestamp or external blind review is claimed.

All policies see the same past and receive a daily long opportunity. Pay 7 bp
per side on the actual respective notionals. Start with 10,000. Use one day for
observations, risk, holding and closing valuation. Report ruin separately;
any nonpositive wealth makes the paired log-growth claim inconclusive. Include
every calibration, including blocked plans. P8 uses the default risk kernel
with a 25% initial cushion and no preflight. P5 is fixed at P8's mean calibration
notional / opening wealth, rounded down to cents per fill. This matches training
exposure, not realized evaluation exposure. P9 preserves the legacy screen.
Independent sizing qualification is a separate diagnostic with 2,000 new
simulations, a 252-step horizon, 25% hit boundary and 5% one-sided Wilson
upper-limit criterion. Sensitivities do not select parameters.

Primary differences: P8 minus P5 daily marked maximum drawdown in percentage
points, and mean daily log growth. Resample calibration groups and paired paths
within each selected group 10,000 times with replacement, sharing both metrics'
indices. Use linearly interpolated percentile intervals. Require upper drawdown
endpoint below zero and lower growth endpoint at least zero for incremental
value. A drawdown reduction with a negative growth interval is a tradeoff;
both worse is adverse. Otherwise report inconclusive, or identical for exact
equality. No participation cannot establish active efficacy.

Use the pilot standard deviation of group mean drawdown differences to set
the confirmatory group count to max(30, ceil((1.96 * sd / 1 pp)^2)).
Retain 100 paths per group. If the realized primary interval half-width exceeds
1 pp, classify as insufficient precision; no optional extension. Keep the
calibration-group standard error separate from numerical bootstrap uncertainty.
The other generators and policy contrasts are exploratory. Do not retune after
viewing confirmation. Preserve failed attempts; report any design change under
a different protocol.
