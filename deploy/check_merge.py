"""Require a merged pull request for this exact protected main revision."""

import json
import os
import sys


def merged_into_main(pulls, sha, repository):
    return (
        bool(sha)
        and isinstance(pulls, list)
        and any(
            pull["state"] == "closed"
            and pull["merged_at"]
            and pull["merge_commit_sha"] == sha
            and pull["base"]["ref"] == "main"
            and pull["base"]["repo"]["full_name"] == repository
            for pull in pulls
        )
    )


if __name__ == "__main__":
    if not merged_into_main(
        json.load(sys.stdin), os.environ["GITHUB_SHA"], os.environ["GITHUB_REPOSITORY"]
    ):
        sys.exit("No matching merged PR for the production revision")
