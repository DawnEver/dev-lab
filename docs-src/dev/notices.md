# Third-party notices

`python -m dev_lab.dev.notices [--root ROOT] [--out DIR]` writes `THIRD_PARTY_NOTICES.md` and an `index.html` from
the installed environment: Python distributions, Cargo crates and npm production packages. It is a build product,
never a tracked file. A license that normalizes to no SPDX expression refuses the build by name; curate it in
`overrides`.

## The declaration

A repo declares only data, in `pyproject.toml`:

| key | meaning |
|---|---|
| `entity` | The copyright holder (required) |
| `product` | The product's name in the notice (required) |
| `in_tree` | Own Python distributions, never listed as third party |
| `cargo_manifest` | A `Cargo.toml`; its non-workspace crates come from `cargo metadata` |
| `npm_roots` | npm package roots (a directory holding `package.json` and `node_modules`), relative to the repo |
| `out` | The default output directory (`docs/notices`) |
| `overrides` | name -> curated SPDX, for metadata too broken to trust (applies to every source) |
| `vendored` | Code with no package identity: `name`, `author`, `license`, `url`, `note` |

## npm roots

- Each root's `dependencies` and `optionalDependencies` are followed through the installed tree by Node's own
  resolution (pnpm's `.pnpm` store and a flat npm tree alike); `devDependencies` are never entered.
- Each package's `LICENSE` (either spelling), `NOTICE` and `COPYING` file texts are carried verbatim under
  `npm license and notice texts`, as Apache-2.0 and MIT require.
- The tree is read directly rather than through `pnpm licenses list`: that needs the pnpm toolchain and does not
  return NOTICE files. No network is used.
- A root without `node_modules`, or a required dependency not installed, is skipped and named in the notice's
  `Skipped npm sources` section and on stderr.
- A workspace member (resolving outside any `node_modules`) is walked for its dependencies but never listed.
