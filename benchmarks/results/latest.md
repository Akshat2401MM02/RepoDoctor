# RepoDoctor benchmark

Generated 2026-12-04T21:49:50Z · sandbox: auto · LLM: False

| Metric | Naive baseline | RepoDoctor |
|---|---|---|
| Verified runnable (clean room) | 23% | 92% |
| Claimed success | 100% | 92% |
| False claims (claimed ∧ ¬verified) | 77% | 0% |
| Mean proven ladder level (0-6) | 3.15 | 5.85 |
| Mean rungs passed | 2.08 | 3.62 |
| Median time (s) | 10.5 | 11.2 |

| Fixture | Agent | Claimed | Verified | Proven | Ladder | Iter | Time |
|---|---|---|---|---|---|---|---|
| broken_dockerfile | baseline | yes | ❌ | 5/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✗` | 0 | 10.6s |
| broken_dockerfile | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✓` | 1 | 11.6s |
| db_migration | baseline | yes | ❌ | 3/6 | `install=✓ import=✓ start=· database=✗ tests=✗ deploy=·` | 0 | 10.0s |
| db_migration | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=✓ tests=✓ deploy=·` | 1 | 10.8s |
| dependency_conflict | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 12.8s |
| dependency_conflict | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 10.8s |
| frontend_backend_mismatch | baseline | yes | ❌ | 5/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✗` | 0 | 11.2s |
| frontend_backend_mismatch | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✓` | 1 | 11.3s |
| healthy_control | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 9.9s |
| healthy_control | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 9.5s |
| import_name_mismatch | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 10.4s |
| import_name_mismatch | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 11.6s |
| logic_bug | baseline | yes | ❌ | 4/6 | `install=✓ import=✓ start=· database=· tests=✗ deploy=·` | 0 | 10.9s |
| logic_bug | repodoctor | no | ❌ | 4/6 | `install=✓ import=✓ start=· database=· tests=✗ deploy=·` | 0 | 10.0s |
| missing_dependency | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 10.5s |
| missing_dependency | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 11.3s |
| missing_env_vars | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 9.2s |
| missing_env_vars | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=·` | 1 | 10.5s |
| multi_failure_service | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=✗ tests=– deploy=·` | 0 | 10.8s |
| multi_failure_service | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=✓ tests=✓ deploy=·` | 3 | 22.1s |
| node_missing_dependency | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 8.7s |
| node_missing_dependency | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=·` | 1 | 11.2s |
| nonexistent_pin | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 10.9s |
| nonexistent_pin | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 9.5s |
| removed_stdlib_module | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 9.2s |
| removed_stdlib_module | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 11.7s |
