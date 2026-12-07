"""Git CI entry point. Validate exact candidate commits against the pinned shared vocabulary."""

import argparse

from bwd.apps.bootstrap import build_kb_git
from bwd.domains.kb.facade import AdmissionError, validate_commits
from bwd.kernel.errors import NotFoundError
from bwd.kernel.settings import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pin", nargs="*", metavar="REPO=COMMIT_SHA")
    args = parser.parse_args()
    settings = Settings()
    git = build_kb_git(settings)
    commits = {}
    for pin in args.pin:
        repo, sep, sha = pin.partition("=")
        if not sep or repo not in settings.kb_repo_ids or repo in commits:
            parser.error(
                "Expected one REPO=COMMIT_SHA per registered repository override"
            )
        commits[repo] = sha
    try:
        for repo in settings.kb_repo_ids:
            if repo not in commits:
                commits[repo] = git.resolve_commit(repo, "refs/heads/main")
        corpus = validate_commits(git, commits)
    except (AdmissionError, NotFoundError) as error:
        parser.exit(1, f"KB CI rejected: {error.message}\n")
    for repo, sha in sorted(commits.items()):
        print(f"{repo} {sha}")
    print(
        f"KB CI passed: {len(corpus.members)} members, {len(corpus.vocab)} vocabulary entries"
    )


if __name__ == "__main__":
    main()
