"""
Feature flag utilities for SaaS tier-based feature control.

These flags apply to ALL users including admins and cannot be overridden
via the admin panel. Use environment variables to control features per deployment.
"""

from typing import Literal
from fastapi import HTTPException, status

from open_webui.config import (
    FEATURE_CHAT_CONTROLS,
    FEATURE_CAPTURE,
    FEATURE_ARTIFACTS,
    FEATURE_DOCUMENT_WRITER,
    FEATURE_WORKSPACE,
    FEATURE_PLAYGROUND,
    FEATURE_CHAT_OVERVIEW,
    FEATURE_NOTES_AI_CONTROLS,
    FEATURE_VOICE,
    FEATURE_VOICE_CALL,
    FEATURE_READ_ALOUD,
    FEATURE_CHANGELOG,
    FEATURE_MEETINGS,
    FEATURE_SYSTEM_PROMPT,
    FEATURE_MODELS,
    FEATURE_KNOWLEDGE,
    FEATURE_PROMPTS,
    FEATURE_TOOLS,
    FEATURE_ADMIN_EVALUATIONS,
    FEATURE_ADMIN_FUNCTIONS,
    FEATURE_ADMIN_SETTINGS,
    FEATURE_TOOL_SERVERS,
    FEATURE_TERMINAL_SERVERS,
    FEATURE_BUILTIN_TOOLS,
)

Feature = Literal[
    'chat_controls',
    'capture',
    'artifacts',
    'document_writer',
    'workspace',
    'playground',
    'chat_overview',
    'notes_ai_controls',
    'voice',
    'voice_call',
    'read_aloud',
    'changelog',
    'meetings',
    'system_prompt',
    'models',
    'knowledge',
    'prompts',
    'tools',
    'skills',
    'admin_evaluations',
    'admin_functions',
    'admin_settings',
    'tool_servers',
    'terminal_servers',
    'builtin_tools',
]

FEATURE_FLAGS: dict[Feature, bool] = {
    'chat_controls': FEATURE_CHAT_CONTROLS,
    'capture': FEATURE_CAPTURE,
    'artifacts': FEATURE_ARTIFACTS,
    'document_writer': FEATURE_DOCUMENT_WRITER,
    'workspace': FEATURE_WORKSPACE,
    'playground': FEATURE_PLAYGROUND,
    'chat_overview': FEATURE_CHAT_OVERVIEW,
    'notes_ai_controls': FEATURE_NOTES_AI_CONTROLS,
    'voice': FEATURE_VOICE,
    'voice_call': FEATURE_VOICE and FEATURE_VOICE_CALL,
    'read_aloud': FEATURE_VOICE and FEATURE_READ_ALOUD,
    'changelog': FEATURE_CHANGELOG,
    'meetings': FEATURE_MEETINGS,
    'system_prompt': FEATURE_SYSTEM_PROMPT,
    'models': FEATURE_MODELS,
    'knowledge': FEATURE_KNOWLEDGE,
    'prompts': FEATURE_PROMPTS,
    'tools': FEATURE_TOOLS,
    # [Gradient] Standalone skills are replaced by assistant skill folders.
    'skills': False,
    'admin_evaluations': FEATURE_ADMIN_EVALUATIONS,
    'admin_functions': FEATURE_ADMIN_FUNCTIONS,
    'admin_settings': FEATURE_ADMIN_SETTINGS,
    'tool_servers': FEATURE_TOOL_SERVERS,
    'terminal_servers': FEATURE_TERMINAL_SERVERS,
    'builtin_tools': FEATURE_BUILTIN_TOOLS,
}


def is_feature_enabled(feature: Feature) -> bool:
    """
    Check if a feature is enabled globally.

    Args:
        feature: The feature identifier to check

    Returns:
        True if the feature is enabled, False otherwise
    """
    return FEATURE_FLAGS.get(feature, True)


def require_feature(feature: Feature):
    """
    FastAPI dependency that raises 403 if feature is disabled.

    Usage:
        @router.get("/some-endpoint")
        async def endpoint(
            user=Depends(get_current_user),
            _=Depends(require_feature("playground"))
        ):
            ...

    Args:
        feature: The feature identifier to require

    Returns:
        A dependency function that raises HTTPException if feature is disabled
    """

    def check_feature():
        if not is_feature_enabled(feature):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Feature '{feature}' is not available in your plan",
            )
        return True

    return check_feature


async def workspace_allowed(user) -> bool:
    """[Gradient] The workspace feature flag, ENABLE_WORKSPACE (deployment-authoritative) and the user's permission
    all allow it; admins need the permission too."""
    from open_webui.models.config import Config
    from open_webui.utils.access_control import has_permission

    return bool(
        is_feature_enabled('workspace')
        and await Config.get('workspace.enable')
        and await has_permission(user.id, 'features.workspace', await Config.get('user.permissions'))
    )


async def meetings_allowed(user) -> bool:
    """[Gradient] The meetings feature flag and the user's permission both allow it; admins need the permission too."""
    from open_webui.models.config import Config
    from open_webui.utils.access_control import has_permission

    return is_feature_enabled('meetings') and await has_permission(
        user.id, 'features.meetings', await Config.get('user.permissions')
    )


async def gate_workspace_features(features: dict, capabilities: dict, user) -> dict:
    features = dict(features)
    features['workspace'] = bool(
        features.get('workspace') and capabilities.get('workspace', False) and await workspace_allowed(user)
    )
    return features
