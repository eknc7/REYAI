# AUTONOMOUS EXECUTION PROTOCOL
1. Neon reads `NEON_HYDROGEN_HANDOFF.md` and `TASK_REGISTRY.md`.
2. Neon assigns non-conflicting tasks to Hydrogen with explicit file scope.
3. Hydrogen implements, writes tests, and runs `pytest`.
4. Neon verifies test output and triggers Independent Review before marking any phase complete.
