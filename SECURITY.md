# Security Policy

## Safety Posture & Safe Use

Percuss sends automated valid stress traffic (`ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload`) and invokes your configured `--reset` shell command after failures or between hypotheses.

- **Run only against disposable local services:** Hard safety caps in `src/percuss/safety.py` restrict targets strictly to `localhost` / `127.0.0.1` (`follow_redirects=False`) and cap payload size, request counts, parallelism, and run duration. Never override or bypass these caps against production systems.
- **Protect API keys:** Pass the **environment variable name** (for example `--api-key-env DEEPSEEK_API_KEY`), never raw credentials on the CLI or inside `percuss.yaml`. Run snapshots intentionally omit credentials.
- **Untrusted target & LLM data:** Response snippets passed to an LLM planner are stripped of control characters and truncated to 200 chars; all LLM outputs are schema- and safety-validated before execution.

## Reporting a Vulnerability

If you discover a security issue in Percuss (for example, a way to bypass `safety.py` host/path/redirect/payload guardrails, or credential leakage into run artifacts):

1. **Do not** open a public GitHub issue with exploit details.
2. Email the maintainer privately or use GitHub's private Security Advisory / draft vulnerability reporting on `https://github.com/hamednourhani/percuss/security/advisories/new`.
3. Include reproduction steps and the affected module/version; we will respond and coordinate a fix before public disclosure.
