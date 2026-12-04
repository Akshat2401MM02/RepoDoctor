# RepoDoctor benchmark

Generated 2026-12-04T21:50:29Z · sandbox: auto · LLM: False

| Metric | Naive baseline | RepoDoctor |
|---|---|---|
| Verified runnable (clean room) | 67% | 100% |
| Claimed success | 100% | 100% |
| False claims (claimed ∧ ¬verified) | 33% | 0% |
| Mean proven ladder level (0-6) | 4.33 | 6 |
| Mean rungs passed | 2.33 | 3 |
| Median time (s) | 16.9 | 16.9 |

| Repository | Commit |
|---|---|
| [pallets/itsdangerous@2.2.0](https://github.com/pallets/itsdangerous) | `096c8d42545d` |
| [pallets/markupsafe@3.0.2](https://github.com/pallets/markupsafe) | `28ace20b140d` |
| [python-humanize/humanize@4.11.0](https://github.com/python-humanize/humanize) | `073a00b4cae6` |

| Repository | Agent | Claimed | Verified | Proven | Ladder | Iter | Time |
|---|---|---|---|---|---|---|---|
| pallets/itsdangerous@2.2.0 | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 11.2s |
| pallets/itsdangerous@2.2.0 | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 21.0s |
| pallets/markupsafe@3.0.2 | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 16.9s |
| pallets/markupsafe@3.0.2 | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 14.9s |
| python-humanize/humanize@4.11.0 | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 20.5s |
| python-humanize/humanize@4.11.0 | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 16.9s |
