# Vendored: dmmulroy/anti-slop

- Source: https://github.com/dmmulroy/anti-slop (MIT, see LICENSE; `vendor/eslint-stylistic` keeps its own MIT licence)
- Commit: 63dbb09f73438e550a6991dc6d778f979ffbf183 (2026-11-20)
- Copied: `src/index.ts`, `src/rules/`, `src/shared/`, `src/vendor/`, without the `*.test.ts` files and without the
  Effect rules (`src/effect/`), as the upstream README recommends (vendor `src/` into the repository).
- Not modified. Which rules the factory enables, and why: `factory/checks/oxlint-slop.jsonc`.
- Update: copy a newer `src/` the same way, keep `oxlint` and `@oxlint/plugins` at the same version in
  `tools/oxlint/package.json`, run `npm ci` there and `uv run pytest`.
