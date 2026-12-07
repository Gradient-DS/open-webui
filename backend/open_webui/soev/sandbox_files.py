"""[Gradient] The agent's sandbox, as Open WebUI sees it: the tool that runs it and the files it delivers.

The one place that knows the agent's element shapes. A delivered file is a `sandbox-file` element in the root tool
output answering `workspace_task`: `{id, name, file: {id, media_type, size, sha256}, pages: [{id, media_type, size,
sha256}], version, edits, ...}`. `file.id` and each `pages[].id` are soev-acl objects of the turn's thread (namespace
`sandbox_files`), named by their 32-hex object id. A message keeps only the reference built here; the browser downloads the bytes through
`GET /api/v1/threads/{thread_id}/objects/{object_id}`, which soev-api serves to the thread's owner only.
"""

import logging
import re
import unicodedata
from typing import Any

log = logging.getLogger(__name__)

#: The delegation tool that runs a task in the sandbox: the turn's `tools` key for the Workspace switch.
SANDBOX_TOOL = 'workspace_task'
#: The element a delivered file is recorded as.
DELIVERED_FILE = 'sandbox-file'

OBJECT_ID = re.compile(r'[0-9a-f]{32}')
THREAD_ID = re.compile(r'[A-Za-z0-9_.-]{1,128}')
#: soev-api's longest download name.
MAX_NAME = 255


def shown_name(name: str) -> str:
    """A delivered file's name without characters that hide or reorder what it says (bidi overrides, zero-width,
    controls) and without path separators; the frontend applies the same rule (`deliveredFile.deliveredFileName`)."""
    kept = ''.join(char for char in name if unicodedata.category(char) not in {'Cc', 'Cf', 'Zl', 'Zp'})
    return re.sub(r'[/\\]', '_', kept).strip()[:MAX_NAME] or 'file'


def switched_on(features: dict, capabilities: dict) -> dict:
    """The turn's features with the Workspace switch kept only for a model that can work in the sandbox (for an
    assistant, its LLM's capability: `utils/assistants.effective_capabilities`)."""
    return {**features, 'workspace': features.get('workspace') is True and capabilities.get('workspace') is True}


def _object_id(value: Any) -> str:
    if not isinstance(value, str) or not OBJECT_ID.fullmatch(value):
        raise ValueError('A delivered file names an invalid object')
    return value


def delivered_file(element: dict[str, Any], thread_id: str) -> dict[str, Any]:
    """The message file for a `sandbox-file` element of `thread_id`. Raises for an element that does not name its
    objects as expected."""
    if not THREAD_ID.fullmatch(thread_id):
        raise ValueError('Invalid thread id')
    pages = element.get('pages') or []
    if not isinstance(pages, list):
        raise ValueError('Invalid pages')
    version = element.get('version', 1)
    if not isinstance(version, int) or version < 1:
        raise ValueError('Invalid version')
    stored = element['file']
    if not isinstance(stored.get('media_type'), str) or not isinstance(stored.get('size'), int) or stored['size'] < 0:
        raise ValueError('Invalid file object')
    return {
        'type': 'workspace',
        'name': shown_name(element['name']),
        'content_type': stored['media_type'],
        'size': stored['size'],
        'thread_id': thread_id,
        'element_id': element['id'],
        'object_id': _object_id(stored['id']),
        'pages': [_object_id(page['id']) for page in pages],
        'version': version,
        'edits': element.get('edits'),
    }


def delivered_files(elements: list[Any], thread_id: str) -> list[dict[str, Any]]:
    """The message files for the delivered-file elements among `elements`, in order; a malformed one is left out."""
    files = []
    for element in elements:
        if not isinstance(element, dict) or element.get('type') != DELIVERED_FILE:
            continue
        try:
            files.append(delivered_file(element, thread_id))
        except (AttributeError, KeyError, TypeError, ValueError):
            log.warning('Skipping a malformed delivered file element')
            continue
    return files
