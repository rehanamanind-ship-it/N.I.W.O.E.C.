# niwoec

niwoec is a deterministic, offline command-line tool for checking whether a
source codebase implements the requirements in a Functional Requirements
Specification (FRS). It also reports placeholder functions and simple
maintainability issues that can make an implementation difficult to trust.

niwoec is designed for local and air-gapped use:

- Existing commands do not call an LLM or a remote inference service.
- AI review is available only through the explicit `check --ai` option and a
  loopback-hosted OpenAI-compatible endpoint.
- It does not download files, send telemetry, or check for updates.
- Deterministic checks produce stable output for the same source, FRS,
  configuration, and rule version.
- The default Python parser uses the standard library `ast` module.

## Installation

### Install from a wheel

```bash
python -m pip install dist/niwoec-3.1.0-py3-none-any.whl
```

The `dist/` directory retains the released wheel for each available version:

- `niwoec-1.0.0-py3-none-any.whl`
- `niwoec-2.1.0-py3-none-any.whl`
- `niwoec-2.2.0-py3-none-any.whl`
- `niwoec-3.0.0-py3-none-any.whl`
- `niwoec-3.1.0-py3-none-any.whl`

Install a specific version by replacing the filename in the command above.

## Offline upgrades

niwoec never contacts GitHub or package indexes at runtime. To upgrade from an
artifact downloaded manually from the official repository, run:

```bash
niwoec upgrade dist/niwoec-3.1.0-py3-none-any.whl
```

The command accepts only a local `.whl` or `.tar.gz`, validates its embedded
version metadata, asks for two confirmations, and invokes pip with
`--no-index` so no network source can be contacted. Download the artifact from
the repository's GitHub release page outside niwoec, then pass its local path.

### Install from the source tree

```bash
python -m pip install .
```

For development, install the test and quality tools as well:

```bash
python -m pip install -e '.[dev,treesitter]'
```

The optional `treesitter` extra is not required by the default Python
implementation.

## Quickstart

Given a source directory and an FRS file:

```bash
niwoec check requirements.frs src/ --tests tests/
```

To opt into bounded local dynamic testing:

```bash
niwoec check requirements.frs src/ --tests tests/ --dynamic
```

Dynamic mode runs the local pytest suite in a subprocess, collects at most
1,000 tests, and enforces a 30-second collection and execution timeout. It
captures test failures but does not and cannot try every possible input. It
does not contact the network on niwoec's behalf, but the executed project code
may perform its own side effects. niwoec asks for two separate confirmations
before execution. Use it only with trusted local code.

## Optional AI-assisted review

AI review is opt-in and uses a local OpenAI-compatible chat-completions
service. Start the local model service first, then set the model name and run:

```bash
NIWOEC_AI_MODEL=qwen2.5-coder:7b \
  niwoec check requirements.frs src/ --tests tests/ --ai
```

By default, niwoec connects to `http://127.0.0.1:11434/v1`. Override the
loopback endpoint with `--ai-endpoint` or `NIWOEC_AI_ENDPOINT`; optionally set
`NIWOEC_AI_API_KEY` if the local service requires authentication. Remote
endpoints are rejected, redirects are disabled, and environment-configured
HTTP proxies are bypassed. The AI request includes the FRS and selected Python
source and test files (up to 500,000 bytes); common generated/vendor folders
are excluded.

The AI provides advisory code findings, test suggestions, and generated pytest
code. AI results do not change niwoec's deterministic verdict or prove
correctness. To save generated tests to a new file without running them:

```bash
NIWOEC_AI_MODEL=qwen2.5-coder:7b \
  niwoec check requirements.frs src/ --tests tests/ --ai \
  --ai-tests-output tests/test_ai_generated.py
```

Review generated code before use. niwoec never executes it automatically.
After reviewing it, you can run the test suite separately with `--dynamic`;
that mode requires two confirmations. For enterprise deployments, select and
pin an approved self-hosted model, control access to its local service, and
apply your organization's retention and review policies. AI output is
probabilistic and is not a compliance attestation or a guarantee that every bug
has been found.

For stronger bounded evidence about whether tests are meaningful, use mutation
analysis:

```bash
niwoec check requirements.frs src/ --tests tests/ --deep
```

Deep mode first runs the baseline tests, then mutates up to 50 common arithmetic,
comparison, and literal expressions in temporary copies of the project. A
mutant is **killed** when tests fail, and **survived** when tests still pass.
Docstrings and values that cannot be changed meaningfully are excluded, and
mutations run independently so a previous mutant cannot contaminate the next
result. Surviving mutants identify behavior that the tests did not detect.
This is evidence, not a proof of correctness or exhaustive input coverage.

Inspect one layer at a time:

```bash
niwoec scan src/
niwoec map requirements.frs src/
niwoec verify requirements.frs tests/
niwoec review src/
niwoec online src/
```

### User-friendly emoji output

To see the human-readable output with emoji status indicators, use the
`text` format. This is the default, so `--format text` is optional:

```bash
niwoec check requirements.frs src/ --tests tests/ --format text
```

You can also run the shorter equivalent:

```bash
niwoec check requirements.frs src/ --tests tests/
```

The output includes a summary and one line for each requirement, for example:

```text
📊 2 mapped | 2 tested | ✅ 2 satisfied | 🟡 0 unverified | ❌ 0 failed

Requirement | Mapped | Tested | Status | Findings
------------|--------|---------|--------|---------
REQ-001     | Yes    | Yes     | ✅ SATISFIED | 0
REQ-002     | Yes    | Yes     | ✅ SATISFIED | 0
```

The indicators mean:

- ✅ `SATISFIED` — the requirement is mapped, tested, and has no findings.
- 🟡 `UNVERIFIED` — test evidence or source mapping is missing; this is not
  automatically a code failure.
- ❌ `FAILED` — an implementation finding was detected.

Use `--format json`, `--format markdown`, or `--format sarif` when you need
machine-readable or CI-oriented output instead of the emoji text display.

Use JSON when another tool needs to consume the result:

```bash
niwoec check requirements.frs src/ --tests tests/ --format json
```

For CI-friendly Markdown output:

```bash
niwoec check requirements.frs src/ --tests tests/ --format markdown
```

The available commands and options are also listed by:

```bash
niwoec help
niwoec --help
niwoec check --help
```

## FRS format

The current FRS adapter accepts one requirement per line using:

```text
requirement_id: requirement description
```

Requirement identifiers may contain letters, numbers, underscores, dots, and
hyphens. Blank lines and lines without a colon are ignored.

Example:

```text
add: add two numbers and return the result.
save_message: prepare a message for storage.
```

The mapper first looks for the requirement identifier in source files. This
keeps similarly worded requirements from being linked to unrelated files.

## Example project

The distribution includes a ready-to-run example in [`examples/`](./examples/):

- [`src/app.py`](./examples/src/app.py) contains two implemented functions.
- [`src/stubs.py`](./examples/src/stubs.py) contains an intentional placeholder.
- [`requirements.frs`](./examples/requirements.frs) contains the FRS.
- [`tests/test_app.py`](./examples/tests/test_app.py) references tested
  requirements.
- [`README.md`](./examples/README.md) gives the example-specific instructions.

Run it from the repository root:

```bash
niwoec scan examples
niwoec map examples/requirements.frs examples
niwoec verify examples/requirements.frs examples/tests
niwoec check examples/requirements.frs examples --tests examples/tests
```

The final command intentionally returns exit code `1`: `add` and
`save_message` are satisfied, while `pending_feature` is a placeholder without
a behavioral test.

## Commands

| Command | Purpose |
| --- | --- |
| `scan SOURCE` | Find empty and placeholder Python functions. |
| `map SPEC SOURCE` | Link FRS requirements to source files. |
| `verify SPEC TESTS` | Find requirements referenced by tests. |
| `review SOURCE` | Report functions over the configured line threshold. |
| `online SOURCE` | Detect URLs and network/API calls without making network requests. |
| `check SPEC SOURCE` | Combine mapping, scanning, and verification into verdicts. |
| `stubs SOURCE` | Run the scan layer for placeholder findings. |

`SOURCE` and `TESTS` may be a Python file or a directory. Directory traversal
is deterministic and considers Python files in sorted order.

The `online` command is intentionally offline. It identifies external URLs and
common HTTP/API calls so they can be covered by an integration test or an
offline endpoint contract. It never probes an endpoint, downloads data, or
changes the result based on internet availability.

`check` reports mapping and test coverage independently. A requirement can be
mapped but untested. This is **UNVERIFIED**, not a code failure: niwoec has not
enough evidence to issue a final satisfied/failed verdict. It produces guidance
such as:

```text
💡 Missing behavioral test reference: load_model; Suggested test name: test_load_model_...

Human-readable output uses:

- ✅ `SATISFIED` — mapped, tested, and no implementation findings.
- 🟡 `UNVERIFIED` — missing source mapping or behavioral-test evidence; this is
  not automatically a code error.
- ❌ `FAILED` — implementation findings were detected.
```

Use `--untested info`, `--untested warning`, or `--untested failure` to label
untested requirements for a project's policy. Use `--min-coverage 100` with a
Cobertura XML report (default `coverage.xml`) to enforce a coverage threshold:

```bash
niwoec check requirements.frs src --tests tests \
  --min-coverage 100 --coverage-file coverage.xml
```

The report is read locally by niwoec; it never runs tests or accesses the
network.

## GitHub Actions

The command is suitable for an offline or controlled CI job:

```yaml
- run: python -m pip install -e '.[dev]'
- run: niwoec check requirements.frs src --tests tests --format sarif > niwoec.sarif
- uses: actions/upload-artifact@v4
  with:
    name: niwoec-report
    path: niwoec.sarif
```

## Output formats

Every analysis command accepts `--format`:

- `text` — compact human-readable output (the default).
- `json` — stable, indented JSON suitable for automation.
- `markdown` — simple Markdown summaries.
- `sarif` — SARIF-shaped JSON for findings integration.

## Exit codes

| Code | Meaning |
| ---: | --- |
| `0` | All checked requirements are satisfied and no failing finding is present. |
| `1` | At least one requirement is unsatisfied or a finding was reported. |
| `2` | Usage, input, or configuration error. |
| `3` | Reserved for internal errors. |

## Development and verification

The repository's single verification command is:

```bash
./scripts/verify.sh
```

It runs linting, formatting checks, strict type checking, the test suite with
coverage, wheel building, and installation of the wheel into a fresh virtual
environment.

## License

niwoec is distributed under the MIT License. See [`LICENSE`](./LICENSE).
