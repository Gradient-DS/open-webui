"""Tool exports require source-code write access (GHSA-2h26-836q-4jh2)."""

from .test_matrix import seed_resource


def test_read_only_tool_recipient_cannot_export_source(seeded):
    seeded.run(seed_resource, seeded, 'tool')
    for principal, expected in [('reader', []), ('outsider', []), ('owner', ['target']), ('writer', ['target'])]:
        response = seeded.client.get('/api/v1/tools/export', headers=seeded.headers(principal))
        assert response.status_code == 200, response.text
        assert [row['id'] for row in response.json()] == expected
