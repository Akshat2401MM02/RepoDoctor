# RepoDoctor benchmark

Generated 2026-12-04T21:26:15Z · sandbox: auto · LLM: False

| Metric | Naive baseline | RepoDoctor |
|---|---|---|
| Verified runnable (clean room) | 0% | 0% |
| Claimed success | 67% | 0% |
| False claims (claimed ∧ ¬verified) | 100% | 0% |
| Mean proven ladder level (0-6) | 0.33 | 0.33 |
| Mean rungs passed | 0.33 | 0.33 |
| Median time (s) | 16.6 | 16.4 |

| Repository | Commit |
|---|---|
| [pallets/itsdangerous@2.2.0](https://github.com/pallets/itsdangerous) | `096c8d42545d` |
| [pallets/markupsafe@3.0.2](https://github.com/pallets/markupsafe) | `28ace20b140d` |
| [python-humanize/humanize@4.11.0](https://github.com/python-humanize/humanize) | `073a00b4cae6` |

| Repository | Agent | Claimed | Verified | Proven | Ladder | Iter | Time |
|---|---|---|---|---|---|---|---|
| pallets/itsdangerous@2.2.0 | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 29.2s |
| pallets/itsdangerous@2.2.0 | repodoctor | no | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 1 | 24.8s |
| pallets/markupsafe@3.0.2 | baseline | no | ❌ | 0/6 | `install=✗ import=– start=– database=– tests=– deploy=·` | 0 | 16.6s |
| pallets/markupsafe@3.0.2 | repodoctor | no | ❌ | 0/6 | `install=✗ import=– start=– database=– tests=– deploy=·` | 1 | 15.3s |
| python-humanize/humanize@4.11.0 | baseline | yes | ❌ | 0/6 | `install=✗ import=– start=– database=– tests=– deploy=·` | 0 | 15.4s |
| python-humanize/humanize@4.11.0 | repodoctor | no | ❌ | 0/6 | `install=✗ import=– start=– database=– tests=– deploy=·` | 1 | 16.4s |
