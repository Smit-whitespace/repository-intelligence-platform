"""Collect the external set of AI-written pull-request diffs. Run by hand.

    cd backend
    python -m eval.review.collect_external discover [--target 110]
    python -m eval.review.collect_external collect

Needs network access; the measurement (``python -m eval.review --external``)
never does. Standard library only. Requests are unauthenticated and carry
only the User-Agent ``rip-eval-collector``: no token, no cookie, nothing
personal. Responses are cached under the system temporary folder, and a 403
or 429 makes the script sleep until the limit resets instead of retrying at
once (GitHub allows 10 searches a minute and 60 REST calls an hour).

``discover`` searches for pull requests whose text carries an AI coding-agent
attribution, keeps repositories whose GitHub-reported licence is permissive,
caps each repository at five pull requests, and writes ``external/prs.txt``.
``collect`` reads that list and writes, per pull request, a sanitised
``<id>.diff``, plus ``sources.json``, ``licenses/<owner>__<repo>.txt`` and
``NOTICE.md``.

Sanitising: the whole file section of any secret-like path is dropped, and
every credential-shaped token anywhere in the diff is replaced by its masked
form. A masked token keeps only its first four characters and its length, so
RIP-S1 and RIP-S2 cannot be measured on real tokens by this set.
"""

import argparse
import base64
import hashlib
import json
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Protocol

from app.core.security.secret_files import is_secret_like_name
from app.review.values import credential_tokens, mask_value

EXTERNAL_DIR = Path(__file__).with_name("external")
USER_AGENT = "rip-eval-collector"
ALLOWED_LICENCES = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"})
MAX_PER_REPOSITORY = 5
MAX_DIFF_BYTES = 1_000_000
CACHE_DIR = Path(tempfile.gettempdir()) / "rip-eval-collector-cache"
SEARCH_PAUSE_SECONDS = 20.0

# Each query asks GitHub for pull requests whose text carries an attribution
# left by an AI coding agent.
_ATTRIBUTIONS = (
    '"Generated with Claude Code"',
    '"Co-Authored-By: Claude"',
    '"Co-authored-by: Copilot"',
    '"Generated with Codex"',
    "author:app/devin-ai-integration",
    "author:app/copilot-swe-agent",
)
_LANGUAGES = ("python", "typescript", "javascript")

_PR_URL = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)/?$")
_DIFF_HEADER = re.compile(r"^diff --git a/(.+) b/(.+)$")


class CollectError(Exception):
    pass


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes


class Client(Protocol):
    def get(self, url: str, accept: str | None = None) -> Response: ...


@dataclass(frozen=True)
class Licence:
    spdx_id: str
    text: str


def is_accepted_licence(spdx_id: str | None) -> bool:
    """Only the five permissive licences; ``NOASSERTION`` and the rest are refused."""

    return spdx_id in ALLOWED_LICENCES


def fetch_licence(client: Client, owner: str, repo: str) -> Licence | None:
    """The repository's licence as GitHub reports it, or ``None`` when it is
    absent, unreadable or not one of the accepted licences."""

    response = client.get(
        f"https://api.github.com/repos/{owner}/{repo}/license",
        "application/vnd.github+json",
    )
    if response.status != 200:
        return None
    try:
        data = json.loads(response.body)
        spdx = data["license"]["spdx_id"]
        text = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
    except (ValueError, KeyError, TypeError):
        return None
    if not is_accepted_licence(spdx):
        return None
    return Licence(spdx, text)


def _split_sections(diff: str) -> list[str]:
    sections: list[list[str]] = [[]]
    for line in diff.splitlines(keepends=True):
        if line.startswith("diff --git ") and sections[-1]:
            sections.append([])
        sections[-1].append(line)
    return ["".join(section) for section in sections if section]


def _section_paths(section: str) -> tuple[str, str] | None:
    match = _DIFF_HEADER.match(section.split("\n", 1)[0].rstrip("\r"))
    return (match.group(1), match.group(2)) if match else None


def sanitise_diff(diff: str) -> tuple[str, int, int]:
    """Drop secret-like file sections and mask credential-shaped tokens.

    Returns the cleaned text, the number of sections dropped, and the number
    of distinct tokens masked.
    """

    kept: list[str] = []
    dropped = 0
    for section in _split_sections(diff):
        paths = _section_paths(section)
        if paths is not None and any(
            is_secret_like_name(PurePosixPath(p).name) for p in paths
        ):
            dropped += 1
            continue
        kept.append(section)
    text = "".join(kept)
    tokens = sorted(set(credential_tokens(text)), key=len, reverse=True)
    for token in tokens:
        text = text.replace(token, mask_value(token))
    return text, dropped, len(tokens)


def parse_pr_url(url: str) -> tuple[str, str, int]:
    match = _PR_URL.match(url.strip())
    if match is None:
        raise CollectError(f"not a GitHub pull request URL: {url!r}")
    return match.group(1), match.group(2), int(match.group(3))


def pr_id(owner: str, repo: str, number: int) -> str:
    return f"{owner}__{repo}__{number}"


def read_url_list(path: Path) -> list[str]:
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            urls.append(line)
    return urls


class CachedClient:
    """Unauthenticated GitHub client with an on-disk cache and rate-limit sleeps."""

    def __init__(self, cache_dir: Path = CACHE_DIR) -> None:
        self._cache = cache_dir
        self._cache.mkdir(parents=True, exist_ok=True)

    def get(self, url: str, accept: str | None = None) -> Response:
        key = hashlib.sha256(f"{url}|{accept}".encode()).hexdigest()
        body_path = self._cache / f"{key}.body"
        status_path = self._cache / f"{key}.status"
        if body_path.is_file() and status_path.is_file():
            return Response(int(status_path.read_text()), body_path.read_bytes())
        response = self._request(url, accept)
        if response.status in (200, 404):
            body_path.write_bytes(response.body)
            status_path.write_text(str(response.status))
        return response

    def _request(self, url: str, accept: str | None) -> Response:
        headers = {"User-Agent": USER_AGENT}
        if accept:
            headers["Accept"] = accept
        for attempt in range(8):
            request = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=60) as reply:
                    body = reply.read(MAX_DIFF_BYTES * 3)
                    self._pace(reply.headers)
                    return Response(reply.status, body)
            except urllib.error.HTTPError as error:
                if error.code in (403, 429):
                    wait = self._wait_seconds(error.headers, attempt)
                    detail = error.read()[:200].decode("utf-8", errors="replace")
                    print(f"  rate limited ({error.code}); sleeping {wait:.0f}s: {detail}", flush=True)
                    time.sleep(wait)
                    continue
                return Response(error.code, error.read())
            except (urllib.error.URLError, TimeoutError):
                time.sleep(5 * (attempt + 1))
        raise CollectError(f"giving up on {url}")

    @staticmethod
    def _pace(headers: object) -> None:
        get = getattr(headers, "get", None)
        if get is None:
            return
        remaining, reset = get("X-RateLimit-Remaining"), get("X-RateLimit-Reset")
        if remaining is not None and reset is not None and int(remaining) <= 0:
            time.sleep(max(1.0, int(reset) - time.time() + 2))

    @staticmethod
    def _wait_seconds(headers: object, attempt: int) -> float:
        get = getattr(headers, "get", lambda _name: None)
        retry = get("Retry-After")
        if retry is not None:
            return float(retry) + 2
        reset = get("X-RateLimit-Reset")
        if reset is not None and get("X-RateLimit-Remaining") == "0":
            return max(1.0, int(reset) - time.time() + 2)
        return 65.0 * (attempt + 1)


def _search(client: Client, query: str, pages: int) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for page in range(1, pages + 1):
        params = urllib.parse.urlencode({"q": query, "per_page": 100, "page": page})
        time.sleep(SEARCH_PAUSE_SECONDS)
        response = client.get(
            f"https://api.github.com/search/issues?{params}",
            "application/vnd.github+json",
        )
        if response.status != 200:
            print(f"  search failed ({response.status}): {query}", flush=True)
            break
        batch = json.loads(response.body).get("items", [])
        items.extend(batch)
        if len(batch) < 100:
            break
    return items


def discover(client: Client, target: int, max_bytes: int, pages: int) -> list[tuple[str, str]]:
    """Find qualifying pull requests. Returns ``(url, evidence)`` pairs."""

    hits: dict[str, dict[str, str]] = defaultdict(dict)
    for attribution in _ATTRIBUTIONS:
        for language in _LANGUAGES:
            query = f"{attribution} is:pr is:public language:{language}"
            print(f"search: {query}", flush=True)
            for item in _search(client, query, pages):
                url = str(item.get("html_url", ""))
                if _PR_URL.match(url) and "pull_request" in item:
                    hits[url].setdefault("evidence", attribution)
    by_repo: dict[tuple[str, str], list[str]] = defaultdict(list)
    for url in hits:
        owner, repo, _ = parse_pr_url(url)
        by_repo[(owner.lower(), repo.lower())].append(url)
    print(f"{len(hits)} candidate pull requests in {len(by_repo)} repositories", flush=True)

    chosen: list[tuple[str, str]] = []
    # Repositories with more matching pull requests first: they are more
    # likely to be real projects, and each licence check costs a REST call.
    for (owner, repo), urls in sorted(by_repo.items(), key=lambda kv: -len(kv[1])):
        if len(chosen) >= target:
            break
        licence = fetch_licence(client, owner, repo)
        if licence is None:
            continue
        taken = 0
        for url in sorted(urls, key=lambda u: parse_pr_url(u)[2]):
            if taken >= MAX_PER_REPOSITORY:
                break
            response = client.get(url + ".diff")
            if response.status != 200 or not response.body or len(response.body) > max_bytes:
                continue
            chosen.append((url, hits[url]["evidence"]))
            taken += 1
        print(f"  {owner}/{repo} {licence.spdx_id}: {taken} (total {len(chosen)})", flush=True)
    return chosen


def collect(client: Client, urls: list[str], out: Path, max_bytes: int) -> int:
    """Download, sanitise and write the set for ``urls``. Returns the diff count."""

    (out / "licenses").mkdir(parents=True, exist_ok=True)
    sources: list[dict[str, object]] = []
    licences: dict[str, Licence] = {}
    now = datetime.now(UTC).strftime("%Y-%m-%d")
    for url in urls:
        owner, repo, number = parse_pr_url(url)
        name = f"{owner}/{repo}"
        if name not in licences:
            found = fetch_licence(client, owner, repo)
            if found is None:
                print(f"refused (licence): {name}", flush=True)
                continue
            licences[name] = found
            licence_file = out / "licenses" / f"{owner}__{repo}.txt"
            licence_file.write_text(found.text, encoding="utf-8", newline="\n")
        response = client.get(url.rstrip("/") + ".diff")
        if response.status != 200 or len(response.body) > max_bytes:
            print(f"skipped (download/size): {url}", flush=True)
            continue
        text, dropped, masked = sanitise_diff(response.body.decode("utf-8", errors="replace"))
        if not text.strip():
            continue
        identifier = pr_id(owner, repo, number)
        (out / f"{identifier}.diff").write_text(text, encoding="utf-8", newline="\n")
        sources.append(
            {
                "id": identifier,
                "url": url,
                "repository": name,
                "licence": licences[name].spdx_id,
                "collected_at": now,
                "secret_files_dropped": dropped,
                "tokens_masked": masked,
            }
        )
    (out / "sources.json").write_text(
        json.dumps(sources, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    write_notice(out)
    return len(sources)


def write_notice(out: Path) -> None:
    (out / "NOTICE.md").write_text(
        "# Notice\n\n"
        "The `.diff` files in this folder are real pull-request diffs from public\n"
        "repositories. They remain the copyright of their authors and are used\n"
        "under those repositories' licences (MIT, Apache-2.0, BSD-2-Clause,\n"
        "BSD-3-Clause or ISC). The licence text of each repository is in\n"
        "`licenses/`, and `sources.json` records where each diff came from.\n\n"
        "They are kept only to measure how often RIP's review checks raise a\n"
        "false alarm on other people's code. They are not part of RIP and are\n"
        "not meant to be reused.\n\n"
        "Secret-like files were removed from every diff, and credential-shaped\n"
        "strings were replaced by a masked form before saving.\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m eval.review.collect_external")
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("discover", help="search GitHub and write prs.txt")
    find.add_argument("--target", type=int, default=110)
    find.add_argument("--pages", type=int, default=2)
    gather = sub.add_parser("collect", help="download the diffs listed in prs.txt")
    for p in (find, gather):
        p.add_argument("--out", type=Path, default=EXTERNAL_DIR)
        p.add_argument("--max-bytes", type=int, default=MAX_DIFF_BYTES)
    args = parser.parse_args()

    client = CachedClient()
    args.out.mkdir(parents=True, exist_ok=True)
    list_path = args.out / "prs.txt"
    if args.command == "discover":
        chosen = discover(client, args.target, args.max_bytes, args.pages)
        lines = ["# Public pull requests with an AI coding-agent attribution.", ""]
        lines += [f"{url}  # matched {evidence}" for url, evidence in sorted(chosen)]
        list_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {len(chosen)} URLs to {list_path}")
    else:
        count = collect(client, read_url_list(list_path), args.out, args.max_bytes)
        print(f"collected {count} diffs into {args.out}")
        if count < 100:
            print("WARNING: fewer than 100 diffs")
            sys.exit(1)


if __name__ == "__main__":
    main()
