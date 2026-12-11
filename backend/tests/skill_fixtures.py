import json

from s8_fixtures import checked

SKILLS = "/api/v1/skills"
EVAL = "/api/v1/eval"
DEFAULT = "ci-self-healing"
MR = "mr_pipeline"
VERSION = "version_pipeline"


def definition(key, entries=(MR,), **fields):
    return (
        dict(
            skill_id=key,
            platform_a_name=key,
            display_name=key,
            git_repo_id="mini_skill_repo",
            skill_dir="skills/ci-self-healing",
            supported_entry_scenarios=entries,
        )
        | fields
    )


def register(http, key, entries=(MR,), **fields):
    return checked(http.post(SKILLS, json=definition(key, entries, **fields)))


def bind_scope(http, key, entry, level, **fields):
    return checked(
        http.post(
            f"{SKILLS}/{key}/bindings", json=dict(entry_scenario=entry, scope_level=level, **fields)
        )
    )


def exchange(response):
    req = response.request
    return dict(
        method=req.method,
        url=str(req.url),
        request=json.loads(req.content) if req.content else None,
        status=response.status_code,
        response=response.json(),
    )
