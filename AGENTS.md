# Waldofinder

Use the project skill
[waldofinder_benchmark](.agents/skills/waldofinder_benchmark/SKILL.md) for crop comparisons,
grid/BSP experiments, reasoning or image-detail controls, and accuracy/time/cost
evaluation. It routes to the existing drivers and defines input freezing,
credential handling, visual scoring and failure accounting. Ordinary UI changes
do not require a benchmark rerun.

Read [usage](docs/usage.md) for commands and result semantics, and
[data provenance](data/README.md) before selecting images or annotations.
Keep source artwork, local runs and credentials out of Git. Historical reports
preserve prior conditions; they do not authorize fresh paid calls or publication.

## Local service access

Live requests use the supplied application environment. Preserve the explicit
proxied mode's placeholder, fixed route, TLS/CA and request checks; rejected
access must not fall back to cached configuration or another credential source.
Image/prompt transmission still needs its existing authorization.
