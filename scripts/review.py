import json
import os
import re
import sys

import requests

REQUIRED_ENV_VARS = [
    "GEMINI_API_KEY",
    "GITHUB_TOKEN",
    "REPO_OWNER",
    "REPO_NAME",
    "PR_NUMBER",
    "HEAD_SHA",
    "GITHUB_ACTION_PATH",
]

BUILTIN_IGNORE_SUFFIXES = (
    ".lock",
    ".min.js",
    ".min.css",
    ".map",
    "-lock.json",
)


def get_env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


def check_required_env() -> None:
    missing = [k for k in REQUIRED_ENV_VARS if not os.environ.get(k)]
    if missing:
        print(f"Missing required environment variables: {', '.join(missing)}")
        sys.exit(1)


def is_ignored(filename: str, extra_patterns: list[str]) -> bool:
    for suffix in BUILTIN_IGNORE_SUFFIXES:
        if filename.endswith(suffix):
            return True
    for pattern in extra_patterns:
        pattern = pattern.strip()
        if not pattern:
            continue
        if pattern.startswith("*."):
            if filename.endswith(pattern[1:]):
                return True
        elif filename.startswith(pattern.rstrip("/")):
            return True
    return False


def get_pr_files() -> list[dict]:
    owner = get_env("REPO_OWNER")
    repo = get_env("REPO_NAME")
    pr_number = get_env("PR_NUMBER")
    token = get_env("GITHUB_TOKEN")

    ignore_patterns = [p for p in get_env("IGNORE_PATTERNS").split(",") if p.strip()]

    url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}/files"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    files = []
    page = 1
    while True:
        resp = requests.get(url, headers=headers, params={"per_page": 100, "page": page})
        if not resp.ok:
            print(f"GitHub API error fetching PR files: {resp.status_code}\n{resp.text}")
            sys.exit(1)
        batch = resp.json()
        if not batch:
            break
        files.extend(batch)
        page += 1

    return [f for f in files if not is_ignored(f["filename"], ignore_patterns) and f.get("patch")]


def parse_changed_lines(patch: str) -> set[int]:
    changed = set()
    current_line = 0
    for line in patch.splitlines():
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
        if m:
            current_line = int(m.group(1))
            continue
        if line.startswith("-"):
            continue
        if line.startswith("+"):
            changed.add(current_line)
        current_line += 1
    return changed


def build_diff(files: list[dict]) -> str:
    max_lines = int(get_env("MAX_DIFF_LINES", "1500"))
    lines: list[str] = []
    for f in files:
        lines.append(f"--- {f['filename']}")
        lines.extend(f["patch"].splitlines())
        lines.append("")
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines.append("[... truncated due to MAX_DIFF_LINES limit ...]")
    return "\n".join(lines)


def build_prompt(diff: str) -> str:
    action_path = get_env("GITHUB_ACTION_PATH")
    prompt_file = get_env("PROMPT_FILE")
    extra_prompt = get_env("EXTRA_PROMPT")
    language = get_env("REVIEW_LANGUAGE", "English")
    pr_title = get_env("PR_TITLE")
    pr_body = get_env("PR_BODY")

    base_prompt = ""
    if prompt_file:
        if os.path.isfile(prompt_file):
            with open(prompt_file) as f:
                base_prompt = f.read()
        else:
            print(f"Warning: prompt_file '{prompt_file}' not found, falling back to default prompt.")

    if not base_prompt:
        default_path = os.path.join(action_path, "prompts", "default.md")
        with open(default_path) as f:
            base_prompt = f.read()

    if extra_prompt:
        base_prompt = base_prompt.rstrip() + "\n\n" + extra_prompt

    prompt = base_prompt
    prompt += f"\n\n**Review language:** {language}"
    if pr_title:
        prompt += f"\n\n**PR Title:** {pr_title}"
    if pr_body:
        prompt += f"\n\n**PR Description:**\n{pr_body}"
    prompt += f"\n\n**Diff:**\n```diff\n{diff}\n```"
    return prompt


def call_gemini(prompt: str) -> dict:
    api_key = get_env("GEMINI_API_KEY")
    model = get_env("GEMINI_MODEL", "gemini-2.5-flash")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        f"?key={api_key}"
    )

    schema = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "comments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "line": {"type": "integer"},
                        "severity": {
                            "type": "string",
                            "enum": ["critical", "warning", "suggestion", "nitpick"],
                        },
                        "body": {"type": "string"},
                    },
                    "required": ["path", "line", "severity", "body"],
                },
            },
        },
        "required": ["summary", "comments"],
    }

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }

    resp = requests.post(url, json=payload, timeout=300)
    if not resp.ok:
        print(f"Gemini API error: {resp.status_code}\n{resp.text}")
        sys.exit(1)

    data = resp.json()
    raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        print(f"Failed to parse Gemini response as JSON:\n{raw_text}")
        sys.exit(1)


def post_review(review_data: dict, files: list[dict]) -> None:
    owner = get_env("REPO_OWNER")
    repo = get_env("REPO_NAME")
    pr_number = get_env("PR_NUMBER")
    head_sha = get_env("HEAD_SHA")
    token = get_env("GITHUB_TOKEN")

    valid_changed_lines: dict[str, set[int]] = {}
    for f in files:
        if f.get("patch"):
            valid_changed_lines[f["filename"]] = parse_changed_lines(f["patch"])

    all_comments = review_data.get("comments", [])
    inline_comments = []
    filtered_count = 0

    for c in all_comments:
        path = c.get("path", "")
        line = c.get("line")
        if path in valid_changed_lines and line in valid_changed_lines[path]:
            severity = c.get("severity", "suggestion").upper()
            inline_comments.append({
                "path": path,
                "line": line,
                "side": "RIGHT",
                "body": f"[{severity}] {c['body']}",
            })
        else:
            filtered_count += 1

    if filtered_count:
        print(f"Filtered out {filtered_count} inline comment(s) not on changed lines.")

    summary = review_data.get("summary", "")
    url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    payload = {
        "commit_id": head_sha,
        "event": "COMMENT",
        "body": f"### Gemini Code Review\n\n{summary}",
        "comments": inline_comments,
    }

    resp = requests.post(url, json=payload, headers=headers)
    if not resp.ok:
        print(f"GitHub API error posting review: {resp.status_code}\n{resp.text}")
        sys.exit(1)

    print(f"Review posted with {len(inline_comments)} inline comment(s).")


def main() -> None:
    check_required_env()

    files = get_pr_files()
    if not files:
        print("No reviewable files found.")
        sys.exit(0)

    diff = build_diff(files)
    prompt = build_prompt(diff)
    review_data = call_gemini(prompt)
    post_review(review_data, files)


if __name__ == "__main__":
    main()
