# gemini-code-review

AI code review powered by Google Gemini — posts inline PR comments as `Gemini[bot]`.

## Quick start

### 1. Create the GitHub App (one click)

Open **[https://ycitc.github.io/gemini-code-review/](https://ycitc.github.io/gemini-code-review/)**, enter your org name (optional), and click **Create Gemini GitHub App**. After GitHub redirects back, copy the displayed `APP_ID` and `PRIVATE_KEY`.

### 2. Add secrets to your repo

| Secret | Value |
|--------|-------|
| `GH_APP_ID` | The App ID shown on the setup page |
| `GH_APP_PRIVATE_KEY` | The PEM private key shown on the setup page |
| `GEMINI_API_KEY` | Your [Google AI Studio](https://aistudio.google.com/) API key |

### 3. Add the workflow

Create `.github/workflows/code-review.yml`:

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened]

jobs:
  review:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: YCITC/gemini-code-review@v1
        with:
          gemini-api-key: ${{ secrets.GEMINI_API_KEY }}
          app-id: ${{ secrets.GH_APP_ID }}
          app-private-key: ${{ secrets.GH_APP_PRIVATE_KEY }}
```

## Inputs

| Input | Description | Default |
|-------|-------------|---------|
| `gemini-api-key` | Gemini API key (**required**) | — |
| `app-id` | GitHub App ID (**required**) | — |
| `app-private-key` | GitHub App Private Key PEM (**required**) | — |
| `model` | Gemini model | `gemini-2.5-flash` |
| `language` | Review response language | `English` |
| `max_diff_lines` | Max diff lines sent to Gemini | `1500` |
| `extra_prompt` | Additional inline instructions appended to the prompt | `""` |
| `prompt_file` | Path to a custom prompt file (relative to caller repo root) | `""` |
| `ignore_patterns` | Comma-separated extra file patterns to ignore | `""` |

## Advanced usage

### Dynamic model / language via repo variables

Use `Settings → Variables` so you can change the model without a commit:

```yaml
      - uses: YCITC/gemini-code-review@v1
        with:
          gemini-api-key: ${{ secrets.GEMINI_API_KEY }}
          app-id: ${{ secrets.GH_APP_ID }}
          app-private-key: ${{ secrets.GH_APP_PRIVATE_KEY }}
          model: ${{ vars.GEMINI_MODEL }}
          language: ${{ vars.GEMINI_REVIEW_LANG }}
```

### Custom prompt

```yaml
          # Replace the default prompt entirely:
          prompt_file: .github/review-instructions.md

          # Or append extra rules to the default prompt:
          extra_prompt: |
            Focus on security vulnerabilities.
            Flag any use of eval() or exec().
```

> **Note:** `prompt_file` **replaces** the default prompt (`prompts/default.md`) entirely.
> To keep the default behaviour and add extra rules, use `extra_prompt` instead.

### Ignore extra file patterns

```yaml
          ignore_patterns: "*.test.ts,migrations/,fixtures/"
```

Built-in ignored patterns: `*.lock`, `*.min.js`, `*.min.css`, `*.map`, `*-lock.json`.

## How it works

1. The action uses the GitHub App token to authenticate as `Gemini[bot]`.
2. It fetches the PR diff, filters out generated/lock files, and truncates if needed.
3. The diff is sent to the Gemini API with a structured-output schema.
4. Inline comments are validated against actual changed lines before posting.
5. A review is posted with a summary body and per-line inline comments.
