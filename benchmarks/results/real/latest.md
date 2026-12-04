# RepoDoctor benchmark

Generated 2026-12-04T21:41:03Z · sandbox: auto · LLM: False

| Metric | Naive baseline | RepoDoctor |
|---|---|---|
| Verified runnable (clean room) | 67% | 67% |
| Claimed success | 100% | 67% |
| False claims (claimed ∧ ¬verified) | 33% | 0% |
| Mean proven ladder level (0-6) | 4.33 | 4.33 |
| Mean rungs passed | 2.33 | 2.33 |
| Median time (s) | 17.8 | 14.6 |

| Repository | Commit |
|---|---|
| [pallets/itsdangerous@2.2.0](https://github.com/pallets/itsdangerous) | `096c8d42545d` |
| [pallets/markupsafe@3.0.2](https://github.com/pallets/markupsafe) | `28ace20b140d` |
| [python-humanize/humanize@4.11.0](https://github.com/python-humanize/humanize) | `073a00b4cae6` |

| Repository | Agent | Claimed | Verified | Proven | Ladder | Iter | Time |
|---|---|---|---|---|---|---|---|
| pallets/itsdangerous@2.2.0 | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 11.9s |
| pallets/itsdangerous@2.2.0 | repodoctor | no | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 11.2s |
| pallets/markupsafe@3.0.2 | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 17.8s |
| pallets/markupsafe@3.0.2 | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 14.6s |
| python-humanize/humanize@4.11.0 | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 21.4s |
| python-humanize/humanize@4.11.0 | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 17.0s |
