# AI assistance audit log

| Date | Tool | Flaw | Diagnosis | Fix |
|---|---|---|---|---|
| 2026-12-04 | Claude Code | Design draft claimed the "GLFT asymptotic form" but wrote Avellaneda-Stoikov formulas with an invented horizon H; the estimated arrival rate A was never used. | A review pass compared the formulas with the estimator list: GLFT has no horizon and depends on A. | Replaced with the GLFT closed form (c1, c2); gamma derived from the inventory budget. |
