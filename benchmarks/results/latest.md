# RepoDoctor benchmark

Generated 2026-12-04T19:05:53Z · sandbox: auto · LLM: False

| Metric | Naive baseline | RepoDoctor |
|---|---|---|
| Verified runnable (clean room) | 23% | 92% |
| Claimed success | 100% | 92% |
| False claims (claimed ∧ ¬verified) | 77% | 0% |
| Mean proven ladder level (0-6) | 3.15 | 5.85 |
| Mean rungs passed | 2.08 | 3.62 |
| Median time (s) | 76.8 | 85.6 |

| Fixture | Agent | Claimed | Verified | Proven | Ladder | Iter | Time |
|---|---|---|---|---|---|---|---|
| broken_dockerfile | baseline | yes | ❌ | 5/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✗` | 0 | 74.6s |
| broken_dockerfile | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✓` | 1 | 84.8s |
| db_migration | baseline | yes | ❌ | 3/6 | `install=✓ import=✓ start=· database=✗ tests=✗ deploy=·` | 0 | 70.5s |
| db_migration | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=✓ tests=✓ deploy=·` | 1 | 87.8s |
| dependency_conflict | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 89.9s |
| dependency_conflict | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 93.7s |
| frontend_backend_mismatch | baseline | yes | ❌ | 5/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✗` | 0 | 77.6s |
| frontend_backend_mismatch | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=✓` | 1 | 81.3s |
| healthy_control | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 76.3s |
| healthy_control | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 72.4s |
| import_name_mismatch | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 76.8s |
| import_name_mismatch | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 85.6s |
| logic_bug | baseline | yes | ❌ | 4/6 | `install=✓ import=✓ start=· database=· tests=✗ deploy=·` | 0 | 73.7s |
| logic_bug | repodoctor | no | ❌ | 4/6 | `install=✓ import=✓ start=· database=· tests=✗ deploy=·` | 0 | 73.0s |
| missing_dependency | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 81.5s |
| missing_dependency | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 85.5s |
| missing_env_vars | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 71.0s |
| missing_env_vars | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=·` | 1 | 76.8s |
| multi_failure_service | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=✗ tests=– deploy=·` | 0 | 82.2s |
| multi_failure_service | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=✓ tests=✓ deploy=·` | 3 | 121.6s |
| node_missing_dependency | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 74.8s |
| node_missing_dependency | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=✓ database=· tests=✓ deploy=·` | 1 | 87.8s |
| nonexistent_pin | baseline | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 0 | 80.1s |
| nonexistent_pin | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 98.4s |
| removed_stdlib_module | baseline | yes | ❌ | 1/6 | `install=✓ import=✗ start=– database=· tests=– deploy=·` | 0 | 97.6s |
| removed_stdlib_module | repodoctor | yes | ✅ | 6/6 | `install=✓ import=✓ start=· database=· tests=✓ deploy=·` | 1 | 178.6s |
