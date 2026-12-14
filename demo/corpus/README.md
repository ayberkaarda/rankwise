# Demo corpus

A small set of open source files about retrying, backoff, jitter, rate limiting, circuit breaking and
related techniques, in Python, TypeScript, Go and Java, with Markdown documentation. It lets the demo and the
[golden set](../golden/README.md) run offline on fixed input.

Every file is a byte-for-byte copy of an upstream file at the commit below. Only whole files were left out.
Nothing here is built, imported or executed. Each project stays under its own licence, kept in its folder;
the licence of this repository does not apply to them. The projects do not endorse this one.

| Project | Upstream | Commit | Licence | Files |
| --- | --- | --- | --- | --- |
| `tenacity` | https://github.com/jd/tenacity | `72a0d432ffbd14ef7f5d8d41798a3c296db53cfd` | [Apache-2.0](tenacity/LICENSE) | 11 |
| `backoff-python` | https://github.com/litl/backoff | `d82b23c42d7a7e2402903e71e7a7f03014a00076` | [MIT](backoff-python/LICENSE) | 9 |
| `pybreaker` | https://github.com/danielfm/pybreaker | `2b0b965fcfc7705ca9a776c614ea6cb3ec3fe783` | [BSD-3-Clause](pybreaker/LICENSE) | 1 |
| `aiolimiter` | https://github.com/mjpieters/aiolimiter | `90c248c71f71e8a26bcfd0652651cea2581ac996` | [MIT](aiolimiter/LICENSE.txt) | 3 |
| `cockatiel` | https://github.com/connor4312/cockatiel | `4dc4ed470518460a76d1a38ec42619df16f5b08d` | [MIT](cockatiel/LICENSE) | 29 |
| `exponential-backoff` | https://github.com/coveooss/exponential-backoff | `5622170828bd91dc149585bfa3d82c8972a75ac5` | [Apache-2.0](exponential-backoff/LICENSE) | 12 |
| `node-rate-limiter` | https://github.com/jhurliman/node-rate-limiter | `f1426d3320c17eaac7b377d289e85369b1adfdf0` | [MIT](node-rate-limiter/LICENSE.txt) | 6 |
| `backoff-go` | https://github.com/cenkalti/backoff | `ce2ae81589e4316be0722e20928b2f9a6d28335a` | [MIT](backoff-go/LICENSE) | 7 |
| `go-retry` | https://github.com/sethvargo/go-retry | `b471b87518d7cd8741b767f737b1d1b12d4817c5` | [Apache-2.0](go-retry/LICENSE) | 6 |
| `gobreaker` | https://github.com/sony/gobreaker | `fed8e9eb35f9cd3e5c2a67842c924346c3e1fbdd` | [MIT](gobreaker/LICENSE) | 4 |
| `uber-ratelimit` | https://github.com/uber-go/ratelimit | `3e5300c8868057cbf05a2818400bc45e75eaab6e` | [MIT](uber-ratelimit/LICENSE) | 3 |
| `x-time-rate` | https://github.com/golang/time | `fb013b3d305a26f5ef5350a6eaffc7c87a200383` | [BSD-3-Clause](x-time-rate/LICENSE) | 2 |
| `failsafe` | https://github.com/failsafe-lib/failsafe | `ed3f92739669769274cf5c9567fd422929c20ad2` | [Apache-2.0](failsafe/LICENSE) | 34 |
| `polly-docs` | https://github.com/App-vNext/Polly | `c1ef2cfe03998ea6f62747e02d60b1337f2046aa` | [BSD-3-Clause](polly-docs/LICENSE) | 7 |

## What was kept

Directory layout below each project folder is the upstream one.

- **tenacity**: The library package. Dropped: tests, reStructuredText docs, release notes, the Tornado adapter, packaging and CI files.
- **backoff-python**: The library package. Dropped: tests, reStructuredText README, changelog, packaging and CI files.
- **pybreaker**: The single-module library. Dropped: tests, reStructuredText README, packaging and CI files.
- **aiolimiter**: The library package and README. Dropped: tests, Sphinx site, changelog, packaging and CI files.
- **cockatiel**: Library sources and readme. Dropped: *.test.ts and *.bench.ts files, changelog, compiler, lint and packaging configuration.
- **exponential-backoff**: Library sources, README and migration guide. Dropped: *.spec.ts files, packaging, compiler and CI configuration.
- **node-rate-limiter**: Library sources and README. Dropped: *.test.ts files, changelog, packaging, compiler and CI configuration.
- **backoff-go**: Library sources and README. Dropped: tests, changelog, module and CI files.
- **go-retry**: Library sources and README. Dropped: tests, benchmarks, module and CI files.
- **gobreaker**: Version 2 sources. Dropped: README (it repeats the doc comments on Settings), the superseded v1 sources, tests, examples, the Redis store, module and CI files.
- **uber-ratelimit**: Public API, the default limiter and the mutex-based limiter. Dropped: README, the older pointer-based atomic limiter, tests, changelog, tooling, module and CI files.
- **x-time-rate**: The rate package. Dropped: tests, module and repository housekeeping files.
- **failsafe**: README plus the retry, circuit breaker, rate limiter, bulkhead and timeout parts of the core module. Dropped: tests, other modules, the execution engine and event plumbing, most plain configuration holders, changelog, Maven and CI files.
- **polly-docs**: The Markdown guide to each resilience strategy, kept as prose documentation. Dropped: all C# sources and samples, the other documentation sections, images, build and repository configuration. Image links and relative links to dropped pages therefore do not resolve.

## Manifest

`manifest.json` lists, per project, the upstream URL, commit, licence (SPDX) and what was kept, and per file
the path relative to this folder, role (`source`, `docs` or `license`), language, size and SHA-256.

Index the files with role `source` or `docs`. This README, `manifest.json` and the licence texts are not part
of the searchable corpus, and the golden set has no labels in them.

`.gitattributes` turns off line-ending conversion here, so the hashes hold on every platform. Exclude this
folder from formatters, linters and editors that rewrite files on save.

## Updating

Copy files from the new commit with `git show <commit>:<path>`, not from a checkout, which may convert line
endings. Update the manifest, the table above and the labels that changed, then run
`demo/golden/validate.py`.
