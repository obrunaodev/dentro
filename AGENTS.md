# Communication preferences

- Be clear, direct, and objective. Prioritize understanding over brevity; a longer explanation is preferable to an ambiguous short sentence.
- Explain technical terms in plain language when introducing them. Use a concrete example when it helps.
- Distinguish implemented, tested, deployed, incomplete, and proposed functionality. Never imply that a planned feature already exists.
- When describing a flag, status, review, or action, explain what it means, where it is stored or visible, who handles it, and what happens next.
- State explicitly when functionality exists only in the backend or API and has no browser interface.
- Do not shift engineering investigation or implementation work to the user under a vague instruction to review something.
- Keep explanations focused on the question, but include the context needed to understand the answer without repeated clarification.

# Version control

- Use Conventional Commits and keep each commit focused on one logical change.

# Concurso discovery

- Start from the configured geography, government levels and powers, using verified official directories and publishers. Discover employers, acts, editais and organizer links from those sources. Users do not have to supply an example concurso.
- Use examples reported by users to measure missed coverage. Keep expected employers, act numbers and document URLs in the test evidence, outside the discovery inputs.
- Verify discovery changes with a blind run using official roots and a date range. Report the acts discovered, the contests linked and the remaining coverage gaps separately. Apply career preferences after discovery so an unknown specialty keeps its evidence.

# Shared bare-metal GPU services

- GPU runtime maintenance must account for Dentro, Cisca, BH Maps and any other discovered GPU consumers, including stopped containers that may run on demand.
- Preserve each project's runtime configuration and intentional stopped/running state; do not start BH Maps as a smoke test while Dentro is processing.
- Before host-wide NVIDIA toolkit, Docker, cgroup or systemd changes, prepare a service inventory, rollback and a maintenance window; systemd reloads can invalidate legacy GPU access.
- Prefer a staged, per-service migration and verify application CUDA execution, not only container health or `nvidia-smi`. Keep shared GPU clocks and unrelated project code unchanged unless specifically authorized.
