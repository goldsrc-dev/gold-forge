# Changelog

## v0.4.0 (2027-01-01)

### ✨ Features

- **cli** — show the MIT license with --license ([`cf8f0d4`](https://github.com/goldsrc-dev/gold-forge/commit/cf8f0d4d4371126b84759ac98f0d3856f0a7d093))

### 🐛 Bug Fixes

- **blueprints** — reject malformed dependency hosts ([`1e303a7`](https://github.com/goldsrc-dev/gold-forge/commit/1e303a792194a5d781117dbac74d9af3de039065))
- **build** — group Windows commands before they run ([`1bad8b4`](https://github.com/goldsrc-dev/gold-forge/commit/1bad8b46ccbad7ddb921ad119031c1609e08703f))
- **tui** — keep narrow action bar labels on one line ([`96a46ab`](https://github.com/goldsrc-dev/gold-forge/commit/96a46ab04c76756f9c772a981ce97962b76816b8))
- **tui** — report fatal wizard errors to the CLI ([`3141d49`](https://github.com/goldsrc-dev/gold-forge/commit/3141d49b39a7f59a8cc0f083015a30124a8fac69))

## v0.3.1 (2026-12-31)

### 🐛 Bug Fixes

- **blueprints** — bind patch directory while loading manifests ([`54cd4e6`](https://github.com/goldsrc-dev/gold-forge/commit/54cd4e62b73bc7a9018f9db4ae1684e9df74eb49))
- **blueprints** — confine translation catalogs to blueprint directory ([`c6e8de1`](https://github.com/goldsrc-dev/gold-forge/commit/c6e8de1a514f2d1ab17a62b14d35963288680e43))
- **blueprints** — preserve the last plugin name in AMX Mod X ([`279b1cb`](https://github.com/goldsrc-dev/gold-forge/commit/279b1cbbb8d5b62e2b7dfa3abcdb51bc3048c62b))
- **blueprints** — reject malformed dependency URLs ([`d33b560`](https://github.com/goldsrc-dev/gold-forge/commit/d33b56030c234d89248e880ff0a164020dfaf773))
- **blueprints** — report malformed nested TOML as validation errors ([`8d8f063`](https://github.com/goldsrc-dev/gold-forge/commit/8d8f063b740803f5f4575929a662fe6fea10471b))
- **build** — follow HTTPS redirects for dependency downloads ([`6a7e6f7`](https://github.com/goldsrc-dev/gold-forge/commit/6a7e6f735e80a7223761e9e4efae8cc14a71115f))
- **build** — match optional artifact markers exactly ([`9180178`](https://github.com/goldsrc-dev/gold-forge/commit/918017810dabf2a3d4699e319c6dfa3df0dbc2bb))
- **build** — preserve errors during staging cleanup ([`7640e58`](https://github.com/goldsrc-dev/gold-forge/commit/7640e584f6db64b23e7a138ec688d670daed2ef4))
- **build** — preserve failures in log diagnostics ([`a7b951e`](https://github.com/goldsrc-dev/gold-forge/commit/a7b951eb7dedef8c13477e2833c761bf3bc948a1))
- **git** — check out pinned submodules despite update policy ([`fd74881`](https://github.com/goldsrc-dev/gold-forge/commit/fd74881901404133fb64116fc3a43d29d36adb37))
- **git** — invoke falsy submodule fetch callbacks ([`19c7978`](https://github.com/goldsrc-dev/gold-forge/commit/19c79789469ee124be27e8e32f2f1ff1d55670e4))
- **git** — isolate Git commands from inherited configuration ([`9f47019`](https://github.com/goldsrc-dev/gold-forge/commit/9f47019dea3b75080e69e0f4ca0fd0e997634ebd))
- **git** — normalize Git command failure handling ([`cc7998f`](https://github.com/goldsrc-dev/gold-forge/commit/cc7998f9aeb666363c96e9904f0874202bd426b8))
- **git** — preserve equals signs in submodule module names ([`35a8e5f`](https://github.com/goldsrc-dev/gold-forge/commit/35a8e5f430a071b90bc99e44edf996361fb02c9a))
- **git** — reject ambiguous submodule name mappings ([`0264a07`](https://github.com/goldsrc-dev/gold-forge/commit/0264a075e502822725b034176ed80867eb8aaf68))
- **git** — sanitize repository addresses for display ([`9d85cfa`](https://github.com/goldsrc-dev/gold-forge/commit/9d85cfacb28baf30b3f3006b0f635b93d09465b7))

### ⚡ Performance Improvements

- **build** — batch log writes off the event loop ([`ef4b601`](https://github.com/goldsrc-dev/gold-forge/commit/ef4b60120d6c6adf73f915ea696daf94b53d1ca4))

## v0.3.0 (2026-12-30)

### ✨ Features

- **blueprints** — add ReChecker support ([`6df2dfa`](https://github.com/goldsrc-dev/gold-forge/commit/6df2dfa14d98a400eb6ba7177c92ffd75f1fa38a))
- **blueprints** — track the last plugin called by AMX Mod X ([`4caf0fc`](https://github.com/goldsrc-dev/gold-forge/commit/4caf0fcadddd50801e6f1c4987a88113eb2fe1f3))

## v0.2.0 (2026-12-30)

### ✨ Features

- **blueprints** — add ReSemiclip support ([`6696a09`](https://github.com/goldsrc-dev/gold-forge/commit/6696a097e9cccd524957dc5e9417243e49e8d805))

## v0.1.1 (2026-12-30)

### 🐛 Bug Fixes

- **build** — preserve callback timeout errors ([`340841b`](https://github.com/goldsrc-dev/gold-forge/commit/340841b3aa08035dcc440cc49564d6f59dbb7062))
- **tui** — clear copy feedback on project change ([`298d3d6`](https://github.com/goldsrc-dev/gold-forge/commit/298d3d63c38196bd71c35621a6dff97ff0d48c0d))
- **tui** — show when no patches match the selected ref ([`cb0244c`](https://github.com/goldsrc-dev/gold-forge/commit/cb0244cb37f8f900a38934edb20c65eec8a92070))

## v0.1.0 (2026-12-29)

Initial development version.
