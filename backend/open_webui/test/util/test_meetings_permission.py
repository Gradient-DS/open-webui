"""[Gradient] Meetings can be limited to a group: the tenant flag, then the user's `features.meetings` permission."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from open_webui.utils import access_control, features

USER = SimpleNamespace(id='alice', role='user')
ADMIN = SimpleNamespace(id='root', role='admin')


@pytest.fixture
def tenant(monkeypatch: pytest.MonkeyPatch):
    """Set the tenant flag, the stored and env defaults and the user's groups."""
    from open_webui.models.config import Config

    def setup(*, flag: bool = True, stored: dict | None = None, default: bool = False, groups: tuple[dict, ...] = ()):
        monkeypatch.setitem(features.FEATURE_FLAGS, 'meetings', flag)
        monkeypatch.setattr(Config, 'get', AsyncMock(return_value={'features': dict(stored or {})}))
        monkeypatch.setattr(access_control, 'DEFAULT_USER_PERMISSIONS', {'features': {'meetings': default}})
        monkeypatch.setattr(
            access_control.Groups,
            'get_groups_by_member_id',
            AsyncMock(return_value=[SimpleNamespace(permissions=group) for group in groups]),
        )

    return setup


@pytest.mark.asyncio
@pytest.mark.parametrize('user', [USER, ADMIN], ids=['user', 'admin'])
async def test_only_the_group_has_meetings_when_the_default_is_off(tenant, user) -> None:
    """Stored permissions from before this key take the env default."""
    tenant(stored={'notes': True})
    assert not await features.meetings_allowed(user)
    tenant(stored={'notes': True}, groups=({'features': {'meetings': True}},))
    assert await features.meetings_allowed(user)


@pytest.mark.asyncio
async def test_everyone_has_meetings_by_default(tenant) -> None:
    tenant(default=True)
    assert await features.meetings_allowed(USER)


@pytest.mark.asyncio
async def test_the_tenant_flag_wins_over_the_permission(tenant) -> None:
    tenant(flag=False, default=True, groups=({'features': {'meetings': True}},))
    assert not await features.meetings_allowed(USER)
