"""[Gradient] The portable assistant skill folder: path rules, the generated SKILL.md and the `.skill` zip.

Pure: the folder's bytes live on the platform (`soev/assistant_skills.py`), never here.
"""

import io
import re
import zipfile

import yaml

# The host installs a skill as one sandbox upload; its own validator is authoritative.
MAX_COMPRESSED = 25 * 1024 * 1024
MAX_EXPANDED = 100 * 1024 * 1024
MAX_ENTRIES = 500
SKILL_MD = 'SKILL.md'
SETTINGS = 'soev.json'


def validate_path(path: str) -> None:
    """A folder-relative path a user may write: SKILL.md (generated) and soev.json (export only) are reserved."""
    if (
        not path
        or len(path) > 255
        or '\\' in path
        or ':' in path
        or any(ord(char) < 32 for char in path)
        or any(part in ('', '.', '..') for part in path.split('/'))
        or path.casefold() in (SKILL_MD.casefold(), SETTINGS.casefold())
    ):
        raise ValueError('path')


def check_folder(files: list[tuple[str, int]]) -> None:
    """The folder's user files as (path, size): within the host's limits, with no two paths differing only in case
    (the platform's source ids are case-sensitive, a sandbox file system need not be)."""
    if len(files) + 2 > MAX_ENTRIES:
        raise ValueError('count')
    if sum(size for _, size in files) > MAX_COMPRESSED:
        raise ValueError('size')
    seen = set()
    for path, _ in files:
        validate_path(path)
        if path.casefold() in seen:
            raise ValueError('path')
        seen.add(path.casefold())


def skill_name(name: str) -> str:
    return re.sub(r'[^a-z0-9_-]+', '-', name.lower()).strip('-_')[:64] or 'assistant'


def skill_description(name: str, description: str | None) -> str:
    """The skill's description: the assistant's, else its name; 1 to 1024 characters."""
    value = description or name
    if not 1 <= len(value) <= 1024:
        raise ValueError('description')
    return value


def skill_md(model) -> str:
    frontmatter = {
        'name': skill_name(model.name),
        'description': skill_description(model.name, model.meta.model_dump().get('description')),
    }
    return (
        '---\n'
        + yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False, width=2**31 - 1)
        + '---\n'
        + (model.params.model_dump().get('system') or '')
    )


def portable_settings(model) -> dict:
    meta = model.meta.model_dump()
    return {
        'version': 1,
        'name': model.name,
        'description': meta.get('description') or '',
        **{key: meta.get(key) for key in ('defaultModelId', 'capabilities', 'defaultFeatureIds', 'builtinTools')},
        'knowledge': [
            {'type': entry['type'], 'id': entry['id']}
            for entry in meta.get('knowledge') or []
            if isinstance(entry, dict) and isinstance(entry.get('type'), str) and isinstance(entry.get('id'), str)
        ],
    }


def zip_bundle(entries: list[tuple[str, bytes]]) -> bytes:
    if len(entries) > MAX_ENTRIES:
        raise ValueError('count')
    if sum(len(body) for _, body in entries) > MAX_EXPANDED:
        raise ValueError('size')
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for path, body in entries:
            info = zipfile.ZipInfo(path)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, body)
    bundle = output.getvalue()
    if len(bundle) > MAX_COMPRESSED:
        raise ValueError('size')
    return bundle
